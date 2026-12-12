"""WE-SELL airport rental supplier search and referral pilot."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request
from itsdangerous import BadData, URLSafeTimedSerializer

gateway = Blueprint("wesell_rental_suppliers", __name__, url_prefix="/api/rental-suppliers")
PICKUP_ZONE = ZoneInfo("America/Los_Angeles")
SAN_AIRPORT = {"san", "san diego airport", "san diego international airport",
               "san diego international airport san", "san diego airport san"}


class SupplierError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def mode():
    selected = os.environ.get("WESELL_RENTAL_SUPPLIERS", "")
    if selected == "demo":
        return selected
    if selected == "booking":
        required = ("WESELL_BOOKING_API_TOKEN", "WESELL_BOOKING_AFFILIATE_ID",
                    "WESELL_BOOKING_HERTZ_SUPPLIER_ID", "WESELL_RENTAL_SUPPLIER_SIGNING_KEY")
        if (all(os.environ.get(key) for key in required)
                and re.fullmatch(r"[1-9][0-9]{0,17}", os.environ[required[1]])
                and re.fullmatch(r"[1-9][0-9]{0,17}", os.environ[required[2]])
                and len(os.environ[required[3]]) >= 32
                and os.environ.get("WESELL_BOOKING_ENV", "sandbox") in ("sandbox", "production")):
            return selected
    return ""


def public_rental_supplier_mode():
    from wesell_sites import is_travelers
    public_page = request.path.rstrip("/") == "/rentals" or (request.path == "/" and is_travelers())
    if public_page and request.args.get("from_portal") != "1":
        return mode()
    return ""


@gateway.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def airport(value):
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip() in SAN_AIRPORT


def rental_datetime(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
        raise ValueError("Enter a pickup and return date and time.")
    local = datetime.fromisoformat(value).replace(tzinfo=PICKUP_ZONE)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError("Choose a different time during the daylight saving change.")
    return local


def read_search():
    fields = request.form
    pickup = rental_datetime(fields.get("pickup", ""))
    dropoff = rental_datetime(fields.get("dropoff", ""))
    if pickup.astimezone(timezone.utc) <= datetime.now(timezone.utc) or dropoff <= pickup:
        raise ValueError("Choose a future pickup and a return after pickup.")
    age = fields.get("age", "")
    if not re.fullmatch(r"(?:1[89]|[2-9][0-9])", age):
        raise ValueError("Enter a driver age from 18 to 99.")
    return pickup.isoformat(timespec="seconds")[:19], dropoff.isoformat(timespec="seconds")[:19], int(age)


def booking_post(path, payload):
    host = "demandapi-sandbox.booking.com" if os.environ.get("WESELL_BOOKING_ENV", "sandbox") == "sandbox" else "demandapi.booking.com"
    req = Request(f"https://{host}/3.3/cars/{path}", method="POST", data=json.dumps(payload).encode(),
                  headers={"Authorization": "Bearer " + os.environ["WESELL_BOOKING_API_TOKEN"],
                           "X-Affiliate-Id": os.environ["WESELL_BOOKING_AFFILIATE_ID"],
                           "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(req, timeout=5) as response:
            raw = response.read(1000001)
        if len(raw) > 1000000:
            raise ValueError("Oversize response")
        result = json.loads(raw, parse_float=Decimal)
        if not isinstance(result, dict):
            raise ValueError("Expected an object")
        return result
    except (OSError, ValueError) as error:
        current_app.logger.warning("Booking.com Cars %s failed (%s, status %s)", path,
                                   type(error).__name__, getattr(error, "code", None))
        raise SupplierError from None


def checkout_url(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\]", value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.netloc == "cars.booking.com" and url.path.startswith("/"):
            return value
    except ValueError:
        pass
    return None


def object_field(data, key):
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def price_and_terms(data):
    price = object_field(data, "price")
    try:
        amount = Decimal(str(price.get("total")))
        if not amount.is_finite() or not 0 <= amount < 1000000 or price.get("currency") != "USD":
            return None
    except InvalidOperation:
        return None
    policies = object_field(data, "policies")
    return {"total": format(amount, ".2f"), "currency": "USD",
            "pay_at_pickup": object_field(policies, "payment").get("timing") == "pay_at_pickup",
            "free_cancellation": object_field(policies, "cancellation").get("type") == "free_cancellation"}


def signing():
    environment = os.environ.get("WESELL_BOOKING_ENV", "sandbox")
    affiliate = os.environ["WESELL_BOOKING_AFFILIATE_ID"]
    return URLSafeTimedSerializer(os.environ["WESELL_RENTAL_SUPPLIER_SIGNING_KEY"],
                                  salt=f"wesell-booking-car-offer-v1:{environment}:{affiliate}")


def booking_offers(pickup, dropoff, age):
    supplier = int(os.environ["WESELL_BOOKING_HERTZ_SUPPLIER_ID"])
    data = booking_post("search", {
        "booker": {"country": "us"}, "currency": "USD", "language": "en-us",
        "driver": {"age": age}, "filters": {"supplier_ids": [supplier]},
        "maximum_results": 20,
        "route": {"pickup": {"location": {"airport": "SAN"}, "datetime": pickup},
                  "dropoff": {"location": {"airport": "SAN"}, "datetime": dropoff}},
    })
    rows = data.get("data")
    if not isinstance(rows, list):
        raise SupplierError
    token = data.get("search_token")
    if not rows:
        return []
    if not isinstance(token, str) or not 1 <= len(token) <= 2048:
        raise SupplierError
    offers = []
    for row in rows:
        if not isinstance(row, dict) or row.get("supplier") != supplier:
            continue
        url = checkout_url(object_field(row, "url").get("web"))
        terms = price_and_terms(row)
        offer = row.get("offer")
        if not url or terms is None or type(offer) is not int or offer < 1:
            continue
        categories = row.get("categories")
        category = (categories[0].replace("_", " ").title()
                    if isinstance(categories, list) and categories
                    and isinstance(categories[0], str) and len(categories[0]) < 60 else "Rental car")
        offers.append(dict(terms, supplier="Hertz", category=category,
                           reference=signing().dumps({"offer": offer, "token": token, "url": url})))
    if rows and not offers:
        raise SupplierError
    return offers


@gateway.post("/search")
def search():
    selected = mode()
    if not selected:
        return jsonify(error="Rental supplier search is disabled."), 404
    if not airport(request.form.get("pickup_location", "")) or not airport(request.form.get("dropoff_location", "")):
        return jsonify(offers=[], supported_location=False)
    try:
        pickup, dropoff, age = read_search()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    if selected == "demo":
        return jsonify(offers=[{"supplier": "Hertz", "category": "Compact SUV",
                                "total": "129.00", "currency": "USD", "pay_at_pickup": True,
                                "free_cancellation": True}], demo=True, supported_location=True)
    try:
        return jsonify(offers=booking_offers(pickup, dropoff, age), supported_location=True)
    except SupplierError:
        return jsonify(error="Hertz offers are temporarily unavailable."), 502


@gateway.post("/quote")
def quote():
    if mode() != "booking":
        return jsonify(error="Rental supplier checkout is disabled."), 404
    # A signed short-lived reference keeps the checkout URL tied to the provider's own search.
    if request.content_length is None or not 1 <= request.content_length <= 18000:
        return jsonify(error="Invalid offer reference."), 400
    reference = request.form.get("reference", "")
    if not 1 <= len(reference) <= 11000:
        return jsonify(error="Invalid offer reference."), 400
    try:
        selected = signing().loads(reference, max_age=600)
    except BadData:
        return jsonify(error="This offer expired. Please search again."), 400
    try:
        response = booking_post("availability", {"offer": selected["offer"],
                                                 "search_token": selected["token"],
                                                 "currency": "USD", "language": "en-us"})
    except SupplierError:
        return jsonify(error="This offer couldn’t be checked. Please search again."), 502
    data = object_field(response, "data")
    terms = price_and_terms(data)
    if terms is None or data.get("offer") != selected["offer"] or data.get("supplier") != int(os.environ["WESELL_BOOKING_HERTZ_SUPPLIER_ID"]):
        return jsonify(error="This offer is no longer available. Please search again."), 409
    if os.environ.get("WESELL_BOOKING_ENV", "sandbox") == "sandbox":
        return jsonify(dict(terms, sandbox=True))
    return jsonify(dict(terms, url=selected["url"]))


def register_rental_supplier_gateway(app):
    app.register_blueprint(gateway)
    app.jinja_env.globals["wesell_public_rental_supplier_mode"] = public_rental_supplier_mode
