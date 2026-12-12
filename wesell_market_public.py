"""Context for the customer dealership marketplace using eligible vehicle rows."""

from flask import g, request
from wesell_dealership_search import PER_PAGE, results_page


def dealership_context(filters, args, condition, conn, can_save):
    """Add optional buyer filters after the original condition and ZIP search."""
    model = request.args.get("model", "").strip()[:100]
    body_style = request.args.get("body_style", "").strip().casefold()[:60]
    sort = request.args.get("sort", "recommended")
    year = non_negative_int("year")
    max_price = non_negative_int("max_price")
    max_mileage = non_negative_int("max_mileage")
    style = "COALESCE(NULLIF(to_jsonb(v)->>'body_style',''), to_jsonb(v)->>'body_type')"
    styles = conn.execute("SELECT DISTINCT " + style + " AS style " + filters, args)
    body_styles = sorted((r["style"] for r in styles if r["style"]), key=str.casefold)

    params = list(args)
    if model:
        filters += " AND strpos(LOWER(v.model), LOWER(?)) > 0"
        params.append(model)
    if body_style:
        filters += " AND LOWER(" + style + ")=LOWER(?)"
        params.append(body_style)
    for clause, value in (("v.year=?", year), ("v.price<=?", max_price), ("v.mileage<=?", max_mileage)):
        if value is not None:
            filters += " AND " + clause
            params.append(value)

    order = {
        "price-asc": "v.price ASC, ", "price-desc": "v.price DESC, ",
        "mileage": "v.mileage ASC, ", "year": "v.year DESC, ",
    }.get(sort, "") + "v.created_at DESC, v.id DESC"
    count = conn.execute("SELECT COUNT(*) AS n " + filters, params).fetchone()["n"]
    pagination = results_page(count, condition)
    rows = conn.execute("""
        SELECT v.id, v.year, v.make, v.model, v.trim, v.price, v.mileage,
               v.image_url, d.name AS dealer_name, d.city
    """ + filters + " ORDER BY " + order + " LIMIT ? OFFSET ?",
        params + [PER_PAGE, pagination.pop("offset")]).fetchall()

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
        **pagination, "vehicles": rows, "can_save": can_save, "saved_ids": saved_ids, "body_styles": body_styles,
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
