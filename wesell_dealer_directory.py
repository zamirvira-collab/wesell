"""Public dealership directory with optional city, ZIP and distance filtering."""
import math
import re

RADII = ("10", "25", "50", "100", "250")


def valid_point(point):
    try:
        lat, lon = (float(value) for value in point)
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def directory_context(connection, args, zip_coordinates, distance_miles, *, use_location=False):
    name = args.get("q", "").strip()[:100]
    location = args.get("location", "").strip()[:100]
    radius = args.get("radius", "50")
    if radius not in RADII:
        radius = "50"

    origin = None
    error = ""
    is_zip = bool(re.fullmatch(r"[0-9]{5}", location))
    if use_location:
        location = ""
        # Round to roughly a ZIP-scale area; do not persist device coordinates.
        origin = valid_point((args.get("latitude"), args.get("longitude")))
        if origin:
            origin = tuple(round(value, 2) for value in origin)
        else:
            error = "Your location could not be read. Enter a city or ZIP code instead."
    elif is_zip:
        origin = valid_point(zip_coordinates(location))
        if origin is None:
            error = "We couldn't locate that ZIP code. Try another ZIP code or a city."

    rows = connection.execute("""
        SELECT d.id, d.name, d.city, d.zip_code,
               (s.logo_png IS NOT NULL) AS has_logo,
               COUNT(v.id) AS vehicle_count,
               MIN(CASE WHEN v.price > 0 THEN v.price END) AS lowest_price
        FROM dealers d
        LEFT JOIN wesell_dealer_settings s ON s.dealer_id=d.id
        LEFT JOIN vehicles v ON v.dealer_id=d.id AND v.active=1
        WHERE d.approved=1 AND d.payment_hold_invoice_id IS NULL
          AND strpos(LOWER(d.name), LOWER(?)) >= 1
          AND strpos(LOWER(COALESCE(d.city, '')), LOWER(?)) >= 1
        GROUP BY d.id, d.name, d.city, d.zip_code, (s.logo_png IS NOT NULL)
        ORDER BY LOWER(d.name), d.id
    """, (name, "" if is_zip or use_location else location)).fetchall()

    dealers = []
    missing_location = 0
    if not error:
        for row in rows:
            dealer = dict(row)
            if origin is not None:
                zip_code = (dealer.get("zip_code") or "").strip()
                point = valid_point(zip_coordinates(zip_code)) if re.fullmatch(r"[0-9]{5}", zip_code) else None
                if point is None:
                    missing_location += 1
                    continue
                miles = distance_miles(origin, point)
                if miles > int(radius):
                    continue
                dealer["distance_miles"] = round(miles, 1)
            dealers.append(dealer)
        if origin is not None:
            dealers.sort(key=lambda dealer: (dealer["distance_miles"], dealer["name"].casefold(), dealer["id"]))

    return dict(dealers=dealers, q=name, location=location, radius=radius, radii=RADII,
                nearby=origin is not None, device_location=use_location and origin is not None,
                search_error=error, missing_location=missing_location,
                filtered=bool(name or location or use_location))
