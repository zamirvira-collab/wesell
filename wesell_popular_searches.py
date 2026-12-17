"""Daily, anonymous aggregates of local dealership search filters."""

import hashlib
import json
import math
import re
from datetime import datetime, timezone

CATEGORIES = (
    ("all", "Trending cars near you"),
    ("make", "Most searched makes"),
    ("model", "Most searched models"),
    ("body", "Popular vehicle types"),
    ("price", "Popular price ranges"),
)
RADII = ("10", "25", "50", "100")
PRICE_CEILINGS = (10000, 15000, 20000, 25000, 30000, 40000, 50000, 75000, 100000, 150000)
MIN_SEARCHES = 5
SAFE_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .&+/'()-]{0,79}\Z")
SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_popular_search_daily (
    search_day DATE NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date,
    zip_code VARCHAR(5) NOT NULL CHECK (zip_code ~ '^[0-9]{5}$'),
    latitude DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    condition TEXT NOT NULL CHECK (condition IN ('used','new')),
    category TEXT NOT NULL CHECK (category IN ('make','model','body','price')),
    make TEXT NOT NULL DEFAULT '',
    value TEXT NOT NULL,
    label TEXT NOT NULL,
    hits BIGINT NOT NULL DEFAULT 1 CHECK (hits > 0),
    PRIMARY KEY (search_day, zip_code, condition, category, make, value)
);
"""


def init_schema(conn):
    conn.execute(SCHEMA)


def zip_value(raw):
    raw = (raw or "").strip()
    return raw if re.fullmatch(r"[0-9]{5}", raw) else ""


def clean_label(value):
    text = str(value or "").strip()
    return text if SAFE_LABEL.fullmatch(text) else ""


def clean_radius(raw):
    return raw if raw in RADII else "25"


def valid_point(point):
    return bool(point and len(point) == 2 and math.isfinite(point[0])
                and math.isfinite(point[1]) and -90 <= point[0] <= 90
                and -180 <= point[1] <= 180)


def search_entries(conn, args, condition):
    """Never persist raw free-text, unknown filters, account or device data."""
    entries = []
    make = clean_label(args.get("make"))
    model = clean_label(args.get("model"))
    body = clean_label(args.get("body_style"))
    if make:
        found = conn.execute("""
            SELECT MIN(TRIM(v.make)) AS label
            FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
            WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL AND LOWER(TRIM(v.make))=LOWER(?)
        """, (make,)).fetchone()
        label = clean_label(found["label"] if found else "")
        if label:
            entries.append(("make", "", label.lower(), label))

    if model:
        sql = """
            SELECT LOWER(TRIM(v.make)) AS make_key, MIN(TRIM(v.make)) AS make_label,
                   MIN(TRIM(v.model)) AS model_label
            FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
            WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL AND LOWER(TRIM(v.model))=LOWER(?)
        """
        params = [model]
        if make:
            sql += " AND LOWER(TRIM(v.make))=LOWER(?)"
            params.append(make)
        sql += " GROUP BY LOWER(TRIM(v.make)) ORDER BY make_key LIMIT 2"
        rows = conn.execute(sql, params).fetchall()
        if len(rows) == 1:
            model_make = clean_label(rows[0]["make_label"])
            model_label = clean_label(rows[0]["model_label"])
            if model_make and model_label:
                entries.append(("model", model_make.lower(), model_label.lower(),
                                model_make + " " + model_label))

    if body:
        found = conn.execute("""
            SELECT MIN(COALESCE(NULLIF(to_jsonb(v)->>'body_style',''), to_jsonb(v)->>'body_type')) AS label
            FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
            WHERE v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL
              AND LOWER(COALESCE(NULLIF(to_jsonb(v)->>'body_style',''), to_jsonb(v)->>'body_type'))=LOWER(?)
        """, (body,)).fetchone()
        label = clean_label(found["label"] if found else "")
        if label:
            entries.append(("body", "", label.lower(), label))

    price = args.get("max_price", "")
    if price and re.fullmatch(r"[0-9]{1,6}", price):
        amount = int(price)
        ceiling = next((n for n in PRICE_CEILINGS if 0 < amount <= n), None)
        if ceiling:
            entries.append(("price", "", str(ceiling), f"Up to ${ceiling:,}"))
    return entries


def record_search(conn, args, condition, point, session, headers):
    """Called only after the normal results response has been rendered.

    One contribution per filter/category, ZIP and UTC date per browser session;
    a bounded session cache reduces reload/pagination inflation. Database rows
    are aggregates, not per-user events. The caller owns the DB transaction.
    """
    zip_code = zip_value(args.get("zip"))
    if (not zip_code or not valid_point(point) or condition not in ("new", "used")
            or not session.get("csrf") or args.get("page") not in (None, "", "1")
            or headers.get("Sec-Fetch-Site") == "cross-site"
            or headers.get("Sec-GPC") == "1" or headers.get("DNT") == "1"):
        return False
    if not any(args.get(k) for k in ("make", "model", "body_style", "max_price")):
        return False
    day = datetime.now(timezone.utc).date().isoformat()
    seen = session.get("ws_popular_seen", {})
    if not isinstance(seen, dict) or seen.get("day") != day:
        seen = {"day": day, "keys": []}
    keys = seen.get("keys", [])
    if not isinstance(keys, list):
        keys = []
    # A small daily session cap prevents a single ordinary browser from
    # generating unlimited contributions and bounds the signed cookie size.
    if len(keys) >= 24:
        return False

    conn.execute("SET LOCAL statement_timeout = '800ms'")
    entries = search_entries(conn, args, condition)
    new_keys = []
    for category, make, value, label in entries:
        digest = hashlib.sha256(json.dumps([zip_code, condition, category, make, value],
                                          separators=(",", ":")).encode()).hexdigest()[:24]
        if digest in keys or len(keys) + len(new_keys) >= 24:
            continue
        conn.execute("""
            INSERT INTO wesell_popular_search_daily
                (search_day, zip_code, latitude, longitude, condition, category, make, value, label)
            VALUES (?::date, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (search_day, zip_code, condition, category, make, value)
            DO UPDATE SET hits = wesell_popular_search_daily.hits + 1
        """, (day, zip_code, point[0], point[1], condition, category, make, value, label))
        new_keys.append(digest)
    if not new_keys:
        return False
    conn.execute("DELETE FROM wesell_popular_search_daily WHERE search_day < ?::date - 30", (day,))
    conn.commit()
    session["ws_popular_seen"] = {"day": day, "keys": keys + new_keys}
    return True


def local_trends(conn, point, radius, category):
    """Pool seven UTC calendar days across search ZIP centroids within radius."""
    if not valid_point(point):
        return []
    radius = int(clean_radius(str(radius)))
    lat, lon = point
    query = """
        SELECT category, condition, make, value, MIN(label) AS label, SUM(hits) AS hits
        FROM wesell_popular_search_daily
        WHERE search_day BETWEEN (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 6
                             AND (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date
          AND latitude BETWEEN ? AND ?
          AND 3958.7613 * ACOS(LEAST(1.0, GREATEST(-1.0,
              SIN(RADIANS(?)) * SIN(RADIANS(latitude)) +
              COS(RADIANS(?)) * COS(RADIANS(latitude)) * COS(RADIANS(longitude - ?))
          ))) <= ?
    """
    latitude_margin = radius / 69.0 + 0.01
    params = [lat - latitude_margin, lat + latitude_margin, lat, lat, lon, radius]
    if category != "all":
        query += " AND category=?"
        params.append(category)
    query += """
        GROUP BY category, condition, make, value
        HAVING SUM(hits) >= ?
        ORDER BY hits DESC, category, condition, make, value
        LIMIT 20
    """
    params.append(MIN_SEARCHES)
    conn.execute("SET LOCAL statement_timeout = '1000ms'")
    return [dict(row) for row in conn.execute(query, params).fetchall()]


def result_parameters(row, zip_code, radius):
    params = {"zip": zip_code, "distance": clean_radius(str(radius)),
              "condition": row["condition"]}
    category = row["category"]
    if category == "make":
        params["make"] = row["value"]
    elif category == "model":
        params.update(make=row["make"], model=row["value"])
    elif category == "body":
        params["body_style"] = row["value"]
    elif category == "price":
        params["max_price"] = row["value"]
    return params
