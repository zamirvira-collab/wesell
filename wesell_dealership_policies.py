"""Dealership policy pages, versioned acceptance, and owner review."""
from hashlib import sha256
import json

from flask import abort, current_app, g, make_response, redirect, render_template_string, request, session, url_for


VERSION = "1.0"
POLICIES = {
    "safety": ("Dealership Safety Policy", (
        ("Listings and vehicles", "List vehicles you are authorized to sell. Keep prices, mileage, ownership and condition disclosures accurate. Remove sold listings and pause listings for vehicles that cannot be safely shown or driven."),
        ("Appointments and test drives", "Use your dealership or another staffed public business location during business hours. Explain your test-drive procedures before the appointment, verify eligibility through your dealership’s process, and stop the appointment if a vehicle or the circumstances are unsafe."),
        ("Fraud and incident reporting", "Do not request payment credentials, driver’s license images or credit documents through WE-SELL inquiries. Report suspected impersonation, fraud, unsafe listings, or misuse through your WE-SELL support contact. For an immediate threat, contact local emergency services."),
    )),
    "privacy": ("Dealership Privacy Notice", (
        ("Dealership and staff information", "WE-SELL uses dealership and staff account details to verify and administer access, send operational notices, and support inventory, inquiries, agreements and billing. Store names and contact details entered as public profile fields can be displayed on marketplace listings."),
        ("Buyer inquiries", "WE-SELL can share inquiry details with the dealership associated with the listing. Use buyer information to respond to the inquiry or handle the requested transaction. Limit access to authorized staff, respect buyer contact preferences, and obtain any separate permission needed for unrelated marketing."),
        ("Provider connections and sensitive information", "Inventory connections exchange listing information such as vehicle details, prices and photos. Keep connection credentials private. Use your dealership’s approved systems for identity, financing and payment information. Do not enter these details in listings or inquiry messages."),
        ("Requests and incidents", "Use your WE-SELL support contact to request access, corrections or deletion of dealership account information, or to report unauthorized access. The dealership handles privacy requests relating to information it collects in its own systems."),
    )),
    "cookies": ("Dealership Cookie Notice", (
        ("Portal session", "The dealership portal uses a session cookie to keep you signed in and to verify that a form submission belongs to your session. The cookie is used for dealership account access and sign-in security."),
        ("Your browser controls", "You can clear or block cookies in your browser. Blocking the portal’s session cookie can prevent sign-in and form submissions. Signing out ends your current portal session."),
        ("External services", "When you follow a link to a payment, signing or inventory provider, that service may use its own cookies. Review the provider’s cookie and privacy notices on its website."),
    )),
    "terms": ("Dealership Portal Terms of Use", (
        ("Authorized use", "Use the portal only for the dealership you are authorized to represent. Give staff their own accounts, remove access when employment or duties change, and notify WE-SELL if an account or connection token may be compromised."),
        ("Listings and communications", "Keep inventory, prices and availability current. Use only content you have permission to publish. Prohibited activity includes impersonation, misleading listings, spam, unauthorized access, and collecting sensitive information through lead messages."),
        ("Marketplace and dealership agreement", "The portal supports listings, inquiries and account administration. Your signed Dealership Marketplace Agreement governs commercial terms including fees, service dates, renewal and cancellation. You are responsible for transactions you arrange with buyers."),
        ("Policy updates", "WE-SELL may issue a new version of these portal policies and ask an authorized dealership representative to review and accept it. WE-SELL may restrict access or remove listings when needed to address fraud, security or misuse."),
    )),
}
CONTENT = json.dumps(POLICIES, ensure_ascii=False, separators=(",", ":"))
RECEIPT_VERSION = f"{VERSION}-{sha256(CONTENT.encode()).hexdigest()[:16]}"

SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_dealer_policy_acceptances (
    dealer_id INTEGER NOT NULL REFERENCES dealers(id),
    policy_version TEXT NOT NULL,
    accepted_by INTEGER NOT NULL,
    accepted_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    policy_snapshot TEXT NOT NULL,
    PRIMARY KEY (dealer_id, policy_version)
);
"""


def init_schema(connect):
    conn = connect()
    try:
        conn.execute("SELECT pg_advisory_xact_lock(779543201)")
        conn.execute(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def enabled():
    return current_app.config["WESELL_DEALER_POLICY_ACTIVE_VERSION"] == RECEIPT_VERSION


def current_acceptance(conn, dealer_id):
    return conn.execute("""
        SELECT accepted_at FROM wesell_dealer_policy_acceptances
        WHERE dealer_id=? AND policy_version=?
    """, (dealer_id, RECEIPT_VERSION)).fetchone()


def enforce(db):
    if request.endpoint == "wesell_dealer_policies" or not enabled():
        return None
    dealer_id = g.user["dealer_id"]
    if not dealer_id or not current_acceptance(db(), dealer_id):
        if request.method not in ("GET", "HEAD"):
            response = private_page(PAGE, policies={}, blocked=True)
            response.status_code = 403
            return response
        return redirect(url_for("wesell_dealer_policies"), code=303)
    return None


def private_page(template, **context):
    response = make_response(render_template_string(template, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def register(app, owner_portal, db, dealer_required, owner_required):
    import os
    active_version = os.environ.get("WESELL_DEALER_POLICY_ACTIVE_VERSION", "")
    if active_version and active_version != RECEIPT_VERSION:
        raise RuntimeError("The configured dealership policy version does not match the installed policy text.")
    app.config["WESELL_DEALER_POLICY_ACTIVE_VERSION"] = active_version

    @app.route("/dealer/policies", methods=["GET", "POST"])
    @dealer_required
    def wesell_dealer_policies():
        conn = db()
        user = g.user
        if not user["dealer_id"]:
            abort(403)
        dealer = conn.execute("SELECT id, name, approved FROM dealers WHERE id=?", (user["dealer_id"],)).fetchone()
        if not dealer:
            abort(404)
        active = enabled()
        can_accept = bool(dealer["approved"] and not g.get("wesell_staff"))
        accepted = current_acceptance(conn, dealer["id"])
        if request.method == "POST":
            if not active or not can_accept:
                abort(403)
            if request.form.get("version") != RECEIPT_VERSION or set(request.form.getlist("policy")) != set(POLICIES):
                abort(400, "Review and acknowledge all four current policies.")
            locked = conn.execute("SELECT approved FROM dealers WHERE id=? FOR UPDATE", (dealer["id"],)).fetchone()
            if not locked or not locked["approved"]:
                abort(403)
            staff = conn.execute("SELECT 1 FROM wesell_dealer_staff WHERE user_id=?", (user["id"],)).fetchone()
            if staff:
                abort(403)
            conn.execute("""
                INSERT INTO wesell_dealer_policy_acceptances
                    (dealer_id, policy_version, accepted_by, policy_snapshot)
                VALUES (?,?,?,?) ON CONFLICT (dealer_id, policy_version) DO NOTHING
            """, (dealer["id"], RECEIPT_VERSION, user["id"], CONTENT))
            conn.commit()
            return redirect(url_for("dealer_dashboard"), code=303)
        return private_page(
            PAGE, policies=POLICIES, active=active, accepted=accepted, can_accept=can_accept,
            dealer=dealer, version=RECEIPT_VERSION,
        )

    @owner_portal.get("/dealership-policy-acceptance")
    @owner_required
    def dealership_policy_acceptance():
        rows = db().execute("""
            SELECT d.name, d.approved, a.policy_version, a.accepted_by, a.accepted_at
            FROM dealers d LEFT JOIN wesell_dealer_policy_acceptances a ON a.dealer_id=d.id
            ORDER BY d.name,d.id,a.accepted_at DESC
        """).fetchall()
        return private_page(AUDIT, rows=rows, version=RECEIPT_VERSION, active=enabled())


STYLES = """<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5fa;color:#102945;font:16px/1.6 system-ui,sans-serif}
main{max-width:900px;margin:auto;padding:30px 20px 55px}h1{line-height:1.15}h2{font-size:20px;margin:0}
a{color:#184e79;text-underline-offset:3px}section,.panel{background:#fff;border:1px solid #dce4ed;border-radius:12px;padding:19px;margin:16px 0}
summary{font-weight:750;cursor:pointer}ul{padding-left:22px}label{display:flex;gap:9px;align-items:baseline;padding:8px 0}
button{background:#163b60;color:#fff;border:0;padding:10px 14px;font:inherit;font-weight:700;border-radius:8px;cursor:pointer}
.actions{display:flex;gap:12px;flex-wrap:wrap;margin-top:16px}table{width:100%;border-collapse:collapse}
th,td{padding:8px;text-align:left;border-bottom:1px solid #dce4ed}.table{overflow:auto}.muted{color:#465e76}
</style>"""

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Dealership Policies | WE-SELL</title>
""" + STYLES + """</head><body><main>
{% if not active or accepted %}<a style="display:inline-flex;align-items:center;min-height:44px;color:#174c7d;font:600 15px system-ui;text-decoration:none" href="{{ url_for('dealer_dashboard') }}">← Back to overview</a>{% endif %}
<h1>Dealership Policies</h1>
{% if blocked %}<p>Review the current dealership policies before submitting this action.</p>
<a href="{{ url_for('wesell_dealer_policies') }}">Review dealership policies</a>
{% else %}
<p class="muted">{{ dealer.name }} · Version {{ version }}</p>
{% if not active %}<p class="panel">Draft for review. Acceptance is disabled.</p>{% endif %}
{% if accepted %}<p class="panel">Accepted on {{ accepted.accepted_at }}.</p>{% endif %}
{% if active and not accepted and not can_accept %}
<p class="panel">An approved dealership owner must accept these policies before the team can use the portal.</p>
{% endif %}
{% for key, (title, entries) in policies.items() %}
<section id="{{ key }}"><details><summary>{{ title }}</summary>
{% for heading, paragraph in entries %}<p><strong>{{ heading }}</strong><br>{{ paragraph }}</p>{% endfor %}
<p data-wesell-dealership-support>Dealership Support &middot; <a href="mailto:dealerships@gowesell.com">dealerships@gowesell.com</a></p>
</details></section>
{% endfor %}
{% if active and can_accept and not accepted %}
<form class="panel" method="post">
<h2>Policy acknowledgment</h2>
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="version" value="{{ version }}">
<label><input type="checkbox" name="policy" value="safety" required> I agree to the Dealership Safety Policy.</label>
<label><input type="checkbox" name="policy" value="terms" required> I agree to the Dealership Portal Terms of Use.</label>
<label><input type="checkbox" name="policy" value="privacy" required> I acknowledge the Dealership Privacy Notice.</label>
<label><input type="checkbox" name="policy" value="cookies" required> I acknowledge the Dealership Cookie Notice.</label>
<button>Accept and continue</button>
</form>
{% endif %}
<div class="actions">

<form action="{{ url_for('logout') }}" method="post"><input type="hidden" name="csrf" value="{{ csrf }}"><button>Sign out</button></form>
</div>
{% endif %}</main></body></html>"""

AUDIT = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Dealership Policy Acceptance | WE-SELL</title>
""" + STYLES + """</head><body>{% if g.get("ws_owner_sidebar") %}{% include "wesell/_owner_sidebar.html" %}{% endif %}<main>
<a href="{{ url_for('owner_portal.dashboard', section='dealerships') }}">Back to Dealerships</a>
<h1>Dealership Policy Acceptance</h1>
<p class="muted">Current version {{ version }} · {{ 'Acceptance enabled' if active else 'Draft preview' }}</p>
<section class="table"><table><thead><tr><th scope="col">Dealership</th><th scope="col">Status</th>
<th scope="col">Accepted version</th><th scope="col">User ID</th><th scope="col">Accepted at</th></tr></thead>
<tbody>{% for row in rows %}<tr><td>{{ row.name }}</td>
<td>{{ 'Current' if row.policy_version == version else 'Previous version' if row.policy_version else 'No acceptance recorded' }}</td>
<td>{{ row.policy_version or '—' }}</td><td>{{ row.accepted_by or '—' }}</td><td>{{ row.accepted_at or '—' }}</td></tr>
{% else %}<tr><td colspan="5">No dealerships.</td></tr>{% endfor %}</tbody></table></section>
</main></body></html>"""
