"""Partner inventory sync for WE-SELL dealership listings and rental fleet feeds."""

from dataclasses import dataclass
from hashlib import sha256
import hmac
import json
import re
import secrets
from urllib.parse import urlsplit

from flask import abort, jsonify, make_response, redirect, render_template_string, request, url_for


MAX_BODY = 1024 * 1024
MAX_ROWS = 2500
MAX_REVISION = 9223372036854775807
FEED = re.compile(r"WS[0-9]{10,19}")
TOKEN = re.compile(r"[0-9a-f]{64}")
VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")

SCHEMA = """
    CREATE TABLE IF NOT EXISTS wesell_dealer_feed_connections (
        dealer_id INTEGER PRIMARY KEY REFERENCES dealers(id) ON DELETE CASCADE,
        token_hash TEXT,
        last_revision BIGINT NOT NULL DEFAULT 0,
        last_digest TEXT,
        last_count INTEGER NOT NULL DEFAULT 0,
        last_success TIMESTAMPTZ,
        last_error TEXT
    );
    ALTER TABLE wesell_dealer_feed_connections ADD COLUMN IF NOT EXISTS dc_account TEXT;
    CREATE UNIQUE INDEX IF NOT EXISTS wesell_dc_account_unique ON wesell_dealer_feed_connections(dc_account);
    ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS dc_photos TEXT[] DEFAULT ARRAY[]::TEXT[];
    CREATE TABLE IF NOT EXISTS wesell_dealer_feed_items (
        dealer_id INTEGER NOT NULL REFERENCES wesell_dealer_feed_connections(dealer_id) ON DELETE CASCADE,
        external_id TEXT NOT NULL,
        vehicle_id INTEGER NOT NULL UNIQUE REFERENCES vehicles(id) ON DELETE CASCADE,
        PRIMARY KEY (dealer_id, external_id)
    );
"""


class InvalidFeed(ValueError):
    pass


class FeedConflict(ValueError):
    pass


class UnauthorizedFeed(ValueError):
    pass


@dataclass(frozen=True)
class Vehicle:
    external_id: str
    vin: str
    active: int
    fields: tuple
    photos: tuple = ()


def text_field(item, key, maximum, required=False):
    value = item.get(key, "")
    if not isinstance(value, str):
        raise InvalidFeed(f"{key} must be text.")
    result = value.strip()
    if (required and not result) or len(result) > maximum or "\0" in result:
        raise InvalidFeed(f"Invalid {key}.")
    return result


def integer_field(item, key, low, high):
    value = item.get(key)
    if type(value) is not int or not low <= value <= high:
        raise InvalidFeed(f"Invalid {key}.")
    return value


