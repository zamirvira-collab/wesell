"""Resolve unique inventory ZIPs before loading listing details."""
from concurrent.futures import ThreadPoolExecutor

POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cars-zip")
ZIP = "COALESCE(NULLIF(TRIM(v.zip_code), ''), TRIM(d.zip_code))"


def nearby_filter(conn, filters, params, postal, radius, locate, distance):
    origin = locate(postal)
    if origin is None:
        return None
    rows = conn.execute("SELECT DISTINCT " + ZIP + " AS listing_zip " + filters, params).fetchall()
    codes = [r["listing_zip"] for r in rows if r["listing_zip"] and r["listing_zip"] != postal]
    matches = [postal]
    for code, point in zip(codes, POOL.map(locate, codes)):
        if point is not None and distance(origin, point) <= radius:
            matches.append(code)
    return " AND " + ZIP + " IN (" + ",".join("?" for _ in matches) + ")", matches
