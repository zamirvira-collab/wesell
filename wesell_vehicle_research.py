"""On-demand model-level research from public government APIs. No VIN sent."""
import json
import time
import threading
from collections import OrderedDict
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

NHTSA = "https://api.nhtsa.gov"
EPA = "https://www.fueleconomy.gov/ws/rest/vehicle"
_CACHE = OrderedDict()
_LOCK = threading.Lock()
_LAST = {}
_TTL = 3600

def _fetch(provider, url):
    # Per-process bounded cache and upstream request budget. No bulk crawling.
    with _LOCK:
        now = time.monotonic()
        cached = _CACHE.get(url)
        if cached and now - cached[0] < _TTL:
            _CACHE.move_to_end(url)
            return cached[1]
        if now - _LAST.get(provider, -100) < 0.75:
            raise ValueError("Research service busy; try again shortly.")
        _LAST[provider] = now
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "WE-SELL vehicle research"})
    with urlopen(req, timeout=5) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Response too large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Unexpected data")
    with _LOCK:
        _CACHE[url] = (time.monotonic(), data)
        _CACHE.move_to_end(url)
        while len(_CACHE) > 256:
            _CACHE.popitem(last=False)
    return data

def _identity(v):
    year = int(v["year"])
    make, model = str(v["make"]).strip(), str(v["model"]).strip()
    if not 1900 <= year <= 2100 or not make or not model or len(make)>100 or len(model)>100:
        raise ValueError("Invalid model")
    return year, make, model

def _items(data, key):
    items = data.get(key)
    if items is None:
        raise ValueError("Unexpected provider response")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        raise ValueError("Unexpected response")
    return [r for r in items if isinstance(r, dict)]

def _options(v, provider):
    year, make, model = _identity(v)
    if provider == "safety":
        u = f"{NHTSA}/SafetyRatings/modelyear/{year}/make/{quote(make,safe='')}/model/{quote(model,safe='')}"
        rows = _items(_fetch("nhtsa", u), "Results")
        fields = "VehicleId", "VehicleDescription"
    else:
        u = EPA + "/menu/options?" + urlencode(dict(year=year,make=make,model=model))
        rows = _items(_fetch("epa", u), "menuItem")
        fields = "value", "text"
    result = []
    for r in rows[:100]:
        ident, label = str(r.get(fields[0], "")), r.get(fields[1])
        if ident.isascii() and ident.isdigit() and 0 < len(ident) <= 10 and isinstance(label,str) and label.strip():
            result.append({"id":ident,"label":label[:250]})
    return result

def _rating(value):
    return int(value) if str(value) in ("1","2","3","4","5") else None

def _positive(value):
    try:
        x = int(value)
        return x if 0 < x < 2000 else None
    except (ValueError,TypeError,OverflowError):
        return None

def research(v, kind, selected=""):
    year, make, model = _identity(v)
    if kind == "recalls":
        u = NHTSA + "/recalls/recallsByVehicle?" + urlencode(dict(make=make,model=model,modelYear=year))
        rows = _items(_fetch("nhtsa",u), "results")
        campaigns = {r["NHTSACampaignNumber"] for r in rows if isinstance(r.get("NHTSACampaignNumber"),str) and r["NHTSACampaignNumber"]}
        if rows and not campaigns:
            raise ValueError("Missing campaign identifiers")
        return {"count":len(campaigns)}
    if kind not in ("safety","fuel"):
        raise ValueError("Unknown research type")
    opts = _options(v,kind)
    if not selected:
        return {"options":opts}
    option = next((o for o in opts if o["id"]==selected),None)
    if option is None:
        raise ValueError("Select a listed variant")
    if kind == "safety":
        rows = _items(_fetch("nhtsa",NHTSA+"/SafetyRatings/VehicleId/"+selected),"Results")
        r = next((row for row in rows if str(row.get("VehicleId"))==selected),None)
        if not r:
            raise ValueError("No rating found")
        return {"label":option["label"],"overall":_rating(r.get("OverallRating")),
                 "front":_rating(r.get("OverallFrontCrashRating")),"side":_rating(r.get("OverallSideCrashRating")),
                 "rollover":_rating(r.get("RolloverRating"))}
    r = _fetch("epa",EPA+"/"+selected)
    if str(r.get("id")) != selected or str(r.get("year")) != str(year):
        raise ValueError("No matching EPA record")
    fuel = str(r.get("fuelType1") or r.get("fuelType") or "")
    # EPA uses MPGe for electric fuel and some alternative fuels.
    return {"label":option["label"],"fuel":fuel[:100],
            "city":_positive(r.get("city08")),"highway":_positive(r.get("highway08")),
            "combined":_positive(r.get("comb08")),
            "unit":"MPGe" if fuel.casefold()=="electricity" else "MPG" if fuel.casefold() in
            ("regular gasoline","premium gasoline","midgrade gasoline","diesel","gasoline") else "EPA rating units"}
