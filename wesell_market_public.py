"""Context for the customer dealership marketplace using eligible vehicle rows."""

from flask import g, request


def dealership_context(rows, conn, can_save):
    """Add optional buyer filters after the original condition and ZIP search."""
    model = request.args.get("model", "").strip()[:100]
    body_style = request.args.get("body_style", "").strip().casefold()[:60]
    sort = request.args.get("sort", "recommended")
    year = non_negative_int("year")
    max_price = non_negative_int("max_price")
    max_mileage = non_negative_int("max_mileage")
    body_styles = sorted({
        str(car.get("body_style") or car.get("body_type"))
        for car in rows if car.get("body_style") or car.get("body_type")
    }, key=str.casefold)

    rows = [
        car for car in rows
        if (not model or model.casefold() in str(car["model"]).casefold())
        and (year is None or car["year"] == year)
        and (max_price is None or car["price"] <= max_price)
        and (max_mileage is None or car["mileage"] <= max_mileage)
        and (not body_style or str(car.get("body_style") or car.get("body_type") or "").casefold() == body_style)
    ]
    sort_options = {
        "price-asc": ("price", False), "price-desc": ("price", True),
        "mileage": ("mileage", False), "year": ("year", True),
    }
    if sort in sort_options:
        column, descending = sort_options[sort]
        rows.sort(key=lambda car: car[column], reverse=descending)

    buyer = g.get("user")
    can_save = bool(can_save and buyer and buyer["role"] == "buyer")
    saved_ids = set()
    if can_save:
        saved_ids = {
            row["vehicle_id"] for row in conn.execute(
                "SELECT vehicle_id FROM wesell_account_vehicle_saves WHERE buyer_id=?",
                (buyer["id"],),
            ).fetchall()
        }
    return {
        "vehicles": rows, "can_save": can_save, "saved_ids": saved_ids, "body_styles": body_styles,
        "filters": {
            "model": model, "body_style": body_style, "sort": sort,
            "year": "" if year is None else year,
            "max_price": "" if max_price is None else max_price,
            "max_mileage": "" if max_mileage is None else max_mileage,
        },
    }


def non_negative_int(key):
    raw = request.args.get(key, "")
    if raw.isascii() and raw.isdecimal() and len(raw) <= 10:
        return int(raw)
    return None