def normalize_snapshot(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("vehicles"), list):
        raise InvalidFeed("Expected an object with a vehicles array.")
    revision = integer_field(payload, "revision", 1, MAX_REVISION)
    if payload.get("mode") != "full":
        raise InvalidFeed("Set mode to full for a complete dealership inventory export.")
    account = payload.get("dealercenter_account")
    if "dealercenter_account" in payload and (not isinstance(account, str) or not re.fullmatch(r"[0-9]{1,30}", account)):
        raise InvalidFeed("Invalid DealerCenter account.")
    raw = payload["vehicles"]
    if account and not raw:
        raise InvalidFeed("Empty DealerCenter exports are blocked.")
    if len(raw) > MAX_ROWS:
        raise InvalidFeed(f"At most {MAX_ROWS} vehicles are supported per export.")
    if not raw and payload.get("confirm_empty") is not True:
        raise InvalidFeed("An empty export requires confirm_empty=true.")

    vehicles, external_ids, vins = [], set(), set()
    for position, item in enumerate(raw, 1):
        try:
            if not isinstance(item, dict):
                raise InvalidFeed("Each vehicle must be an object.")
            external = text_field(item, "external_id", 120, required=True)
            vin = text_field(item, "vin", 17, required=True).upper()
            if not VIN.fullmatch(vin):
                raise InvalidFeed("Invalid VIN.")
            if external in external_ids or vin in vins:
                raise InvalidFeed("Duplicate external ID or VIN.")
            external_ids.add(external)
            vins.add(vin)
            status = text_field(item, "status", 24, required=True).lower()
            if status not in {"active", "sold", "inactive"}:
                raise InvalidFeed("Status must be active, sold or inactive.")
            image = text_field(item, "image_url", 2000)
            photos = item.get("photo_urls", [image] if image else [])
            if (not isinstance(photos, list) or len(photos)>80 or
                    (photos[0] if photos else "") != image):
                raise InvalidFeed("Invalid photo list or primary photo.")
            for link in photos:
                if not isinstance(link,str) or len(link)>2000 or any(ch.isspace() for ch in link) or re.search(r"""[\x00-\x20'"()<>\\]""",link):
                    raise InvalidFeed("Invalid photo URL. Encode special characters.")
                try:
                    parsed = urlsplit(link)
                    valid = parsed.scheme == "https" and parsed.hostname and parsed.username is None
                    _ = parsed.port
                except ValueError:
                    valid = False
                if not valid:
                    raise InvalidFeed("Photo URL must use HTTPS without credentials.")
            condition = text_field(item, "condition", 4).lower() or "used"
            if condition not in {"new", "used"}:
                raise InvalidFeed("Condition must be new or used.")
            zip_code = text_field(item, "zip_code", 5)
            if zip_code and not re.fullmatch(r"[0-9]{5}", zip_code):
                raise InvalidFeed("Invalid ZIP code.")
            fields = (
                integer_field(item, "year", 1980, 2100),
                text_field(item, "make", 50, required=True),
                text_field(item, "model", 50, required=True),
                text_field(item, "trim", 80),
                integer_field(item, "price", 0, 10000000),
                integer_field(item, "mileage", 0, 2000000),
                image,
                text_field(item, "description", 2000),
                zip_code,
                condition,
            )
            vehicles.append(Vehicle(external, vin, int(status == "active"), fields, tuple(photos)))
        except InvalidFeed as error:
            raise InvalidFeed(f"Vehicle {position}: {error}") from error

    canonical = sorted((item.external_id, item.vin, item.active, item.fields) for item in vehicles)
    if account:
        canonical = [account, canonical, sorted((v.external_id,v.photos) for v in vehicles)]
    digest = sha256(json.dumps(canonical, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    return revision, digest, vehicles, account


def init_schema(connect):
    conn = connect()
    try:
        conn.execute("SELECT pg_advisory_xact_lock(1745143291)")
        conn.execute("""
            ALTER TABLE dealers ADD COLUMN IF NOT EXISTS wesell_inventory_feed_id TEXT
            GENERATED ALWAYS AS ('WS' || lpad(id::text, greatest(10, length(id::text)), '0')) STORED
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS wesell_dealers_inventory_feed_id_unique
            ON dealers (wesell_inventory_feed_id)
        """)
        conn.execute(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def authenticate(conn, feed_id, token_hash):
    dealer = conn.execute("""
        SELECT id, approved FROM dealers WHERE wesell_inventory_feed_id=? FOR UPDATE
    """, (feed_id,)).fetchone()
    if not dealer or dealer["approved"] != 1:
        raise UnauthorizedFeed()
    row = conn.execute("""
        SELECT dealer_id, dc_account, token_hash, last_revision, last_digest, last_count
        FROM wesell_dealer_feed_connections WHERE dealer_id=? FOR UPDATE
    """, (dealer["id"],)).fetchone()
    if not row or not row["token_hash"] or not hmac.compare_digest(row["token_hash"], token_hash):
        raise UnauthorizedFeed()
    return row


def sync_dealership(conn, feed_id, token_hash, snapshot):
    revision, digest, vehicles, account = snapshot
    connection = authenticate(conn, feed_id, token_hash)
    dealer_id = connection["dealer_id"]
    if connection["dc_account"] != account:
        raise FeedConflict("DealerCenter account does not match the owner mapping.")
    previous = connection["last_revision"]
    if revision == previous and hmac.compare_digest(connection["last_digest"] or "", digest):
        return dict(ok=True, revision=revision, imported=connection["last_count"], replayed=True)
    if revision <= previous:
        raise FeedConflict("Revision is older than the last accepted export or its contents differ.")

    listings = conn.execute("""
        SELECT v.id, v.vin, v.active, f.external_id FROM vehicles v
        LEFT JOIN wesell_dealer_feed_items f ON f.vehicle_id=v.id
        WHERE v.dealer_id=?
    """, (dealer_id,)).fetchall()
    by_external = {row["external_id"]: row for row in listings if row["external_id"] is not None}
    if account:
        old = {k for k,v in by_external.items() if v["active"]}
        current = {v.external_id for v in vehicles if v.active}
        if not current or len(old-current)*5 > len(old):
            raise FeedConflict("More than 20% would disappear or no active stock remains. Review the full export.")
    by_vin = {}
    for row in listings:
        by_vin.setdefault((row["vin"] or "").strip().upper(), []).append(row["id"])
    for vehicle in vehicles:
        existing = by_external.get(vehicle.external_id)
        if any(not existing or row_id != existing["id"] for row_id in by_vin.get(vehicle.vin, ())):
            raise FeedConflict("A VIN already belongs to another listing for this dealership. Review it before importing.")
        if existing and (existing["vin"] or "").strip().upper() != vehicle.vin:
            raise FeedConflict("A feed vehicle ID already belongs to a different VIN. Review the provider mapping.")
        values = (*vehicle.fields, vehicle.vin, vehicle.active)
        if existing:
            conn.execute("""
                UPDATE vehicles SET year=?,make=?,model=?,trim=?,price=?,mileage=?,image_url=?,
                    description=?,zip_code=?,condition=?,vin=?,active=?
                WHERE dealer_id=? AND id=?
            """, (*values, dealer_id, existing["id"]))
        else:
            created = conn.execute("""
                INSERT INTO vehicles(year,make,model,trim,price,mileage,image_url,description,
                    zip_code,condition,vin,active,dealer_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id
            """, (*values, dealer_id)).fetchone()
            conn.execute("""
                INSERT INTO wesell_dealer_feed_items (dealer_id,external_id,vehicle_id)
                VALUES(?,?,?)
            """, (dealer_id, vehicle.external_id, created["id"]))
        if account:
            vehicle_id = existing["id"] if existing else created["id"]
            conn.execute("UPDATE vehicles SET dc_photos=?::text[] WHERE dealer_id=? AND id=?",
                         (list(vehicle.photos),dealer_id,vehicle_id))
    hidden = conn.execute("""
        UPDATE vehicles SET active=0
        WHERE dealer_id=? AND active=1 AND id IN (
            SELECT vehicle_id FROM wesell_dealer_feed_items
            WHERE dealer_id=? AND NOT (external_id = ANY(?::text[]))
        )
    """, (dealer_id, dealer_id, [vehicle.external_id for vehicle in vehicles])).rowcount
    conn.execute("""
        UPDATE wesell_dealer_feed_connections
        SET last_revision=?,last_digest=?,last_count=?,last_success=CURRENT_TIMESTAMP,last_error=NULL
        WHERE dealer_id=?
    """, (revision, digest, len(vehicles), dealer_id))
    return dict(ok=True, revision=revision, imported=len(vehicles), absent_hidden=hidden, replayed=False)


def read_snapshot():
    if request.mimetype != "application/json":
        abort(415)
    if request.content_length is not None and request.content_length > MAX_BODY:
        abort(413)
    raw = request.stream.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        abort(413)
    try:
        return normalize_snapshot(json.loads(raw))
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise InvalidFeed("Invalid JSON export.") from error


def record_error(conn, feed_id, token_hash, message):
    conn.execute("""
        UPDATE wesell_dealer_feed_connections c SET last_error=?
        FROM dealers d WHERE c.dealer_id=d.id AND d.wesell_inventory_feed_id=? AND c.token_hash=?
    """, (str(message)[:240], feed_id, token_hash))
    conn.commit()


def private_response(html):
    response = make_response(html)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def register_routes(portal, db, owner_required, csrf, verify_csrf):
    @portal.post("/inventory-sync/dealercenter/<feed_id>")
    @portal.post("/inventory-sync/dealership/<feed_id>")
    def receive_dealer_inventory(feed_id):
        authorization = request.headers.get("Authorization", "").split(None, 1)
        if (not FEED.fullmatch(feed_id) or len(authorization) != 2 or authorization[0].lower() != "bearer"
                or not TOKEN.fullmatch(authorization[1])):
            return jsonify(error="Unauthorized inventory connection."), 401
        conn = db()
        token_hash = sha256(authorization[1].encode()).hexdigest()
        try:
            snapshot = read_snapshot()
            if ("/dealercenter/" in request.path) != bool(snapshot[3]):
                raise InvalidFeed("Use the correct endpoint for this feed type.")
            result = sync_dealership(conn, feed_id, token_hash, snapshot)
            conn.commit()
        except UnauthorizedFeed:
            conn.rollback()
            return jsonify(error="Unauthorized inventory connection."), 401
        except (InvalidFeed, FeedConflict) as error:
            conn.rollback()
            record_error(conn, feed_id, token_hash, error)
            return jsonify(error=str(error)), 409 if isinstance(error, FeedConflict) else 400
        return jsonify(result)

    @portal.route("/inventory-sync", methods=["GET", "POST"], endpoint="inventory_sync_status")
    @portal.route("/inventory-sync/dealership", methods=["GET", "POST"])
    @owner_required
    def dealership_inventory_sync():
        if request.endpoint == "owner_portal.inventory_sync_status" and request.method in {"GET", "HEAD"}:
            return redirect(url_for("owner_portal.dealership_inventory_sync"))
        conn = db()
        secret = None
        feed_id = None
        if request.method == "POST":
            verify_csrf()
            feed_id = request.form.get("feed_id", "")
            action = request.form.get("action")
            if not FEED.fullmatch(feed_id) or action not in {"rotate", "revoke", "bind"}:
                abort(400)
            dealer = conn.execute("""
                SELECT id,approved FROM dealers WHERE wesell_inventory_feed_id=? FOR UPDATE
            """, (feed_id,)).fetchone()
            if not dealer or (action == "rotate" and dealer["approved"] != 1):
                abort(404)
            if action == "bind":
                account = request.form.get("account","").strip()
                if not dealer["approved"] or not re.fullmatch(r"[0-9]{1,30}", account):
                    abort(400)
                conn.execute("SELECT pg_advisory_xact_lock(1745143292)")
                if conn.execute("SELECT 1 FROM wesell_dealer_feed_connections WHERE dc_account=? OR (dealer_id=? AND (dc_account IS NOT NULL OR last_revision>0))", (account,dealer["id"])).fetchone():
                    conn.rollback()
                    return "Account already linked or existing sync needs review.",409
                conn.execute("""INSERT INTO wesell_dealer_feed_connections(dealer_id,dc_account)
                    VALUES(?,?) ON CONFLICT(dealer_id) DO UPDATE SET dc_account=excluded.dc_account""",
                    (dealer["id"],account))
                conn.commit()
                return redirect(url_for("owner_portal.dealership_inventory_sync"))
            linked = conn.execute("SELECT dc_account FROM wesell_dealer_feed_connections WHERE dealer_id=?", (dealer["id"],)).fetchone()
            is_dc = bool(linked and linked["dc_account"])
            secret = secrets.token_hex(32) if action == "rotate" else None
            token_hash = sha256(secret.encode()).hexdigest() if secret else None
            conn.execute("""
                INSERT INTO wesell_dealer_feed_connections(dealer_id,token_hash)
                VALUES(?,?) ON CONFLICT(dealer_id) DO UPDATE SET token_hash=excluded.token_hash
            """, (dealer["id"], token_hash))
            conn.commit()
        dealers = conn.execute("""
            SELECT d.name,d.approved,d.wesell_inventory_feed_id AS feed,c.dc_account,c.last_revision,c.last_count,
                   c.last_success,c.last_error,c.token_hash IS NOT NULL AS has_token
            FROM dealers d LEFT JOIN wesell_dealer_feed_connections c ON c.dealer_id=d.id
            ORDER BY d.name,d.id
        """).fetchall()
        return private_response(render_template_string(
            STATUS_PAGE, title="Dealership Sync", workspace="dealerships",
            is_dc=is_dc if secret else False, dealers=dealers, secret=secret, feed_id=feed_id, csrf=csrf(),
            rotated=request.method == "POST",
        ))

    @portal.get("/inventory-sync/rentals")
    @owner_required
    def rental_inventory_sync():
        conn = db()
        rentals = conn.execute("""
            SELECT c.company_name,c.approved,s.last_success,s.last_error,s.last_count,
                   s.last_revision,s.token_hash IS NOT NULL AS has_token
            FROM rental_companies c LEFT JOIN rental_sync_connections s ON s.company_id=c.id
            WHERE c.closed_at IS NULL ORDER BY c.company_name,c.id
        """).fetchall()
        return private_response(render_template_string(
            STATUS_PAGE, title="Rental Sync", workspace="rentals", rentals=rentals,
        ))


STATUS_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title }} | WE-SELL Owner Portal</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5fa;color:#102945;font:15px/1.55 system-ui,sans-serif}
main{max-width:1230px;margin:auto;padding:26px 22px 48px}a{color:#194d78}h1{margin:13px 0 22px}h2{margin:0 0 10px}
section{background:#fff;border:1px solid #dce4ed;border-radius:12px;padding:18px;margin:18px 0;overflow:auto}
table{width:100%;border-collapse:collapse;min-width:740px}th,td{padding:10px 8px;vertical-align:top;text-align:left;border-bottom:1px solid #e2e9f1}
th{background:#eef3f8}small{display:block;color:#4c637a}code{overflow-wrap:anywhere}form{display:flex;gap:6px;flex-wrap:wrap}
button{background:#153b61;color:white;border:0;border-radius:7px;padding:7px 10px;font:inherit;cursor:pointer}
button[value="revoke"]{background:#f4e7e7;color:#73242a}.token{border-color:#d5ae47}
</style></head><body>{% if g.get("ws_owner_sidebar") %}{% include "wesell/_owner_sidebar.html" %}{% endif %}<main>
<a href="{{ url_for('owner_portal.dashboard', tab='overview', section=workspace) }}">Back to {{ 'Dealerships' if workspace == 'dealerships' else 'Rental Companies' }}</a><h1>{{ title }}</h1>
{% macro state(row) %}{{ 'Unapproved' if not row.approved else 'Awaiting first export' if row.has_token and not row.last_success else 'Received inventory' if row.has_token else 'No active token' }}{% endmacro %}
{% if workspace == 'dealerships' %}
{% if secret %}
<section class="token"><h2>Dealership connection token</h2>
<p>Copy this token into your connector’s secure configuration. It is shown once.</p>
<p><code>{{ secret }}</code></p>
<p>Endpoint <code>{{ '/we-sell-admin/inventory-sync/dealercenter/' ~ feed_id if is_dc else url_for('owner_portal.receive_dealer_inventory', feed_id=feed_id) }}</code></p>
</section>
{% elif rotated %}<p role="status">Dealership connection token revoked.</p>{% endif %}

<section><h2>Dealerships</h2><table><thead><tr><th>Dealership</th><th>Feed ID</th><th>Connection</th><th>Latest accepted export</th><th>Token</th></tr></thead>
<tbody>{% for d in dealers %}<tr><td>{{ d.name }}</td><td><code>{{ d.feed }}</code>
{% if d.dc_account %}<small>DealerCenter · {{ d.dc_account }}</small>
{% elif d.approved and not d.last_revision %}
<form method="post"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="feed_id" value="{{ d.feed }}">
<input name="account" aria-label="DealerCenter account for {{ d.name }}" required pattern="[0-9]{1,30}" placeholder="DealerCenter Account ID">
<button name="action" value="bind">Link DealerCenter</button></form>{% endif %}</td>
<td>{{ state(d) }}{% if d.last_error %}<small>{{ d.last_error }}</small>{% endif %}</td>
<td>{% if d.last_success %}{{ d.last_success }}<small>{{ d.last_count }} rows · Revision {{ d.last_revision }}</small>{% else %}—{% endif %}</td>
<td>{% if d.approved or d.has_token %}<form method="post">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="feed_id" value="{{ d.feed }}">
{% if d.approved %}<button name="action" value="rotate">{{ 'Rotate token' if d.has_token else 'Generate token' }}</button>{% endif %}
{% if d.has_token %}<button name="action" value="revoke">Revoke token</button>{% endif %}
</form>{% endif %}</td></tr>{% else %}<tr><td colspan="5">No dealerships.</td></tr>{% endfor %}</tbody></table></section>
{% else %}
<section><h2>Rental Companies</h2><p>Rental companies generate their own tokens in their Inventory Connection page.</p>
<table><thead><tr><th>Company</th><th>Connection</th><th>Latest accepted export</th></tr></thead>
<tbody>{% for r in rentals %}<tr><td>{{ r.company_name }}</td><td>{{ state(r) }}{% if r.last_error %}<small>{{ r.last_error }}</small>{% endif %}</td>
<td>{% if r.last_success %}{{ r.last_success }}<small>{{ r.last_count }} rows · Revision {{ r.last_revision }}</small>{% else %}—{% endif %}</td></tr>
{% else %}<tr><td colspan="3">No rental companies.</td></tr>{% endfor %}</tbody></table></section>
{% endif %}
</main></body></html>"""

# WESELL_SPLIT_INVENTORY_SYNC_V1


def dealer_sync_summary(conn, dealer_id):
    """Only expose operational facts to this dealer, never tokens or payload errors."""
    return conn.execute("""
        SELECT c.dc_account IS NOT NULL AS linked,
               c.token_hash IS NOT NULL AS configured,
               c.last_error IS NOT NULL AS failed,
               c.last_count,
               to_char(c.last_success AT TIME ZONE 'America/Los_Angeles',
                       'Mon DD, YYYY HH24:MI') AS imported,
               c.last_success < CURRENT_TIMESTAMP - INTERVAL '48 hours' AS overdue,
               count(v.id) AS active_count,
               count(v.id) FILTER (WHERE nullif(trim(v.image_url),'') IS NULL) AS missing_photos
        FROM wesell_dealer_feed_connections c
        LEFT JOIN wesell_dealer_feed_items f ON f.dealer_id=c.dealer_id
        LEFT JOIN vehicles v ON v.id=f.vehicle_id AND v.dealer_id=c.dealer_id AND v.active=1
        WHERE c.dealer_id=?
        GROUP BY c.dealer_id
    """, (dealer_id,)).fetchone()
