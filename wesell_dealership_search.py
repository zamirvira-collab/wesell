"""Context and pagination for the public dealership search."""

from flask import request, url_for


RESULTS_ENDPOINT = "wesell_market_dealership_results"
PER_PAGE = 18
SEARCH_PARAMETERS = (
    "condition", "make", "model", "zip", "max_price", "year", "max_mileage",
    "body_style", "distance", "sort", "q",
)


def landing_context(connection):
    condition = request.args.get("condition", "used").strip().lower()
    if condition not in ("new", "used"):
        condition = "used"
    makes = connection.execute("""
        SELECT DISTINCT v.make
        FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
        WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL AND v.condition IN ('used', 'new')
        ORDER BY v.make
    """).fetchall()
    styles = {"used": set(), "new": set()}
    if request.endpoint in ("home", "wesell_market_dealerships"):
        for row in connection.execute("""
            SELECT DISTINCT v.condition,
                   LOWER(COALESCE(NULLIF(to_jsonb(v)->>'body_style',''), to_jsonb(v)->>'body_type')) AS style
            FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
            WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL AND v.condition IN ('used','new')
        """).fetchall():
            if row["style"]:
                styles[row["condition"]].add(row["style"])
    return {"selected_condition": condition, "makes": makes, "shop_styles": styles}


def results_page(context, condition):
    count = len(context["vehicles"])
    last = max(1, (count + PER_PAGE - 1) // PER_PAGE)
    raw = request.args.get("page", "")
    number = int(raw) if raw.isascii() and raw.isdecimal() and len(raw) <= 9 else 1
    page = min(max(number, 1), last)
    start = (page - 1) * PER_PAGE
    query = {key: request.args[key] for key in SEARCH_PARAMETERS if request.args.get(key)}
    query["condition"] = condition
    return {
        "vehicles": context["vehicles"][start:start + PER_PAGE],
        "result_count": count,
        "page": page,
        "last_page": last,
        "previous_url": url_for(RESULTS_ENDPOINT, **query, page=page - 1) if page > 1 else None,
        "next_url": url_for(RESULTS_ENDPOINT, **query, page=page + 1) if page < last else None,
    }
