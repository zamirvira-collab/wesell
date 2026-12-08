
"""WE-SELL rental inventory sync extension (PostgreSQL)."""
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, request, jsonify, abort, session, render_template_string
from rental_portal import db
from flask import url_for

inventory_sync = Blueprint(
    "inventory_sync",
    __name__,
    url_prefix="/rental-sync"
)

MAX_BODY = 1024 * 1024
CATEGORIES = {
    "mini",
    "economy",
    "compact",
    "midsize",
    "standard",
    "full_size",
    "premium",
    "luxury",
    "sedan",
    "suv",
    "compact_suv",
    "midsize_suv",
    "standard_suv",
    "full_size_suv",
    "premium_suv",
    "luxury_suv",
    "minivan",
    "van",
    "passenger_van",
    "cargo_van",
    "pickup_truck",
    "convertible",
    "sports_car"
}


def init_inventory_sync():
    """Create inventory sync tables in PostgreSQL."""
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rental_sync_connections (
                company_id INTEGER PRIMARY KEY REFERENCES rental_companies(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL,
                feed_url TEXT,
                last_success TEXT,
                last_error TEXT,
                last_count INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rental_sync_items (
                company_id INTEGER NOT NULL REFERENCES rental_companies(id) ON DELETE CASCADE,
                external_id TEXT NOT NULL,
                vehicle_id INTEGER NOT NULL REFERENCES rental_vehicles(id) ON DELETE CASCADE,
                PRIMARY KEY(company_id, external_id),
                UNIQUE(vehicle_id)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_rental_sync_vehicle_company
            ON rental_vehicles(company_id, status)
        """)

        conn.execute("ALTER TABLE rental_sync_connections ADD COLUMN IF NOT EXISTS last_revision BIGINT NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS mileage INTEGER CHECK (mileage >= 0)")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS exterior_color TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS interior_color TEXT NOT NULL DEFAULT ''")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS seating_capacity INTEGER CHECK (seating_capacity BETWEEN 1 AND 100)")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS passenger_capacity INTEGER CHECK (passenger_capacity BETWEEN 1 AND 15)")
        conn.execute("ALTER TABLE rental_vehicles ADD COLUMN IF NOT EXISTS luggage_capacity INTEGER CHECK (luggage_capacity BETWEEN 0 AND 20)")

        conn.execute("ALTER TABLE rental_sync_items ADD COLUMN IF NOT EXISTS photo_revision BIGINT NOT NULL DEFAULT 0")


def _company_id_from_token():
    header = request.headers.get("Authorization", "")

    if not header.startswith("Bearer "):
        abort(401)

    token = header[7:].strip()

    if len(token) != 64 or any(
        c not in "0123456789abcdef" for c in token
    ):
        abort(401)

    digest = hashlib.sha256(token.encode()).hexdigest()

    with db() as conn:
        rows = conn.execute("""
            SELECT c.company_id
            FROM rental_sync_connections c
            JOIN rental_companies p ON p.id=c.company_id
            WHERE p.approved=1
          AND p.terms_accepted IS TRUE
          AND p.compliance_accepted IS TRUE
          AND p.terms_accepted_at IS NOT NULL
          AND p.terms_version='2.3'
        """).fetchall()

        connection_rows = conn.execute("""
            SELECT company_id, token_hash
            FROM rental_sync_connections
        """).fetchall()

    approved = {r["company_id"] for r in rows}

    for row in connection_rows:
        if (
            hmac.compare_digest(row["token_hash"], digest)
            and row["company_id"] in approved
        ):
            return row["company_id"]

    abort(401)


def _validate(payload):
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("vehicles"), list)
    ):
        raise ValueError(
            "Expected JSON object with vehicles array"
        )

    items = payload["vehicles"]

    if len(items) > 500:
        raise ValueError(
            "Maximum 500 vehicles per snapshot"
        )

    seen = set()
    clean = []

    for item in items:
        if not isinstance(item, dict):
            raise ValueError(
                "Every vehicle must be an object"
            )

        external_id = str(
            item.get("external_id", "")
        ).strip()

        if (
            not external_id
            or len(external_id) > 120
            or external_id in seen
        ):
            raise ValueError(
                "Each external_id must be unique, "
                "nonempty and <=120 characters"
            )

        seen.add(external_id)

        try:
            year = int(item["year"])
            rate = Decimal(str(item["daily_rate"]))
            cents = rate * 100
        except (
            KeyError,
            TypeError,
            ValueError,
            InvalidOperation
        ):
            raise ValueError(
                "Invalid year or daily_rate"
            )

        if (
            not 1980 <= year <= 2100
            or not cents.is_finite()
            or cents != cents.to_integral_value()
            or not 0 < cents <= 100000000
        ):
            raise ValueError(
                "Year or daily_rate out of range"
            )

        category = str(
            item.get("category", "")
        ).lower().strip()

        if category not in CATEGORIES:
            raise ValueError("Invalid category")

        status = str(
            item.get("status", "")
        ).lower().strip()

        if status not in (
            "available", "reserved", "rented", "maintenance", "unavailable"
        ):
            raise ValueError("Invalid status")

        fields = [
            str(item.get(key, "")).strip()
            for key in (
                "make",
                "model",
                "pickup_city"
            )
        ]

        if any(
            not x or len(x) > 160
            for x in fields
        ):
            raise ValueError(
                "make, model, pickup_city required"
            )

        description = str(
            item.get("description", "")
        ).strip()

        if len(description) > 2000:
            raise ValueError(
                "Description too long"
            )

        clean.append((
            external_id,
            year,
            *fields[:2],
            category,
            int(cents),
            fields[2],
            description,
            status
        ))

    return clean


# WESELL_PROVIDER_DETAILS_V1
_DETAIL_TEXT = {"vin":17,"trim":100,"body_class":120,"engine":160,"drivetrain":100,"fuel_type":100,"transmission":100,"exterior_color":80,"interior_color":80}


def _provider_details(payload):
    import re
    result = {}
    for item in payload["vehicles"]:
        fields = {}
        for name, limit in _DETAIL_TEXT.items():
            if name not in item:
                continue
            val = item[name]
            if not isinstance(val,str) or len(val.strip()) > limit or "\x00" in val:
                raise ValueError("Invalid vehicle detail: " + name)
            val = val.strip()
            if name == "vin":
                val = val.upper()
                if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}",val):
                    raise ValueError("VIN must be 17 valid characters; omit unknown VIN")
            fields[name] = val
        for name,lo,hi in (("mileage",0,2000000),("seating_capacity",1,100),("passenger_capacity",1,15),("luggage_capacity",0,20)):
            if name in item:
                val = item[name]
                if type(val) is not int or not lo <= val <= hi:
                    raise ValueError("Invalid vehicle detail: " + name)
                fields[name] = val

        if "seating_capacity" in fields:
            seats = fields["seating_capacity"]
            if "passenger_capacity" in fields:
                if fields["passenger_capacity"] != seats:
                    raise ValueError("Conflicting passenger and seating capacity")
            elif seats <= 15:
                fields["passenger_capacity"] = seats
            else:
                fields["passenger_capacity"] = None

        if "passenger_capacity" in fields and "seating_capacity" not in fields:
            fields["seating_capacity"] = fields["passenger_capacity"]

        result[str(item["external_id"]).strip()] = fields
    return result


def _apply_provider_details(conn, company_id, external_id, details):
    if not details:
        return
    vehicle = conn.execute("""SELECT v.id,v.vin,v.archived_at FROM rental_vehicles v
        JOIN rental_sync_items s ON s.vehicle_id=v.id AND s.company_id=v.company_id
        WHERE s.company_id=? AND s.external_id=? FOR UPDATE OF v""",(company_id,external_id)).fetchone()
    if not vehicle:
        raise ValueError("Vehicle mapping not found")
    if vehicle["archived_at"] is not None:
        return
    if "vin" in details:
        vin = details["vin"]
        if vehicle["vin"] and vehicle["vin"] != vin:
            raise ValueError("An assigned VIN cannot be changed")
        if not vehicle["vin"] and conn.execute("SELECT id FROM rental_completed_trips WHERE vehicle_id=? LIMIT 1",(vehicle["id"],)).fetchone():
            raise ValueError("Contact support to assign VIN to a vehicle with rental history")
        if conn.execute("SELECT id FROM rental_vehicles WHERE company_id=? AND id<>? AND upper(vin)=? LIMIT 1",(company_id,vehicle["id"],vin)).fetchone():
            raise ValueError("VIN already exists in this company; contact support to link existing vehicle")
    # Column names originate exclusively from the fixed allowlist above.
    columns = ",".join(name+"=?" for name in details)
    conn.execute("UPDATE rental_vehicles SET "+columns+" WHERE id=? AND company_id=? AND archived_at IS NULL",(*details.values(),vehicle["id"],company_id))


def _decode_provider_photos(payload):
    import base64, binascii
    from io import BytesIO
    from types import SimpleNamespace
    from rental_portal import _normalize_vehicle_photo
    if not isinstance(payload,dict):
        raise ValueError("Expected JSON object")
    revision=payload.get("photo_revision")
    if type(revision) is not int or not 0 < revision <= 9223372036854775807:
        raise ValueError("Positive photo_revision required")
    external_id=payload.get("external_id")
    if not isinstance(external_id,str) or not external_id.strip() or len(external_id.strip())>120:
        raise ValueError("Invalid external_id")
    images=payload.get("photos")
    if not isinstance(images,list) or not 1 <= len(images) <= 8:
        raise ValueError("Send 1 to 8 photos for a full gallery replacement")
    main=payload.get("main_index",0)
    if type(main) is not int or not 0 <= main < len(images):
        raise ValueError("Invalid main_index")
    result=[]; size=0
    for item in images:
        if not isinstance(item,str) or len(item)>6666670:
            raise ValueError("Invalid base64 photo or photo too large")
        try:
            raw=base64.b64decode(item,validate=True)
        except (ValueError,binascii.Error):
            raise ValueError("Invalid base64 photo")
        size+=len(raw)
        if size>12000000:
            raise ValueError("Total original photos must be at most 12 MB")
        result.append(_normalize_vehicle_photo(SimpleNamespace(stream=BytesIO(raw))))
    return external_id.strip(),revision,main,result


@inventory_sync.post("/api/v1/vehicle-photos")
def push_vehicle_photos():
    company_id=_company_id_from_token()
    digest=hashlib.sha256(request.headers["Authorization"][7:].strip().encode()).hexdigest()
    limit=17000000
    if request.mimetype!="application/json":
        return jsonify(error="Content-Type must be application/json"),415
    if request.content_length is None or request.content_length>limit:
        return jsonify(error="Content-Length required, maximum 17 MB"),413
    raw=request.stream.read(limit+1)
    if len(raw)>limit:
        abort(413)
    try:
        external_id,revision,main,photos=_decode_provider_photos(json.loads(raw))
        with db() as conn:
            company=conn.execute("SELECT approved FROM rental_companies WHERE id=? AND terms_accepted IS TRUE AND compliance_accepted IS TRUE AND terms_accepted_at IS NOT NULL AND terms_version='2.3' FOR UPDATE",(company_id,)).fetchone()
            connection=conn.execute("SELECT token_hash FROM rental_sync_connections WHERE company_id=? FOR UPDATE",(company_id,)).fetchone()
            if not company or not company["approved"] or not connection or not hmac.compare_digest(connection["token_hash"],digest):
                abort(403)
            row=conn.execute("""SELECT s.vehicle_id,s.photo_revision,v.archived_at FROM rental_sync_items s
                JOIN rental_vehicles v ON v.id=s.vehicle_id AND v.company_id=s.company_id
                WHERE s.company_id=? AND s.external_id=? FOR UPDATE OF s,v""",(company_id,external_id)).fetchone()
            if not row:
                raise ValueError("Unknown external vehicle ID; sync inventory first")
            if row["archived_at"] is not None:
                raise ValueError("Archived vehicle; gallery unchanged")
            if revision<=row["photo_revision"]:
                raise ValueError("Stale or repeated photo revision")
            # Explicit full-gallery replacement for provider-linked vehicles only.
            conn.execute("DELETE FROM rental_vehicle_photos WHERE vehicle_id=?",(row["vehicle_id"],))
            for i,jpeg in enumerate(photos):
                conn.execute("INSERT INTO rental_vehicle_photos(vehicle_id,jpeg,is_main) VALUES (?,?,?)",(row["vehicle_id"],jpeg,i==main))
            conn.execute("UPDATE rental_sync_items SET photo_revision=? WHERE company_id=? AND external_id=?",(revision,company_id,external_id))
    except (ValueError,UnicodeError) as exc:
        return jsonify(error=str(exc)),400
    return jsonify(ok=True,photo_revision=revision,photos=len(photos))



# WESELL_PROVIDER_PRICING_V1
def _sync_pricing_text(value, name):
    if value is None:
        return ''
    if type(value) not in (str, int, float):
        raise ValueError('Invalid pricing value: ' + name)
    return str(value)


def _provider_pricing(payload):
    from rental_portal import (_PRICING_FIELDS, _pricing_number,
                               _pricing_form_values, _pricing_tax_evidence)
    from rental_portal import _OFFER_FIELDS, _offer_value
    allowed = {key: kind for key, label, kind in _PRICING_FIELDS}
    tax_fields = {'tax_mode', 'county', 'address', 'city', 'zip_code',
                  'manual_rate', 'confirmed', 'manual_confirm'}
    result = {}
    for item in payload['vehicles']:
        updates = {}
        if 'pricing' in item:
            obj = item['pricing']
            if not isinstance(obj, dict) or set(obj) - set(allowed):
                raise ValueError('pricing must be an object with supported pricing fields')
            for key, val in obj.items():
                n = _pricing_number(_sync_pricing_text(val, key), allowed[key])
                if key in ('weekly_rate','monthly_rate','weekend_rate') and n and Decimal(n) <= 0:
                    raise ValueError('Optional rental rates must be positive or null')
                updates[key] = n
        if 'offer' in item:
            offer = item['offer']
            if not isinstance(offer, dict) or set(offer) - set(_OFFER_FIELDS):
                raise ValueError('Invalid offer object')
            updates.update({key: _offer_value(key, value) for key, value in offer.items()})
        if 'tax' in item:
            obj = item['tax']
            if not isinstance(obj, dict) or set(obj) - tax_fields or 'tax_mode' not in obj:
                raise ValueError('tax must be an object with an explicit tax_mode')
            form = {}
            for key in ('tax_mode','county','address','city','zip_code'):
                val = obj.get(key, '')
                if not isinstance(val, str):
                    raise ValueError('Invalid tax field: ' + key)
                form[key] = val
            for key in ('confirmed','manual_confirm'):
                val = obj.get(key, False)
                if type(val) is not bool:
                    raise ValueError('Tax confirmation fields must be JSON booleans')
                form[key] = 'yes' if val else ''
            form['manual_rate'] = _sync_pricing_text(obj.get('manual_rate'), 'manual_rate')
            # Provider attestation only; never use the county reference as a tax quote.
            # No external HTTP lookup is performed by the inventory endpoint.
            form['rate_method'] = 'manual'
            tax_values = _pricing_tax_evidence(_pricing_form_values(form), form)
            updates.update({k:v for k,v in tax_values.items() if k not in allowed and k not in _OFFER_FIELDS})
        result[str(item['external_id']).strip()] = updates
    return result


def _apply_provider_pricing(conn, company_id, external_id, updates, city_changed=False):
    updates = dict(updates)
    # A changed pickup city must not silently reuse prior jurisdiction evidence.
    if city_changed and 'tax_mode' not in updates:
        updates.update(tax_mode='unconfirmed', county='', address='', city='', zip_code='',
                       tax_rate='', tax_source='', tax_verified_date='', tax_area_code='', verified_address='')
    if not updates:
        return
    vehicle = conn.execute("""SELECT v.id,v.archived_at FROM rental_vehicles v
        JOIN rental_sync_items s ON s.vehicle_id=v.id AND s.company_id=v.company_id
        WHERE s.company_id=? AND s.external_id=? FOR UPDATE OF v""",(company_id,external_id)).fetchone()
    if not vehicle:
        raise ValueError('Vehicle mapping not found')
    if vehicle['archived_at'] is not None:
        return
    # Merge only supplied pricing keys; explicit null clears an optional price.
    # Same transaction, company lock and revision as the inventory snapshot.
    result = conn.execute("""INSERT INTO rental_vehicle_pricing_settings(vehicle_id,company_id,settings)
        VALUES (?,?,?::jsonb) ON CONFLICT(vehicle_id) DO UPDATE
        SET settings=rental_vehicle_pricing_settings.settings || EXCLUDED.settings,
            updated_at=CURRENT_TIMESTAMP
        WHERE rental_vehicle_pricing_settings.company_id=EXCLUDED.company_id""",
        (vehicle['id'],company_id,json.dumps(updates)))
    if result.rowcount != 1:
        raise ValueError('Pricing ownership conflict')


def apply_snapshot(company_id, payload, token_digest=None):
    """
    Import a full company inventory snapshot.
    Previously synced vehicles missing from the
    snapshot become unavailable.

    Other companies and manually entered
    vehicles are not modified.
    """

    vehicles = _validate(payload)
    provider_details = _provider_details(payload)
    provider_pricing = _provider_pricing(payload)
    revision = payload.get("revision")
    if type(revision) is not int or not 0 < revision <= 9223372036854775807:
        raise ValueError("A positive integer snapshot revision is required")

    now = datetime.now(
        timezone.utc
    ).isoformat()

    with db() as conn:
        company = conn.execute("SELECT approved FROM rental_companies WHERE id=? AND terms_accepted IS TRUE AND compliance_accepted IS TRUE AND terms_accepted_at IS NOT NULL AND terms_version='2.3' FOR UPDATE", (company_id,)).fetchone()
        if not company or not company["approved"]:
            raise ValueError("Company not approved")
        connection = conn.execute("SELECT last_revision,token_hash FROM rental_sync_connections WHERE company_id=? FOR UPDATE", (company_id,)).fetchone()
        if not connection or (token_digest is not None and not hmac.compare_digest(connection["token_hash"],token_digest)):
            raise ValueError("Connection no longer authorized")
        if revision <= connection["last_revision"]:
            raise ValueError("Stale or repeated snapshot revision")
        conn.execute("SELECT set_config('wesell.status_source','inventory_sync',true)")
        for (
            external_id,
            year,
            make,
            model,
            category,
            cents,
            city,
            description,
            status
        ) in vehicles:

            row = conn.execute("""
                SELECT vehicle_id
                FROM rental_sync_items
                WHERE company_id=?
                  AND external_id=?
            """, (
                company_id,
                external_id
            )).fetchone()

            city_changed = False
            if row:
                existing = conn.execute("SELECT year,make,model,pickup_city FROM rental_vehicles WHERE id=? AND company_id=? FOR UPDATE", (row["vehicle_id"],company_id)).fetchone()
                if not existing or (existing["year"],existing["make"].strip().casefold(),existing["model"].strip().casefold()) != (year,make.casefold(),model.casefold()):
                    raise ValueError("Existing external vehicle ID cannot change year, make or model; contact support")
                city_changed = existing["pickup_city"].strip().casefold() != city.strip().casefold()
                conn.execute("""
                    UPDATE rental_vehicles
                    SET year=?,
                        make=?,
                        model=?,
                        category=?,
                        daily_rate_cents=?,
                        pickup_city=?,
                        description=?,
                        status=?, manual_status_override=FALSE
                    WHERE id=? AND company_id=? AND archived_at IS NULL
                """, (
                    year,
                    make,
                    model,
                    category,
                    cents,
                    city,
                    description,
                    status,
                    row["vehicle_id"],
                    company_id
                ))

            else:
                cur = conn.execute("""
                    INSERT INTO rental_vehicles
                    (
                        company_id,
                        year,
                        make,
                        model,
                        category,
                        daily_rate_cents,
                        pickup_city,
                        description,
                        status
                    )
                    VALUES (?,?,?,?,?,?,?,?,?)
                    RETURNING id
                """, (
                    company_id,
                    year,
                    make,
                    model,
                    category,
                    cents,
                    city,
                    description,
                    status
                ))

                conn.execute("""
                    INSERT INTO rental_sync_items
                    (
                        company_id,
                        external_id,
                        vehicle_id
                    )
                    VALUES (?,?,?)
                """, (
                    company_id,
                    external_id,
                    cur.fetchone()["id"]
                ))

            _apply_provider_details(conn,company_id,external_id,provider_details[external_id])
            _apply_provider_pricing(conn,company_id,external_id,provider_pricing[external_id],city_changed)

        ids = [v[0] for v in vehicles]

        if ids:
            placeholders = ",".join(
                "?" for _ in ids
            )

            conn.execute(f"""
                UPDATE rental_vehicles
                SET status='unavailable', manual_status_override=FALSE
                WHERE archived_at IS NULL AND id IN (
                    SELECT vehicle_id
                    FROM rental_sync_items
                    WHERE company_id=?
                    AND external_id NOT IN (
                        {placeholders}
                    )
                )
            """, [
                company_id,
                *ids
            ])

        else:
            conn.execute("""
                UPDATE rental_vehicles
                SET status='unavailable', manual_status_override=FALSE
                WHERE archived_at IS NULL AND id IN (
                    SELECT vehicle_id
                    FROM rental_sync_items
                    WHERE company_id=?
                )
            """, (company_id,))

        conn.execute("""
            UPDATE rental_sync_connections
            SET last_success=?,
                last_error=NULL,
                last_count=?, last_revision=?
            WHERE company_id=?
        """, (
            now,
            len(vehicles), revision,
            company_id
        ))

    return len(vehicles)


@inventory_sync.post("/api/v1/inventory")
def push_inventory():
    company_id = _company_id_from_token()
    digest = hashlib.sha256(request.headers["Authorization"][7:].strip().encode()).hexdigest()
    if request.content_length is not None and request.content_length > MAX_BODY:
        abort(413)
    if request.mimetype != "application/json":
        return jsonify(error="Content-Type must be application/json"), 415
    raw = request.stream.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        abort(413)
    try:
        payload = json.loads(raw)
        count = apply_snapshot(company_id, payload, digest)
    except ValueError as exc:
        # Only record a bounded error, never the request or credentials.
        with db() as conn:
            conn.execute("UPDATE rental_sync_connections SET last_error=? WHERE company_id=? AND token_hash=?", (str(exc)[:200], company_id, digest))
        return jsonify(error=str(exc)), 400
    return jsonify(ok=True, imported=count, revision=payload["revision"])


@inventory_sync.get("/api/v1/public-vehicles")
def public_vehicles():
    category = request.args.get(
        "category", ""
    ).strip().lower()

    city = request.args.get(
        "city", ""
    ).strip()

    if category and category not in CATEGORIES:
        return jsonify(
            error="Invalid category"
        ), 400

    sql = """
        SELECT
            v.company_id,
            v.id,
            v.year,
            v.make,
            v.model,
            v.category,
            v.daily_rate_cents,
            v.pickup_city,
            v.description,
            p.company_name, (SELECT ph.id FROM rental_vehicle_photos ph WHERE ph.vehicle_id=v.id AND ph.is_main LIMIT 1) AS main_photo_id,
            v.trim,v.body_class,v.engine,v.drivetrain,v.fuel_type,v.transmission,v.mileage,v.exterior_color,v.interior_color,v.seating_capacity,v.passenger_capacity,v.luggage_capacity,
            ARRAY(SELECT ph.id FROM rental_vehicle_photos ph WHERE ph.vehicle_id=v.id ORDER BY ph.is_main DESC,ph.id) AS photo_ids
        FROM rental_vehicles v
        JOIN rental_companies p
          ON p.id=v.company_id
        WHERE p.approved=1
          AND p.terms_accepted IS TRUE
          AND p.compliance_accepted IS TRUE
          AND p.terms_accepted_at IS NOT NULL
          AND p.terms_version='2.3'
          AND v.status='available'
          AND v.archived_at IS NULL
    """

    params = []

    if category:
        sql += " AND v.category=?"
        params.append(category)

    if city:
        sql += """
            AND lower(v.pickup_city)=lower(?)
        """
        params.append(city[:160])

    sql += " ORDER BY v.id DESC LIMIT 100"

    with db() as conn:
        rows = conn.execute(
            sql,
            params
        ).fetchall()

        from wesell_compliance import service_allowed

        allowed = {
            cid: service_allowed(conn, cid)
            for cid in {row["company_id"] for row in rows}
        }

        rows = [
            row for row in rows
            if allowed[row["company_id"]]
        ]

    return jsonify(
        vehicles=[
            {
                **{k:v for k,v in row.items() if k not in ("main_photo_id","photo_ids","company_id")},
                "image_url": url_for("rental_portal.rental_vehicle_photo",photo_id=row["main_photo_id"]) if row["main_photo_id"] else None,
                "photo_urls": [url_for("rental_portal.rental_vehicle_photo",photo_id=i) for i in row["photo_ids"]],
                "daily_rate": (
                    f"{row['daily_rate_cents']/100:.2f}"
                )
            }
            for row in rows
        ]
    )


# WESELL_AUTOMATIC_SYNC_V1
@inventory_sync.post("/connection/token")
def create_connection_token():
    from rental_portal import csrf_token
    from flask import make_response
    company_id = session.get("rental_company_id")
    expected = session.get("csrf", "")
    supplied = request.form.get("csrf", "")
    if not company_id or not expected or not secrets.compare_digest(expected.encode(), supplied.encode()):
        abort(403)
    try:
        token = issue_token(company_id)
    except ValueError:
        abort(403)
    response = make_response(render_template_string("""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>WE-SELL Connection Token</title></head><body style="font:16px Arial;max-width:800px;margin:50px auto;color:#09233e"><h1>New inventory connection token</h1><p>Copy this secret into your rental software's secure server-side configuration. It is displayed only once. Do not email or publish it.</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere;background:#eef2f7;padding:20px">{{ token }}</pre><p>Any old token is now invalid. Keep increasing the snapshot revision from the last accepted revision shown on your dashboard.</p><p><a href="/rental-sync/dashboard">Back to inventory connection</a></p></body></html>""", token=token))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@inventory_sync.get("/dashboard")
def sync_dashboard():
    from rental_portal import current_company
    from wesell_compliance import policies_accepted
    from flask import redirect

    account = current_company()
    if not account:
        abort(401)

    with db() as conn:
        if not policies_accepted(conn, account["id"]):
            return redirect(
                url_for("rental_portal.policy_update"),
                code=303
            )

    company_id = session.get(
        "rental_company_id"
    )

    if not company_id:
        abort(401)

    with db() as conn:
        company = conn.execute("""
            SELECT company_name, approved
            FROM rental_companies
            WHERE id=?
        """, (company_id,)).fetchone()

        connection = conn.execute("""
            SELECT
                last_success,
                last_error,
                last_count, last_revision
            FROM rental_sync_connections
            WHERE company_id=?
        """, (company_id,)).fetchone()

    if not company:
        abort(404)

    from rental_portal import csrf_token
    from flask import make_response
    response = make_response(render_template_string("""
    <!doctype html>
    <html>
    <head>
      <meta name="viewport"
            content="width=device-width,initial-scale=1">
      <title>WE-SELL Inventory Sync</title>
      <style>
        body {
          font-family: Arial, sans-serif;
          background: #f4f7fb;
          color: #071d36;
          margin: 0;
        }
        main {
          max-width: 780px;
          margin: 60px auto;
          padding: 32px;
          background: white;
          border-radius: 16px;
          box-shadow: 0 8px 24px #0012;
        }
        a { color: #0b5ba7; }
        .note {
          padding: 16px;
          background: #fff6d5;
          border-radius: 8px;
        }
      </style>
    </head>
    <body>
      <main>
        <h1>WE-SELL Inventory Connection</h1>
        <p>{{ name }}</p>

        <p>
          <b>Last successful sync:</b>
          {{ connection.last_success
             if connection and connection.last_success
             else 'Never' }}
        </p>

        <p>
          <b>Vehicles in last snapshot:</b>
          {{ connection.last_count if connection else 0 }}
        </p>

        <p>
          <b>Last error:</b>
          {{ connection.last_error
             if connection and connection.last_error
             else 'None' }}
        </p>

        <div class="note">
          <h2>Automatic inventory connection</h2>
          <p>Approved companies can connect their rental software using the API below. Send a full inventory snapshot whenever a vehicle, price or status changes, and periodically as a heartbeat.</p>
          <p><b>Endpoint:</b> <code>POST /rental-sync/api/v1/inventory</code> (use your WE-SELL HTTPS host in production).</p>
          <p><b>Authorization:</b> <code>Bearer YOUR_TOKEN</code>; Content-Type: application/json.</p>
          <p><b>Last accepted revision:</b> {{ connection.last_revision if connection else 0 }}. Use a strictly increasing integer for each full snapshot; stale or repeated revisions are rejected. Do not send an empty snapshot unless the entire connected fleet is unavailable.</p>
          <p>Supported status values: available, reserved, rented, maintenance, unavailable. Archived vehicles stay archived until manually restored. Manually entered vehicles are not linked automatically.</p>
          <pre style="white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;max-width:100%;box-sizing:border-box;background:white;padding:12px;line-height:1.5">{% raw %}{"revision":1,"vehicles":[{"external_id":"car-001","year":2017,"make":"Honda","model":"Pilot","category":"suv","daily_rate":"60.00","pickup_city":"San Diego","status":"reserved"}]}{% endraw %}</pre>
          {% if approved %}<form method="post" action="{{ url_for('inventory_sync.create_connection_token') }}" onsubmit="return confirm('Create a new secret? Any existing token will stop working.');"><input type="hidden" name="csrf" value="{{ csrf }}"><button type="submit" style="padding:10px;background:#09233e;color:white;border:0;border-radius:6px;cursor:pointer">{{ 'Rotate connection token' if connection else 'Create connection token' }}</button></form>{% else %}<p>Company approval is required before connecting.</p>{% endif %}
          <p><b>Optional vehicle fields:</b> vin, trim, body_class, engine, drivetrain, fuel_type, transmission, mileage (miles), exterior_color, interior_color, seating_capacity, passenger_capacity (1-15), luggage_capacity (0-20 standard suitcases). Omitted optional fields retain their stored values. VIN cannot be reassigned; duplicate VINs are rejected within the company.</p>
          <p><b>Gallery API:</b> <code>POST /rental-sync/api/v1/vehicle-photos</code> with the same Bearer token. Send <code>external_id</code>, a positive increasing <code>photo_revision</code> per vehicle, <code>main_index</code> (zero-based), and <code>photos</code> (1–8 base64-encoded JPG/PNG/WebP files, up to 5 MB each and 12 MB combined before encoding). This explicitly replaces the gallery of a connected vehicle. No image URLs or archived vehicle updates. Inventory sync must succeed first.</p>
          <pre style="white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:12px">{% raw %}{"external_id":"car-001","photo_revision":1,"main_index":0,"photos":["BASE64_IMAGE_DATA"]}{% endraw %}</pre>
          <p><b>Optional advanced pricing:</b> add a <code>pricing</code> object to each vehicle. Dollar amounts and discount percentages are decimal strings; daily_mileage is a whole number. Omitted fields retain existing values; JSON null clears an optional field. Provider-supplied values overwrite manually entered values for that linked vehicle.</p>
          <pre style="white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;max-width:100%;box-sizing:border-box;background:white;padding:12px;line-height:1.5">{% raw %}{"pricing":{"weekly_rate":"299.00","monthly_rate":"999.00","weekend_rate":"59.00","security_deposit":"250.00","daily_mileage":150,"extra_mileage":"0.35","delivery_fee":"35.00","pickup_fee":"25.00","discount_percent":"10.00"},"tax":{"tax_mode":"unconfirmed","county":"San Diego"}}{% endraw %}</pre>
          <p><b>Optional tax configuration:</b> send a complete <code>tax</code> object, or omit it to retain existing tax configuration (a pickup city change clears old evidence). Modes: unconfirmed, taxable_rental_receipts, provider_confirmed_nontaxable. Confirmed modes require county, address, city, zip_code and confirmed=true. Taxable mode additionally requires manual_rate (percentage) and manual_confirm=true after verification with the official CDTFA address lookup. The API records provider attestation, not independent verification. No county rate is used as a quote. Taxes and prices are not yet used for customer totals.</p>
          <p>Connection requires compatible software that actually sends these updates. WE-SELL does not automatically read arbitrary websites.</p>
        </div>

        <p>
          <a href="/rental-company/dashboard">
            Back to rental dashboard
          </a>
        </p>
      </main>
    </body>
    </html>
    """,
    name=company["company_name"],
    connection=connection, approved=company["approved"], csrf=csrf_token()))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def issue_token(company_id):
    """
    Administrator-only function.
    Run from a trusted CLI, not a public route.
    """

    token = secrets.token_hex(32)

    digest = hashlib.sha256(
        token.encode()
    ).hexdigest()

    with db() as conn:
        exists = conn.execute("""
            SELECT id
            FROM rental_companies
            WHERE id=? AND approved=1
              AND terms_accepted IS TRUE
              AND compliance_accepted IS TRUE
              AND terms_accepted_at IS NOT NULL
              AND terms_version='2.3' FOR UPDATE
        """, (company_id,)).fetchone()

        if not exists:
            raise ValueError(
                "Unknown company ID"
            )

        conn.execute("""
            INSERT INTO rental_sync_connections
            (
                company_id,
                token_hash
            )
            VALUES (?,?)
            ON CONFLICT(company_id)
            DO UPDATE SET
              token_hash=excluded.token_hash
        """, (
            company_id,
            digest
        ))

    return token
