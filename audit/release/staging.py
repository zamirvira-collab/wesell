"""Read-only HTTPS smoke check for a separately provisioned staging host."""
import json
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def main():
    if len(sys.argv) != 2:
        raise SystemExit("Provide the HTTPS staging origin with no credentials or path")
    origin = sys.argv[1].rstrip("/")
    url = urlsplit(origin)
    if not (url.scheme == "https" and url.hostname and origin == "https://" + url.hostname
            and re.fullmatch(r"[a-z0-9.-]+", url.hostname)
            and url.hostname not in {"www.gowesell.com", "gowesell.com"}):
        raise SystemExit("Staging HTTPS hostname required")
    client = urllib.request.build_opener(NoRedirect)
    def get(path, status=200):
        try:
            response = client.open(origin + path, timeout=20)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            if response.status != status:
                raise SystemExit(f"{path} returned HTTP {response.status}, expected {status}")
            body = response.read(8_000_001)
            if not body or len(body) > 8_000_000:
                raise SystemExit(f"{path} returned an empty or oversized response")
            print("PASS", status, path)
            if path.startswith("/api/"):
                return json.loads(body)
            return body.decode("utf-8")
    home = get("/")
    for path in ["/cars/privacy", "/cars/terms", "/cars/cookies"]:
        if path not in home:
            raise SystemExit("Missing policy link " + path)
        get(path)
    for path in ["/privacy","/dealers/privacy","/customer/account","/customer/delete-account",
                 "/customer/login","/login","/support","/dealerships","/dealerships/results","/dealers/all"]:
        get(path)
    api = "/api/v1/dealership/"
    directory = get(api+"dealers")["dealers"]
    if not directory or any(d["listings"] < 0 for d in directory):
        raise SystemExit("Check staging dealer fixtures")
    get(api+"inventory?page=0",400)
    get(api+"inventory?dealer_id=-1",400)
    get(api+"inventory?zip=bad",400)
    for condition in ("new","used"):
        options = get(api+"options?condition="+condition)
        if not isinstance(options["models"], dict):
            raise SystemExit("Unexpected options schema")
        results = get(api+"inventory?condition="+condition)
        if not results["items"] or len(results["items"]) > 24:
            raise SystemExit("Seed both conditions in staging, then retry")
        item = results["items"][0]
        dealer = int(item["dealer_id"])
        if item["condition"] != condition or not any(d["id"] == dealer for d in directory):
            raise SystemExit("Directory and inventory disagree")
        limited = get(api+f"inventory?condition={condition}&dealer_id={dealer}")
        if not limited["items"] or any(i["dealer_id"] != dealer or i["condition"] != condition for i in limited["items"]):
            raise SystemExit("Dealer filter failed")
        detail = get(api+"inventory/"+str(int(item["id"])))
        if detail["dealer_id"] != dealer or detail["id"] != item["id"]:
            raise SystemExit("Detail disagrees with search")
    print("Staging smoke checks passed. Authenticated and device checks remain separate.")

if __name__ == "__main__":
    main()
