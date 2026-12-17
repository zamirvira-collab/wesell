"""Select one eligible dealership listing for the homepage."""

import re

from flask import current_app, request
from psycopg2 import Error as DatabaseError


def featured_context(connect):
    raw_zip = request.args.get("feature_zip", "").strip()
    zip_code = raw_zip if re.fullmatch(r"[0-9]{5}", raw_zip) else ""
    if raw_zip and not zip_code:
        return dict(featured_cars=[], featured_car=None, featured_zip="", featured_message="Enter a five-digit ZIP code.")

    query = """
        SELECT v.id, v.year, v.make, v.model, v.trim, v.price, v.mileage,
               v.image_url, d.name AS dealer_name, d.city
        FROM vehicles v
        JOIN dealers d ON d.id=v.dealer_id
        WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL
    """
    if zip_code:
        query += " AND COALESCE(NULLIF(TRIM(v.zip_code), ''), NULLIF(TRIM(d.zip_code), '')) = ?"
    query += """
        ORDER BY CASE WHEN NULLIF(TRIM(v.image_url), '') IS NULL THEN 1 ELSE 0 END,
                 v.created_at DESC, v.id DESC
        LIMIT 12
    """

    connection = None
    try:
        connection = connect()
        featured = connection.execute(query, (zip_code,) if zip_code else ()).fetchall()
    except DatabaseError:
        if connection is not None:
            try:
                connection.rollback()
            except DatabaseError:
                pass
        current_app.logger.exception("Homepage featured inventory lookup failed")
        return dict(
            featured_cars=[], featured_car=None, featured_zip=zip_code,
            featured_message="Featured inventory is temporarily unavailable.",
        )
    return dict(
        featured_cars=featured, featured_car=featured[0] if featured else None, featured_zip=zip_code,
        featured_message="No featured listings in that ZIP code." if zip_code and not featured else "",
    )


def recently_viewed_rows(connection, raw_ids):
    ids = []
    for value in raw_ids.split(",")[:12]:
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            item = int(value)
            if item > 0 and item not in ids:
                ids.append(item)

    if not ids:
        return []

    marks = ",".join("?" for _ in ids)
    rows = connection.execute("""
        SELECT v.id, v.year, v.make, v.model,
               v.price, v.mileage, v.image_url,
               d.name AS dealer_name
        FROM vehicles v
        JOIN dealers d ON d.id=v.dealer_id
        WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL
          AND v.condition IN ('used','new')
          AND v.id IN (""" + marks + ")", tuple(ids)
    ).fetchall()

    indexed = {int(row["id"]): dict(row) for row in rows}
    return [indexed[item] for item in ids if item in indexed]
