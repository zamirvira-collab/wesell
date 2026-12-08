
"""Standalone WE-SELL owner portal for approving PostgreSQL rental accounts."""

import os
import secrets
import re
from decimal import Decimal
from functools import wraps

from flask import (
    current_app,
    Blueprint,
    abort,
    flash,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)

from werkzeug.security import check_password_hash
from rental_portal import db as rental_db


owner_portal = Blueprint(
    "owner_portal",
    __name__,
    url_prefix="/we-sell-admin"
)


STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f2f5fa;font:15px Arial,sans-serif;color:#102945}
header{background:#061d37;color:#fff;padding:22px max(20px,calc((100% - 1150px)/2));display:flex;justify-content:space-between;align-items:center;gap:12px}
header strong{font-size:23px;color:#ffbf00}
header small{font-size:12px;letter-spacing:2px;color:#cbd9e7}
main{max-width:1150px;margin:36px auto;padding:0 20px}
.panel{background:white;border:1px solid #e1e7f0;border-radius:16px;padding:25px;box-shadow:0 7px 25px #1029450a}
h1{margin:0 0 8px;font-size:28px}
p{color:#61718a;line-height:1.6}
a{color:#145d9e;text-decoration:none}
button,.btn{border:0;border-radius:9px;padding:11px 15px;font-weight:700;cursor:pointer;background:#ffbf00;color:#061d37}
.secondary{background:#eaf0f7;color:#102945}
.danger{background:#ffe5e6;color:#9d2331}
input{width:100%;padding:14px;border:1px solid #cbd6e4;border-radius:9px;margin:7px 0 17px;font-size:15px}
label{font-weight:700}
.login{max-width:460px;margin:65px auto}
.msg{background:#e9f4ff;border-radius:8px;padding:12px 16px;margin:0 0 20px}
.stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:15px;margin:25px 0}
.stat{padding:20px;border:1px solid #e1e7f0;border-radius:13px;background:#fff}
.stat b{display:block;font-size:30px;margin-bottom:7px}
.stat span{color:#60748b}
.table-wrap{overflow-x:auto}
table{width:100%;min-width:760px;border-collapse:collapse}
th,td{padding:15px 10px;text-align:left;border-bottom:1px solid #e6ecf2;vertical-align:middle}
th{font-size:12px;text-transform:uppercase;color:#6a7c8f}
small{color:#74859a}
.pill{display:inline-block;background:#fff1cb;color:#805600;padding:7px 10px;border-radius:20px;font-size:12px;font-weight:700}
.pill.ok{background:#e1f6e9;color:#1a7342}
.actions{display:flex;gap:8px}
.actions form{margin:0}
.header-actions{display:flex;align-items:center;gap:12px}
.header-actions a{color:#fff}
@media(max-width:600px){
    .stats{grid-template-columns:1fr}
    header{flex-wrap:wrap}
}
"""


# ============================================
# OWNER AUTHENTICATION
# ============================================

def owner_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if session.get("we_sell_owner") is not True:
            return redirect(
                url_for("owner_portal.login")
            )

        with rental_db() as conn:
            security_row = conn.execute(
                "SELECT session_version FROM wesell_admin_security WHERE id = 1"
            ).fetchone()

        if not security_row or session.get("owner_session_version") != security_row["session_version"]:
            session.clear()
            return redirect(url_for("owner_portal.login"))

        return fn(*args, **kwargs)

    return wrapper


# ============================================
# CSRF SECURITY
# ============================================

def csrf():
    token = session.get("owner_csrf")

    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session["owner_csrf"] = token

    return token


def verify_csrf():
    token = request.form.get("csrf", "")
    saved_token = session.get("owner_csrf", "")

    if (
        not isinstance(saved_token, str)
        or not token
        or not saved_token
        or not secrets.compare_digest(
            token.encode("utf-8"),
            saved_token.encode("utf-8")
        )
    ):
        abort(
            400,
            "Invalid form token. Refresh the page and try again."
        )


# ============================================
# OWNER LOGIN
# ============================================


import hashlib
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit
from werkzeug.security import generate_password_hash
from flask import make_response


def recovery_page(title, message, reset=False):
    response = make_response(render_template_string("""
    <!doctype html>
    <html lang="en">
    <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>{{ title }} | WE-SELL</title>
        <style>{{ style }}</style>
    </head>
    <body>
        <header><strong>WE-SELL</strong></header>
        <main>
            <div class="panel login">
                <h1>{{ title }}</h1>
                <p>{{ message }}</p>
                <form method="post">
                    <input type="hidden" name="csrf" value="{{ csrf }}">
                    {% if reset %}
                    <label>New password</label>
                    <input type="password" name="password"
                           minlength="12" maxlength="128"
                           autocomplete="new-password" required>
                    <label>Confirm new password</label>
                    <input type="password" name="confirm"
                           autocomplete="new-password" required>
                    
<label style="display:flex;align-items:center;gap:8px;margin:8px 0 18px;font-weight:normal">
    <input type="checkbox"
           style="width:auto;margin:0"
           onchange="this.form.querySelectorAll('input[autocomplete=new-password]').forEach(function(p){p.type=this.checked?'text':'password'}.bind(this))">
    Show passwords
</label>
<button style="width:100%">Reset Password</button>

                    {% else %}
                    <label>Administrator email</label>
                    <input type="email" name="email" required>
                    <button style="width:100%">Send Reset Link</button>
                    {% endif %}
                </form>
                <p><a href="{{ url_for('owner_portal.login') }}">
                    Back to Administrator Sign In
                </a></p>
            </div>
        </main>
    </body>
    </html>
    """, title=title, message=message,
         reset=reset, csrf=csrf(), style=STYLE))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@owner_portal.route("/forgot-password", methods=["GET", "POST"])
def admin_forgot_password():
    message = "Enter your administrator email."

    if request.method == "POST":
        verify_csrf()

        email = request.form.get("email", "").strip().lower()
        expected = os.environ.get("WESELL_ADMIN_EMAIL", "").strip().lower()
        recipient = os.environ.get("WESELL_ADMIN_RECOVERY_EMAIL", "").strip()

        message = "If the account is configured, a recovery email will be sent."

        if expected and recipient and secrets.compare_digest(
            email.encode("utf-8"), expected.encode("utf-8")
        ):
            token = secrets.token_urlsafe(32)
            digest = hashlib.sha256(token.encode()).hexdigest()

            base = os.environ.get("WESELL_PUBLIC_URL", "").rstrip("/")
            parsed = urlsplit(base)

            if not (
                parsed.scheme == "https" and parsed.hostname
                or parsed.scheme == "http"
                and parsed.hostname in ("127.0.0.1", "localhost")
            ):
                abort(503, "Recovery URL is not configured securely")

            with rental_db() as conn:
                row = conn.execute("""
                    UPDATE wesell_admin_security
                    SET reset_token_hash = ?,
                        reset_expires_at = NOW() + INTERVAL '15 minutes',
                        last_reset_request = NOW()
                    WHERE id = 1
                    AND (
                        last_reset_request IS NULL OR
                        last_reset_request < NOW() - INTERVAL '2 minutes'
                    )
                    RETURNING id
                """, (digest,)).fetchone()

            if row:
                link = base + url_for(
                    "owner_portal.admin_reset_password", token=token
                )

                msg = EmailMessage()
                msg["Subject"] = "WE-SELL Administrator Password Reset"
                msg["From"] = os.environ.get("SMTP_FROM") or os.environ["SMTP_USER"]
                msg["To"] = recipient
                msg.set_content(
                    "Reset your WE-SELL administrator password using this link: "
                    + link
                    + ". This link expires in 15 minutes. "
                    + "Ignore this email if you did not request it."
                )

                try:
                    host = os.environ["SMTP_HOST"]
                    port = int(os.environ.get("SMTP_PORT", "587"))
                    context = ssl.create_default_context()

                    if port == 465:
                        with smtplib.SMTP_SSL(host, port, timeout=20,
                                              context=context) as smtp:
                            smtp.login(os.environ["SMTP_USER"],
                                       os.environ["SMTP_PASSWORD"])
                            smtp.send_message(msg)
                    else:
                        with smtplib.SMTP(host, port, timeout=20) as smtp:
                            smtp.starttls(context=context)
                            smtp.login(os.environ["SMTP_USER"],
                                       os.environ["SMTP_PASSWORD"])
                            smtp.send_message(msg)
                except Exception:
                    current_app.logger.error(
                        "Administrator recovery email delivery failed"
                    )

    return recovery_page("Forgot Password", message)


@owner_portal.route("/reset-password/<token>", methods=["GET", "POST"])
def admin_reset_password(token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        abort(400, "Invalid recovery link")

    digest = hashlib.sha256(token.encode()).hexdigest()

    with rental_db() as conn:
        row = conn.execute("""
            SELECT id FROM wesell_admin_security
            WHERE id = 1 AND reset_token_hash = ?
            AND reset_expires_at > NOW()
        """, (digest,)).fetchone()

    if not row:
        abort(400, "Recovery link is invalid or expired")

    message = "Choose a new password with at least 12 characters."

    if request.method == "POST":
        verify_csrf()

        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        if not 12 <= len(password) <= 128:
            message = "Password must contain 12 to 128 characters."
        elif password != confirm:
            message = "Passwords do not match."
        else:
            password_hash = generate_password_hash(password, method="pbkdf2:sha256:600000")

            with rental_db() as conn:
                updated = conn.execute("""
                    UPDATE wesell_admin_security
                    SET password_hash = ?,
                        reset_token_hash = NULL,
                        reset_expires_at = NULL,
                        session_version = session_version + 1,
                        updated_at = NOW()
                    WHERE id = 1 AND reset_token_hash = ?
                    AND reset_expires_at > NOW()
                    RETURNING id
                """, (password_hash, digest)).fetchone()

            if not updated:
                abort(400, "Recovery link is invalid or expired")

            session.clear()
            flash("Password reset successfully. Sign in with your new password.")
            return redirect(url_for("owner_portal.login"))

    return recovery_page("Reset Password", message, reset=True)


@owner_portal.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        verify_csrf()

        email = request.form.get(
            "email", ""
        ).strip().lower()

        password = request.form.get(
            "password", ""
        )

        expected_email = os.environ.get(
            "WESELL_ADMIN_EMAIL", ""
        ).strip().lower()

        with rental_db() as conn:
            security_row = conn.execute(
                "SELECT password_hash, session_version FROM wesell_admin_security WHERE id = 1"
            ).fetchone()

        if not security_row:
            abort(503, "Administrator security unavailable")

        expected_hash = security_row["password_hash"]

        valid = bool(
            expected_email
            and expected_hash
            and secrets.compare_digest(
                email.encode("utf-8"),
                expected_email.encode("utf-8")
            )
        )

        if valid:
            try:
                valid = check_password_hash(
                    expected_hash,
                    password
                )
            except (ValueError, TypeError):
                valid = False

        if valid:

            session.clear()
            session["we_sell_owner"] = True
            session["owner_session_version"] = security_row["session_version"]

            csrf()

            return redirect(
                url_for("owner_portal.dashboard")
            )

        flash(
            "Incorrect administrator credentials, "
            "or administrator access is not configured."
        )

    return render_template_string(
        """
        <!doctype html>
        <html lang="en">
        <head>
            <meta charset="utf-8">
            <meta name="viewport"
                  content="width=device-width,initial-scale=1">

            <title>Owner Login | WE-SELL</title>

            <style>{{ style }}</style>
        </head>

        <body>

            <header>
                <div>
                    <strong>WE-SELL</strong>
                    <small>OWNER PORTAL</small>
                </div>

                <a style="color:white" href="/">
                    Main website
                </a>
            </header>

            <main>

                <div class="panel login">

                    <h1>Administrator Sign In</h1>

                    <p>
                        Private WE-SELL management access.
                        Rental companies and dealers cannot
                        sign in here.
                    </p>

                    {% for message in get_flashed_messages() %}
                        <div class="msg">
                            {{ message }}
                        </div>
                    {% endfor %}

                    <form method="post">

                        <input type="hidden"
                               name="csrf"
                               value="{{ csrf }}">

                        <label for="email">
                            Administrator email
                        </label>

                        <input id="email"
                               type="email"
                               name="email"
                               required
                               autocomplete="username">

                        <label for="password">
                            Password
                        </label>

                        <div style="position:relative;">
                            <input id="password"
                                   type="password"
                                   name="password"
                                   required
                                   autocomplete="current-password"
                                   style="padding-right:85px;">
                            <button type="button"
                                    aria-controls="password"
                                    aria-label="Show password"
                                    style="position:absolute;right:8px;top:12px;background:transparent;color:#102945;"
                                    onclick="const p=document.getElementById('password');const show=p.type==='password';p.type=show?'text':'password';this.textContent=show?'Hide':'Show';this.setAttribute('aria-label',show?'Hide password':'Show password');">
                                Show
                            </button>
                        </div>

                        <button style="width:100%">
                            Sign In to Owner Portal
                        </button>

                    </form>
                    <p style="text-align:center;margin-top:18px">
                        <a href="{{ url_for('owner_portal.admin_forgot_password') }}">
                            Forgot Password?
                        </a>
                    </p>


                </div>

            </main>

        </body>
        </html>
        """,
        style=STYLE,
        csrf=csrf()
    )


# ============================================
# OWNER DASHBOARD
# ============================================

# WESELL_RENTAL_HISTORY_V1
@owner_portal.get("/rental-vehicles/<int:vehicle_id>/history")
@owner_required
def vehicle_rental_history(vehicle_id):
    from rental_portal import _trip_display
    try:
        page = max(1, min(1000000, int(request.args.get("page", "1"))))
    except ValueError:
        page = 1
    with rental_db() as conn:
        vehicle = conn.execute("SELECT v.id, v.year, v.make, v.model, v.status, v.vin, v.company_id, c.company_name FROM rental_vehicles v JOIN rental_companies c ON c.id=v.company_id WHERE v.id=?", (vehicle_id,)).fetchone()
        if not vehicle:
            abort(404)
        total = conn.execute("SELECT COUNT(*) AS total FROM rental_completed_trips WHERE vehicle_id=?", (vehicle_id,)).fetchone()["total"]
        records = conn.execute("SELECT t.*, (SELECT jsonb_agg(jsonb_build_object('event_type',e.event_type,'actor_company_id',e.actor_company_id,'logged_at',to_char(e.logged_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS') || ' UTC') ORDER BY e.event_id) FROM rental_transaction_events e WHERE e.trip_id=t.id) AS events FROM rental_completed_trips t WHERE t.vehicle_id=? ORDER BY t.pickup_at DESC, t.id DESC LIMIT 51 OFFSET ?", (vehicle_id, (page-1)*50)).fetchall()
    response = current_app.make_response(render_template_string(_OWNER_HISTORY, style=STYLE, vehicle=vehicle, total=total, records=records[:50], page=page, more=len(records)>50, display_time=_trip_display))
    response.headers["Cache-Control"] = "no-store"
    return response


_OWNER_HISTORY = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Rental History | WE-SELL</title><style>{{ style }}</style></head><body><header><div><strong>WE-SELL</strong><small> ADMIN CONTROL CENTER</small></div><a style="color:white" href="{{ url_for('owner_portal.dashboard',tab='fleet') }}">Back to rental inventory</a></header><main><div class="panel"><h1>{{ vehicle.year }} {{ vehicle.make }} {{ vehicle.model }}</h1><p>{{ vehicle.company_name }} · Company #{{ vehicle.company_id }} · Vehicle #{{ vehicle.id }} · {{ vehicle.status|title }}</p><p>Current VIN: {{ vehicle.vin or "Not recorded" }}</p><div class="stat"><b>{{ total }}</b><span>Recorded completed rentals</span></div><div class="table-wrap"><table><thead><tr><th>Rental reference / status</th><th>Customer</th><th>Pickup location</th><th>Pickup date &amp; time</th><th>Drop-off location</th><th>Drop-off date &amp; time</th><th>Activity &amp; evidence</th><th>Print / PDF</th></tr></thead><tbody>{% for r in records %}<tr><td><b>{{ r.reservation_ref }}</b><br>{{ r.transaction_status|title }}</td><td>{{ r.customer_name }}<br><small>Account ID: {{ r.customer_account_id or "Not linked" }}</small></td><td>{{ r.pickup_location }}</td><td>{{ display_time(r.pickup_at,r.pickup_zone) }}</td><td>{{ r.dropoff_location }}</td><td>{{ display_time(r.dropoff_at,r.dropoff_zone) }}</td><td><details><summary style="cursor:pointer;color:#145d9e;font-weight:700">View activity</summary><p>Record entered: {{ display_time(r.recorded_at,'UTC') }}<br>Reported complete: {{ display_time(r.confirmed_at,'UTC') if r.confirmed_at else 'Not captured by earlier version' }}<br>Confirmed by company #{{ r.confirmed_by_company_id or 'Unknown' }}<br>Company at recording: {{ r.company_name_snapshot or 'Not captured' }}<br>VIN at recording: {{ r.vehicle_vin_snapshot or 'Not captured' }}</p>{% for e in r.events or [] %}<p><b>{{ 'Completed rental reported' if e.event_type=='completed_rental_reported' else 'Existing record imported into audit log' if e.event_type=='legacy_record_imported' else e.event_type }}</b><br>{{ e.logged_at }}<br>{{ 'Company #' ~ e.actor_company_id if e.actor_company_id else 'System migration' }}</p>{% else %}<p>No audit events recorded.</p>{% endfor %}<small>Provider-reported details, not independent proof of pickup or return.</small></details></td><td><a class="btn secondary" href="{{ url_for('owner_portal.print_rental_record',trip_id=r.id) }}">Print / PDF</a></td></tr>{% else %}<tr><td colspan="8">No completed rentals recorded.</td></tr>{% endfor %}</tbody></table></div><p>{% if page>1 %}<a href="{{ url_for('owner_portal.vehicle_rental_history',vehicle_id=vehicle.id,page=page-1) }}">Previous</a> · {% endif %}Page {{ page }}{% if more %} · <a href="{{ url_for('owner_portal.vehicle_rental_history',vehicle_id=vehicle.id,page=page+1) }}">Next</a>{% endif %}</p></div></main></body></html>"""


# WESELL_AVAILABILITY_V1
@owner_portal.get("/rental-vehicles/<int:vehicle_id>/status-history")
@owner_required
def rental_status_history(vehicle_id):
    from flask import make_response
    try:
        p = max(1, min(1000000, int(request.args.get("page", "1"))))
    except ValueError:
        p = 1
    with rental_db() as conn:
        vehicle = conn.execute("SELECT v.id,v.year,v.make,v.model,v.status,c.company_name FROM rental_vehicles v JOIN rental_companies c ON c.id=v.company_id WHERE v.id=?", (vehicle_id,)).fetchone()
        if not vehicle:
            abort(404)
        events = conn.execute("SELECT previous_status,new_status,source,to_char(changed_at AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS') AS changed_at FROM rental_vehicle_status_events WHERE vehicle_id=? ORDER BY id DESC LIMIT 51 OFFSET ?", (vehicle_id,(p-1)*50)).fetchall()
    response = make_response(render_template_string(_WESELL_STATUS_HISTORY, style=STYLE, vehicle=vehicle, events=events[:50], page=p, more=len(events)>50))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@owner_portal.get("/")
@owner_required
def dashboard():
    sections = {
        "dealers": ("Dealerships", "", []),
        "customers": ("Customers", "SELECT id, name, email, phone, created_at FROM users WHERE role='buyer' ORDER BY id DESC", ["ID", "Name", "Email", "Phone", "Registered"]),
        "sales": ("Sales inventory", "SELECT v.id, v.year, v.make, v.model, d.name AS dealer, v.price, CASE WHEN v.active=1 AND d.approved=1 THEN 'Active' ELSE 'Hidden' END AS status FROM vehicles v JOIN dealers d ON d.id=v.dealer_id ORDER BY v.id DESC", ["ID", "Year", "Make", "Model", "Dealer", "Price ($)", "Status"]),
        "fleet": ("Rental inventory", "SELECT v.id, v.year, v.make, v.model, c.company_name, ROUND(v.daily_rate_cents/100.0,2) AS daily_rate, v.status, (SELECT COUNT(*) FROM rental_completed_trips t WHERE t.vehicle_id=v.id) AS times_rented FROM rental_vehicles v JOIN rental_companies c ON c.id=v.company_id ORDER BY v.id DESC", ["ID", "Year", "Make", "Model", "Company", "Daily rate ($)", "Status", "Times rented"]),
        "leads": ("Inquiries and appointments", "SELECT l.id, u.name AS buyer, d.name AS dealer, l.status, l.appointment_time, l.created_at FROM leads l JOIN users u ON u.id=l.buyer_id JOIN dealers d ON d.id=l.dealer_id ORDER BY l.id DESC", ["ID", "Buyer", "Dealer", "Status", "Appointment", "Created"]),
    }
    tab = request.args.get("tab", "overview")
    if tab == "dealership_billing":
        return redirect(url_for("owner_portal.wesell_owner_dealer_billing",
                                dealer=request.args.get("dealer"), page=request.args.get("page")))

    dealer_pending = tab == "dealers" and request.args.get("status") == "pending"
    dealer_query = request.args.get("q", "").strip()[:120] if tab == "dealers" else ""
    dealer_history_id = request.args.get("history", type=int) if tab == "dealers" else None
    dealer_history = []
    dealer_legal_records = None

    customer_query = request.args.get("q", "").strip()[:120] if tab == "customers" else ""
    customer_status = request.args.get("status", "") if tab == "customers" else ""
    if customer_status not in ("active", "suspended"):
        customer_status = ""
    history_id = request.args.get("history", type=int) if tab == "customers" else None
    customer_history = []
    if tab not in ("overview", "rentals", "payments", "billing", "dealership_billing", *sections):
        abort(404)
    try:
        page = max(1, min(1000000, int(request.args.get("page", "1"))))
    except ValueError:
        page = 1
    rows, companies, columns = [], [], []
    # WESELL_OWNER_BILLING_V1
    billing = None
    payment_history = []
    with rental_db() as conn:
        stats = conn.execute("""SELECT
            (SELECT COUNT(*) FROM dealers) AS dealers,
            (SELECT COUNT(*) FROM dealers WHERE COALESCE(approved, 0)=0 AND rejected_at IS NULL AND revoked_at IS NULL) AS pending_dealers,
            (SELECT COUNT(*) FROM users WHERE role='buyer') AS customers,
            (SELECT COUNT(*) FROM vehicles) AS sales,
            (SELECT COUNT(*) FROM rental_companies) AS rentals,
            (SELECT COUNT(*) FROM rental_companies WHERE approved=0 AND rejected_at IS NULL AND closed_at IS NULL) AS pending,
            (SELECT COUNT(*) FROM rental_vehicles) AS fleet,
            (SELECT COUNT(*) FROM leads) AS leads,
            (SELECT COUNT(*) FROM leads WHERE status='confirmed') AS appointments
        """).fetchone()

        if tab == "customers":
            rows = conn.execute("""
                SELECT id, name, email, created_at, customer_suspended_at
                FROM users
                WHERE role='buyer'
                  AND (? = '' OR name ILIKE ? OR email ILIKE ?)
                  AND (? = '' OR (customer_suspended_at IS NOT NULL) = ?)
                ORDER BY id DESC
                LIMIT 51 OFFSET ?
            """, (customer_query, "%" + customer_query + "%", "%" + customer_query + "%",
                  customer_status, customer_status == "suspended", (page-1)*50)).fetchall()
            if history_id:
                customer_history = conn.execute("""
                    SELECT h.owner_id, h.action, h.rule, h.reason, h.created_at
                    FROM wesell_customer_access_history h JOIN users u ON u.id=h.customer_id
                    WHERE h.customer_id=? AND u.role='buyer'
                    ORDER BY h.id DESC LIMIT 50
                """, (history_id,)).fetchall()

        elif tab == "dealers":
            pending = 'COALESCE(approved, 0)=0 AND rejected_at IS NULL AND revoked_at IS NULL'
            rows = conn.execute(f"""
                SELECT d.id, d.name, d.city, d.email, d.sales_phone, d.rejection_reason,
                    d.created_at,
                    (SELECT u.name FROM users u WHERE u.dealer_id=d.id AND u.role='dealer'
                        ORDER BY u.id LIMIT 1) AS contact_name,
                    CASE WHEN d.approved=1 THEN 'Approved'
                         WHEN d.rejected_at IS NOT NULL THEN 'Rejected'
                         WHEN d.revoked_at IS NOT NULL THEN 'Revoked'
                         ELSE 'Pending' END AS status
                FROM dealers d
                WHERE (NOT ? OR ({pending}))
                  AND (? = '' OR STRPOS(LOWER(d.name), LOWER(?)) > 0
                              OR STRPOS(LOWER(COALESCE(d.city, '')), LOWER(?)) > 0)
                ORDER BY CASE WHEN {pending} THEN 0 ELSE 1 END, d.id DESC
                LIMIT 51 OFFSET ?
            """, (dealer_pending, dealer_query, dealer_query, dealer_query, (page-1)*50)).fetchall()
            if dealer_history_id and 1 <= dealer_history_id <= 2_147_483_647:
                dealer_history = conn.execute("""
                    SELECT h.owner_id, h.action, h.reason, h.created_at, d.name
                    FROM wesell_dealer_review_history h JOIN dealers d ON d.id=h.dealer_id
                    WHERE h.dealer_id=?
                    ORDER BY h.id DESC LIMIT 50
                """, (dealer_history_id,)).fetchall()

                from wesell_dealer_documents import DOCUMENT_TYPES, STATUSES, local_today

                dealer = conn.execute("SELECT name FROM dealers WHERE id=?", (dealer_history_id,)).fetchone()
                if dealer is not None:
                    agreements = conn.execute("""
                        SELECT id, title, term_months FROM wesell_dealer_agreements
                        WHERE dealer_id=? AND status='signed'
                        ORDER BY sent_at DESC, id
                    """, (dealer_history_id,)).fetchall()
                    documents = conn.execute("""
                        SELECT id, kind, filename, status, expires_on FROM wesell_dealer_documents
                        WHERE dealer_id=? ORDER BY created_at DESC, id
                    """, (dealer_history_id,)).fetchall()
                    dealer_legal_records = {
                        "name": dealer["name"], "agreements": agreements, "documents": documents,
                        "types": DOCUMENT_TYPES, "statuses": STATUSES, "today": local_today(),
                    }
        elif tab == "rentals":
            companies = conn.execute("SELECT id, company_name, contact_name, email, phone, city, approved, commission_bps, rejected_at, rejection_reason FROM rental_companies WHERE closed_at IS NULL ORDER BY CASE WHEN approved=1 THEN 0 WHEN rejected_at IS NULL THEN 1 ELSE 2 END, id DESC LIMIT 51 OFFSET ?", ((page-1)*50,)).fetchall()
        # WESELL_DEALERSHIP_BILLING_NAV
        elif tab == "billing":
            billing = conn.execute("""
                SELECT
                    (SELECT COUNT(*) FROM rental_commission_payments
                        WHERE is_test IS FALSE) AS rental_payment_count,
                    (SELECT COALESCE(SUM(amount_cents), 0) FROM rental_commission_payments
                        WHERE is_test IS FALSE) AS rental_payments_received
            """).fetchone()
        elif tab == "payments":
            rows = conn.execute("""
                SELECT c.id, c.company_name,
                    COALESCE((SELECT SUM(r.commission_cents)
                        FROM rental_referrals r
                        WHERE r.company_id = c.id
                        AND r.status = 'completed'
                        AND upper(r.affiliate_id) NOT LIKE 'WESELL-TEST-%%'), 0) +
                    COALESCE((SELECT SUM(b.commission_cents)
                        FROM rental_reservations b
                        JOIN rental_vehicles v ON v.id=b.vehicle_id
                        WHERE v.company_id=c.id
                        AND b.status IN ('confirmed','completed')
                        AND b.is_test IS FALSE), 0) AS earned,
                    COALESCE((SELECT SUM(p.amount_cents)
                        FROM rental_commission_payments p
                        WHERE p.company_id = c.id
                        AND p.is_test = FALSE), 0) AS paid
                FROM rental_companies c
                ORDER BY c.company_name, c.id
                LIMIT 51 OFFSET ?
            """, ((page-1)*50,)).fetchall()
            # WESELL_PAYMENT_HISTORY_V1
            payment_history = conn.execute("""
                SELECT c.company_name, p.paid_on, p.payment_reference,
                       p.amount_cents, p.is_test
                FROM rental_commission_payments p
                JOIN rental_companies c ON c.id=p.company_id
                ORDER BY p.paid_on DESC, p.company_id DESC, p.payment_reference DESC
                LIMIT 100
            """).fetchall()
        elif tab in sections:
            _, query, columns = sections[tab]
            rows = conn.execute(query + " LIMIT 51 OFFSET ?", ((page-1)*50,)).fetchall()
    # WESELL_ADMIN_COMPLIANCE_V1
    from wesell_compliance import compliance_issues, enforcement_enabled
    enforcement = enforcement_enabled()
    if tab == "rentals":
        with rental_db() as conn:
            for c in companies:
                c["compliance_issues"] = compliance_issues(conn, c["id"])
    more = len(companies if tab == "rentals" else rows) > 50
    def billing_money(cents):
        amount = int(cents)
        dollars, remainder = divmod(abs(amount), 100)
        sign = "-" if amount < 0 else ""
        return f"{sign}${dollars:,}.{remainder:02d}"

    return render_template_string(ADMIN_DASHBOARD,
        billing=billing, billing_money=billing_money,
        dealer_pending=dealer_pending, dealer_query=dealer_query, dealer_history_id=dealer_history_id, dealer_history=dealer_history, dealer_legal_records=dealer_legal_records,
        customer_query=customer_query, customer_status=customer_status, history_id=history_id,
        customer_history=customer_history, customer_rules=('Fraud or impersonation', 'Harassment or threats', 'Spam or misuse', 'Other policy violation'), tab=tab, stats=stats,
        sections=sections, rows=rows[:50], companies=companies[:50],
        columns=columns, page=page, more=more, csrf=csrf(), payment_history=payment_history, enforcement=enforcement)


@owner_portal.post("/customers/<int:customer_id>/access")
@owner_required
def change_customer_access(customer_id):
    verify_csrf()
    action = request.form.get("action", "")
    rule = request.form.get("rule", "").strip()
    reason = request.form.get("reason", "").strip()
    customer_rules = ('Fraud or impersonation', 'Harassment or threats', 'Spam or misuse', 'Other policy violation')
    if action not in ("suspend", "restore") or not 1 <= len(reason) <= 1000:
        abort(400, "Select a valid action and enter a reason of up to 1000 characters.")
    if action == "suspend" and rule not in customer_rules:
        abort(400, "Select the policy violation.")
    suspending = action == "suspend"
    with rental_db() as conn:
        changed = conn.execute("""
            UPDATE users
            SET customer_suspended_at = CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE NULL END,
                customer_session_version = customer_session_version + 1
            WHERE id=? AND role='buyer'
              AND (customer_suspended_at IS NULL) = ?
            RETURNING id
        """, (suspending, customer_id, suspending)).fetchone()
        if not changed:
            abort(409, "The customer is unavailable or their status changed. Reload and try again.")
        conn.execute("""
            INSERT INTO wesell_customer_access_history
                (customer_id, owner_id, action, rule, reason)
            VALUES (?, 1, ?, ?, ?)
        """, (customer_id, action, rule if suspending else None, reason))

    flash("Customer suspended." if suspending else "Customer access restored.")
    return redirect(url_for("owner_portal.dashboard", tab="customers", history=customer_id))


ADMIN_DASHBOARD = """
<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WE-SELL | Admin Control Center</title>
<style>
*{box-sizing:border-box}body{margin:0;font:15px Arial,sans-serif;background:#f2f5fa;color:#102945}a{text-decoration:none;color:inherit}.shell{display:grid;grid-template-columns:245px minmax(0,1fr);min-height:100vh}aside{background:#061d37;color:#dce6f2;padding:28px 16px}.brand{font-size:27px;font-weight:900;color:#ffc400;padding:0 12px}.sub{font-size:11px;letter-spacing:2px;padding:8px 12px 30px}nav a{display:block;padding:13px 12px;border-radius:8px;margin:5px 0}nav a:hover,nav a.active{background:#244360;color:white}nav a.active{border-left:4px solid #ffc400}header{display:flex;align-items:center;justify-content:space-between;gap:12px;background:white;padding:20px 28px;border-bottom:1px solid #e0e7ef}header div{display:flex;align-items:center;gap:15px}main{padding:28px;max-width:1500px;margin:auto}h1{margin:0 0 8px}p{color:#65758a;line-height:1.6}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:16px;margin:24px 0}.metric,.panel{background:white;border:1px solid #e0e7ef;border-radius:12px;padding:20px}.metric b{display:block;font-size:32px;margin:12px 0}.metric span{color:#64748b}.metric:hover{border-color:#b49a45}.panel{margin:20px 0}.table{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap}th,td{text-align:left;padding:14px;border-bottom:1px solid #e6ecf2}th{color:#64748b;font-size:12px;text-transform:uppercase}button,.btn{background:#ffc400;color:#061d37;border:0;border-radius:8px;padding:10px 14px;font-weight:bold;cursor:pointer}.secondary{background:#e9eef5}.danger{background:#ffe4e6;color:#9d2331}.msg{padding:14px;background:#e8f3ff;border-radius:8px;margin:12px 0}.pagination{display:flex;gap:15px;align-items:center;margin-top:20px}.pill{font-weight:bold;color:#8b6200}.ok{color:#187744}small{color:#64748b}@media(max-width:760px){.shell{grid-template-columns:1fr}aside{padding:15px}nav{display:flex;overflow:auto}nav a{white-space:nowrap}.sub{padding-bottom:5px}main{padding:16px}header{padding:15px;flex-wrap:wrap}}

.ws-owner-nav-section{margin-top:14px;padding-top:12px;border-top:1px solid #294661}
.ws-owner-nav-section h2{margin:0 12px 5px;font-size:11px;font-weight:700;letter-spacing:.055em;text-transform:uppercase;color:#a9bfd4}
.ws-owner-nav-section a{margin:2px 0;padding:10px 12px}
@media(max-width:760px){.ws-owner-grouped{gap:12px;align-items:flex-start}.ws-owner-nav-section{flex:none;margin-top:0;padding:6px 0 0;border-top:0}}

.ws-owner-grouped .ws-owner-nav-section{margin-top:8px;padding:0;border:0}
.ws-owner-grouped .ws-workspace-link{display:flex;align-items:center;justify-content:space-between;gap:8px;border:1px solid #607b95;border-radius:9px;padding:11px 10px;font-size:17px;font-weight:800;color:#f5f9ff}
.ws-owner-grouped .ws-workspace-link[data-selected]{background:#244360;border-left:4px solid #ffc400}
.ws-workspace-link span{width:7px;height:7px;border:solid currentColor;border-width:0 2px 2px 0;transform:rotate(-45deg);flex:none}
.ws-workspace-link[data-selected] span{transform:rotate(45deg)}
.ws-owner-grouped .ws-owner-nav-section a:not(.ws-workspace-link){padding-left:20px}
@media(max-width:760px){.ws-owner-grouped .ws-owner-nav-section{margin-top:0}}

.ws-owner-grouped .ws-owner-nav-section{margin-top:10px}
.ws-owner-grouped .ws-workspace-link{justify-content:flex-start;gap:8px;min-height:46px;padding:6px 9px;border-radius:11px;border-color:#415f7d;background:#112b45;font-size:15px;font-weight:700;line-height:1.25;box-shadow:inset 0 1px #ffffff14}
.ws-owner-grouped .ws-workspace-link:hover{background:#193a58;border-color:#7695b3}
.ws-owner-grouped .ws-workspace-link[data-selected]{background:#244663;border:1px solid #6284a3;box-shadow:inset 3px 0 #ffc400}
.ws-workspace-link:focus-visible{outline:2px solid #ffc400;outline-offset:2px}
.ws-workspace-icon{display:grid;place-items:center;flex:none;width:29px;height:29px;border-radius:8px;background:#ffc40019;color:#ffc44c}
.ws-workspace-icon svg{width:19px;height:19px}
.ws-workspace-link>span{margin-left:auto;color:#9acbed}

.customer-access-filter{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:18px}
.customer-access-filter input,.customer-access-filter select,.customer-access-action select,.customer-access-action textarea{padding:8px 10px;border:1px solid #b9c9db;border-radius:7px;font:inherit;background:white;color:inherit}
.customer-access-action{display:grid;justify-items:start;gap:7px;margin:8px 0 12px;white-space:normal}
.customer-access-action textarea{width:min(24em,100%)}
.customer-history-link{display:inline-block;margin-top:6px;text-decoration:underline}
.customer-history-entry{border-top:1px solid #e0e7ef;padding:12px 0;overflow-wrap:anywhere}
.customer-history-entry small{margin-left:8px}
.customer-history-entry p{margin:6px 0 0;white-space:pre-wrap}

.dealer-review-filter{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
.dealer-review-filter a{background:#e9eef5;padding:8px 12px;border-radius:8px;font-weight:bold}
.dealer-review-filter a[aria-current]{background:#102945;color:#fff}
.dealer-review-decision summary{cursor:pointer}
.dealer-review-decision form{display:grid;gap:7px;margin:8px 0;max-width:24rem;white-space:normal}
.dealer-review-decision textarea{width:100%;min-width:9rem;padding:8px;border:1px solid #b9c9db;border-radius:7px;font:inherit}
.dealer-review-buttons{display:flex;flex-wrap:wrap;gap:6px}
.dealer-review-note{display:inline-block;max-width:19rem;white-space:normal;overflow-wrap:anywhere}
.dealer-rejected,.dealer-revoked{color:#9d2331}
.dealer-document-icon{display:inline-flex;align-items:center;justify-content:center;vertical-align:middle;width:36px;height:36px;border-radius:8px;color:#183d62;background:#edf3fa}
.dealer-document-icon:hover{background:#dce9f7;color:#102945}
.dealer-document-icon:focus-visible{outline:2px solid #245b8c;outline-offset:2px}

.dealer-directory-name{display:inline-flex;gap:7px;align-items:center;color:#194e79;text-underline-offset:3px;font-weight:750}
.dealer-directory-name span{font-size:1.2em;line-height:1}
.dealer-directory-name:hover{text-decoration:underline}
.dealer-directory-name:focus-visible{outline:2px solid #245b8c;outline-offset:3px;border-radius:3px}

.owner-dealer-grid{display:grid;grid-template-columns:minmax(270px,.9fr) minmax(330px,1.2fr);gap:20px;align-items:start;max-width:1180px}
.owner-dealer-title{margin:0 0 25px;font-size:35px;letter-spacing:-.045em;line-height:1.12}
.owner-dealer-card{min-width:0;background:#fff;border:1px solid #dce4ee;border-radius:13px;overflow:hidden}
.owner-dealer-tools{padding:19px 18px 0}
.owner-dealer-search{display:flex;align-items:stretch;gap:7px;margin:0}
.owner-dealer-search input{min-width:0;flex:1;padding:10px 12px;border:1px solid #cbd7e4;border-radius:8px;color:#152a40;background:#fff;font:inherit}
.owner-dealer-search input::placeholder{color:#607186}
.owner-dealer-search button{display:grid;place-items:center;padding:0 11px;border:1px solid #cbd7e4;border-radius:8px;background:#f4f8fc;color:#244e7a}
.owner-dealer-grid svg{width:18px;height:18px;flex:none}
.owner-dealer-grid :is(a,button,input):focus-visible{outline:2px solid #2674ad;outline-offset:2px}
.owner-dealer-filters{display:flex;gap:14px;flex-wrap:wrap;margin-top:12px}
.owner-dealer-filters a{margin:0;padding:9px 1px 10px;border:0;border-bottom:2px solid transparent;border-radius:0;color:#526679;background:none;font-size:13px;font-weight:650;white-space:nowrap}
.owner-dealer-filters a:hover,.owner-dealer-filters a[aria-current]{color:#183e63;border-color:#183e63;background:none}
.owner-dealer-results{border-top:1px solid #e3e9f0;min-height:86px;max-height:min(56vh,510px);overflow:auto}
.owner-dealer-row{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:5px 12px;align-items:center;padding:15px 18px;border-bottom:1px solid #e8edf3;color:#152a40}
.owner-dealer-row:last-child{border-bottom:0}
.owner-dealer-row:hover{background:#f7faff}
.owner-dealer-row[aria-current]{background:#edf4fc;box-shadow:inset 3px 0 #244e7a}
.owner-dealer-row:focus-visible{outline-offset:-3px!important}
.owner-dealer-row strong{font-size:14px;overflow-wrap:anywhere}
.owner-dealer-row small{display:block;margin-top:3px;color:#51677d}
.owner-dealer-status{display:inline-block;justify-self:start;padding:4px 9px;border-radius:15px;background:#eaf0f7;color:#244663;font-size:12px;font-weight:750;white-space:nowrap}
.owner-dealer-status.approved{background:#e4f3ea;color:#1c6040}
.owner-dealer-status.pending{background:#fff1d2;color:#764d09}
.owner-dealer-status.rejected,.owner-dealer-status.revoked{background:#f9e9eb;color:#8b2d3a}
.owner-dealer-preview{padding:25px 25px 18px;color:#152a40}
.owner-dealer-preview[hidden]{display:none}
.owner-dealer-profile-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}
.owner-dealer-profile-heading h2{margin:0;font-size:25px;line-height:1.2;letter-spacing:-.032em;overflow-wrap:anywhere}
.owner-dealer-profile-heading p{margin:5px 0 0;color:#52677b}
.owner-dealer-profile{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:21px 0;padding:15px 0;border-block:1px solid #e4ebf3}
.owner-dealer-profile dt{font-size:12px;font-weight:650;color:#53697e}
.owner-dealer-profile dd{margin:3px 0 0;overflow-wrap:anywhere}
.owner-dealer-open{display:inline-block;padding:10px 15px;border:1px solid #1b446c;border-radius:8px;background:#1b446c;color:#fff;font-size:14px;font-weight:700}
.owner-dealer-open:hover{background:#163754}
.owner-dealer-shortcuts{margin:21px -25px -18px;border-top:1px solid #e4ebf3;padding:5px 25px 8px}
.owner-dealer-shortcuts a{display:flex;align-items:center;gap:11px;padding:11px 0;color:#19466b;font-weight:650}
.owner-dealer-shortcuts a:hover{text-decoration:underline}
.owner-dealer-shortcuts a+a{border-top:1px solid #edf0f4}
.owner-dealer-shortcuts span{margin-left:auto;color:#56718c}
.owner-dealer-empty{margin:0;padding:18px;color:#526679}
.owner-dealer-pages{display:flex;flex-wrap:wrap;align-items:center;gap:12px;padding:12px 18px;border-top:1px solid #e3e9f0;color:#526679;font-size:13px}
.owner-dealer-pages a{color:#19466b;text-decoration:underline}
@media(max-width:1050px){.owner-dealer-grid{grid-template-columns:1fr}}
@media(max-width:760px){.shell:has(.owner-dealer-grid){grid-template-columns:minmax(0,1fr)}}
@media(max-width:550px){.owner-dealer-title{font-size:29px}.owner-dealer-grid{gap:14px}.owner-dealer-preview{padding-inline:18px}.owner-dealer-shortcuts{margin-inline:-18px;padding-inline:18px}}

.owner-billing-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin-top:24px}
.owner-billing-grid .owner-billing-card{margin:0;padding:22px;min-width:0}
.owner-billing-card h2{margin:0;font-size:20px}
.owner-billing-card dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:20px 0}
.owner-billing-card dl div{background:#f2f5fa;border-radius:9px;padding:14px;min-width:0}
.owner-billing-card dt{color:#52657a;font-size:13px}
.owner-billing-card dd{font-size:22px;font-weight:750;margin:7px 0 0;overflow-wrap:anywhere}
@media(max-width:930px){.owner-billing-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:390px){.owner-billing-card dl{grid-template-columns:minmax(0,1fr)}}

.owner-invoices{margin-top:24px;max-width:980px}
.owner-invoices h2{margin:24px 0 12px}
.owner-invoices form.invoice-picker,.owner-invoices form.invoice-create,.owner-invoices article{
  margin:0 0 12px;background:#fff;border:1px solid #dce4ed;border-radius:12px;padding:18px
}
.owner-invoices .invoice-picker{display:flex;align-items:end;flex-wrap:wrap;gap:12px}
.owner-invoices .invoice-picker label{flex:1 1 220px}
.owner-invoices .invoice-create{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.owner-invoices label{display:grid;gap:5px;font-size:14px;font-weight:650;min-width:0}
.owner-invoices input:not([type="hidden"]),.owner-invoices select{
  border:1px solid #adbdce;border-radius:7px;background:#fff;color:#102945;
  min-height:40px;width:100%;padding:8px 10px;font:inherit
}
.owner-invoices button{min-height:40px;justify-self:start}
.owner-invoices article p{margin:5px 0 14px}
.owner-invoices article form,.owner-invoices .billing-pages{display:flex;flex-wrap:wrap;gap:10px}
.owner-invoices .billing-pages a{color:#184e79;text-decoration:underline}
@media(max-width:560px){.owner-invoices .invoice-create{grid-template-columns:minmax(0,1fr)}}
</style></head><body><div class="shell"><aside><div class="brand"><img src="{{ url_for('static', filename='wesell-brand-orange.png') }}" alt="WE-SELL" width="110" height="76" style="display:block;object-fit:contain;background:#fff;border-radius:8px;padding:6px;margin:0 0 8px"></div><div class="sub">ADMIN CONTROL CENTER</div><nav class="ws-owner-grouped" aria-label="Owner Portal">
{% set workspace_names = {'dealerships':'Dealerships', 'rentals':'Rental Companies', 'customers':'Customer Section'} %}
{% set requested = request.args.get('section', '') %}
{% set workspace = requested if tab == 'overview' and requested in workspace_names else '' %}
{% set active_workspace = workspace or {'dealers':'dealerships','sales':'dealerships','leads':'dealerships','dealership_billing':'dealerships','rentals':'rentals','fleet':'rentals','payments':'rentals','customers':'customers'}.get(tab, '') %}


<section class="ws-owner-nav-section" aria-label="Overview">
  <a class="ws-workspace-link" href="{{ url_for('owner_portal.dashboard', tab='overview') }}"
     {% if tab == 'overview' and not workspace %}data-selected="true" aria-current="page"{% endif %}>
    <i class="ws-workspace-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"
      stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"
      focusable="false"><rect x="3.5" y="3.5" width="7" height="7" rx="1"/><rect x="13.5" y="3.5" width="7" height="7" rx="1"/><rect x="3.5" y="13.5" width="7" height="7" rx="1"/><rect x="13.5" y="13.5" width="7" height="7" rx="1"/></svg></i>
    Overview<span aria-hidden="true"></span>
  </a>
</section>

<section class="ws-owner-nav-section" aria-labelledby="ws-owner-nav-1"><a id="ws-owner-nav-1" class="ws-workspace-link" href="{{ url_for('owner_portal.dashboard', tab='overview', section='dealerships') }}" {% if active_workspace == "dealerships" %}data-selected="true"{% endif %}><i class="ws-workspace-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="m5 10 2-5h10l2 5M5 10h14a2 2 0 0 1 2 2v5H3v-5a2 2 0 0 1 2-2Zm1 4h2m8 0h2M5 17v2m14-2v2"/></svg></i>Dealerships<span aria-hidden="true"></span></a>{% if active_workspace == "dealerships" %}{% for key,label in [('dealers', 'Dealerships'), ('sales', 'Sales inventory'), ('leads', 'Inquiries & appointments')] %}
<a class="{{ 'active' if tab==key else '' }}" href="{{ url_for('owner_portal.dashboard',tab=key) }}">{{ label }}</a>
{% if key == 'dealers' %}{% if active_workspace|default('') == 'dealerships' or tab in ('dealers', 'sales', 'leads') or (tab == 'overview' and request.args.get('section') == 'dealerships') %}<a href="{{ url_for('owner_portal.wesell_agreements_index') }}">Dealership Agreements</a>{% endif %}{% endif %}
{% endfor %}

      

      {% endif %}

{% if active_workspace == 'dealerships' %}
<a class="{{ 'active' if tab == 'dealership_billing' else '' }}"
   href="{{ url_for('owner_portal.wesell_owner_dealer_billing') }}"
   {% if tab == 'dealership_billing' %}aria-current="page"{% endif %}>Dealership Billing</a>
{% endif %}

{% if active_workspace == 'dealerships' %}
<a href="{{ url_for('owner_portal.dealership_inventory_sync') }}">Dealership Sync</a>
{% endif %}

{% if active_workspace == 'dealerships' %}
<a href="{{ url_for('owner_portal.dealership_policy_acceptance') }}">Policy Acceptance</a>
{% endif %}
</section>
<section class="ws-owner-nav-section" aria-labelledby="ws-owner-nav-2"><a id="ws-owner-nav-2" class="ws-workspace-link" href="{{ url_for('owner_portal.dashboard', tab='overview', section='rentals') }}" {% if active_workspace == "rentals" %}data-selected="true"{% endif %}><i class="ws-workspace-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="M14 4a5 5 0 0 0-4.6 7L3 17.4V21h3.6l1.5-1.5v-2h2v-2l2.9-2.9A5 5 0 1 0 14 4Z"/><circle cx="16" cy="8" r="1"/></svg></i>Rental Companies<span aria-hidden="true"></span></a>{% if active_workspace == "rentals" %}<a class="ws-workspace-link" href="{{ url_for('owner_portal.rental_agreements') }}">Rental Agreements</a>{% for key,label in [('rentals', 'Rental companies'), ('fleet', 'Rental inventory'), ('payments', 'Commission Payments')] %}
<a class="{{ 'active' if tab==key else '' }}" href="{{ url_for('owner_portal.dashboard',tab=key) }}">{{ label }}</a>{% endfor %}
<a href="{{ url_for('owner_portal.compliance_documents') }}">Company Verification</a>{% endif %}
{% if active_workspace == 'rentals' %}
<a href="{{ url_for('owner_portal.rental_inventory_sync') }}">Rental Sync</a>
{% endif %}
</section>
<section class="ws-owner-nav-section" aria-labelledby="ws-owner-nav-3"><a id="ws-owner-nav-3" class="ws-workspace-link" href="{{ url_for('owner_portal.dashboard', tab='overview', section='customers') }}" {% if active_workspace == "customers" %}data-selected="true"{% endif %}><i class="ws-workspace-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" focusable="false"><circle cx="9" cy="8" r="3"/><path d="M2.5 20v-1a5 5 0 0 1 5-5h3a5 5 0 0 1 5 5v1M16 5a3 3 0 0 1 0 6m1 3a5 5 0 0 1 4.5 5v1"/></svg></i>Customer Section<span aria-hidden="true"></span></a>{% if active_workspace == "customers" %}{% for key,label in [('customers', 'Customers')] %}
<a class="{{ 'active' if tab==key else '' }}" href="{{ url_for('owner_portal.dashboard',tab=key) }}">{{ label }}</a>{% endfor %}{% endif %}</section>



<section class="ws-owner-nav-section" aria-label="Reports">
  <a class="ws-workspace-link" href="{{ url_for('owner_portal.reports') }}">
    <i class="ws-workspace-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none"
      stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"
      focusable="false"><path d="M7 3.5h7l4 4V20.5H7a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2Z"/><path d="M14 3.5v4h4M9 16v-2m3 2v-5m3 5v-3"/></svg></i>
    Reports<span aria-hidden="true"></span>
  </a>
</section>



<a href="{{ url_for('owner_portal.website_messages') }}">Website Messages</a>
</nav></aside><div><header><strong>Private administrator portal</strong><div><form method="post" action="{{ url_for('owner_portal.logout') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button class="secondary">Sign out</button></form></div></header><main>
{% for message in get_flashed_messages() %}<div class="msg"{% if message == 'Duplicate payment reference.' %} style="background:#fee2e2;color:#b91c1c;border:1px solid #fecaca;font-weight:600;"{% endif %}>{{ message }}</div>{% endfor %}

{% set report_key = {'dealers':'dealerships', 'sales':'sales', 'leads':'inquiries',
                     'dealership_billing':'invoices', 'rentals':'rentals', 'fleet':'fleet',
                     'payments':'commissions', 'billing':'payments', 'customers':'customers'}.get(tab) %}
{% if report_key %}
<div style="display:flex;justify-content:flex-end;gap:8px;flex-wrap:wrap;margin-bottom:12px">
<a class="btn secondary" href="{{ url_for('owner_portal.reports', key=report_key) }}">{{ 'Invoice report' if report_key == 'invoices' else 'View report' }}</a>
{% if tab == 'payments' %}<a class="btn secondary" href="{{ url_for('owner_portal.reports', key='payments') }}">Payment history report</a>{% endif %}
</div>
{% endif %}
{% if tab=='overview' %}<h1 id="ws-workspace-title">{{ workspace_names[workspace] if workspace else "Platform overview" }}</h1>{% if not workspace %}<p>Monitor your marketplace using current database records.</p>{% endif %}{% if not workspace or workspace == "dealerships" %}<section aria-labelledby="{{ "ws-workspace-title" if workspace else "overview-dealerships" }}" style="margin-top:22px">{% if not workspace %}<h2 id="overview-dealerships" style="margin:0 0 12px">Dealerships</h2>{% endif %}<div class="cards">{% for key,label,target in [('dealers', 'Dealerships', 'dealers'), ('pending_dealers', 'Pending dealership approvals', 'dealers'), ('sales', 'Sales vehicles', 'sales'), ('leads', 'Total inquiries', 'leads'), ('appointments', 'Confirmed appointments', 'leads')] %}<a class="metric" href="{{ url_for('owner_portal.dashboard', tab=target, status='pending') if key=='pending_dealers' else url_for('owner_portal.dashboard', tab=target) }}"><span>{{ label }}</span><b>{{ stats[key] }}</b><small>{{ 'Review applications' if key=='pending_dealers' else 'View records' }}</small></a>{% endfor %}</div></section>{% endif %}
{% if not workspace or workspace == "rentals" %}<section aria-labelledby="{{ "ws-workspace-title" if workspace else "overview-rentals" }}" style="margin-top:22px">{% if not workspace %}<h2 id="overview-rentals" style="margin:0 0 12px">Rental Companies</h2>{% endif %}<div class="cards">{% for key,label,target in [('rentals', 'Rental companies', 'rentals'), ('pending', 'Pending rental approvals', 'rentals'), ('fleet', 'Rental vehicles', 'fleet')] %}<a class="metric" href="{{ url_for('owner_portal.dashboard',tab=target) }}"><span>{{ label }}</span><b>{{ stats[key] }}</b><small>View records</small></a>{% endfor %}</div></section>{% endif %}
{% if not workspace or workspace == "customers" %}<section aria-labelledby="{{ "ws-workspace-title" if workspace else "overview-customers" }}" style="margin-top:22px">{% if not workspace %}<h2 id="overview-customers" style="margin:0 0 12px">Customers</h2>{% endif %}<div class="cards">{% for key,label,target in [('customers', 'Registered buyers', 'customers')] %}<a class="metric" href="{{ url_for('owner_portal.dashboard',tab=target) }}"><span>{{ label }}</span><b>{{ stats[key] }}</b><small>View records</small></a>{% endfor %}</div></section>{% endif %}
{% elif tab=='payments' %}
<style>
.pay-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}.pay-head p{margin:6px 0}.pay-tag{background:#e9eef5;color:#40566e;padding:8px 12px;border-radius:20px;font-size:12px;font-weight:bold}.pay-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin:24px 0}.pay-card{background:white;border:1px solid #e0e7ef;border-radius:12px;padding:22px;border-top:4px solid #244360}.pay-card.received{border-top-color:#187744}.pay-card.balance{border-top-color:#e7aa00}.pay-card span{color:#64748b;font-weight:bold;font-size:13px}.pay-card b{display:block;font-size:30px;margin:12px 0 4px;overflow-wrap:anywhere}.pay-card.received b{color:#187744}.pay-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;align-items:end}.pay-field{display:flex;flex-direction:column;gap:8px;min-width:0}.pay-field label{font-size:13px;font-weight:bold}.pay-field input,.pay-field select{width:100%;min-width:0;height:44px;border:1px solid #cbd6e4;border-radius:8px;padding:10px 12px;background:white;color:#102945;font:inherit}.pay-field input:focus,.pay-field select:focus{outline:2px solid #244360;outline-offset:2px}.pay-form button{height:44px;width:100%;font-size:14px}.pay-note{background:#f2f5fa;border-radius:8px;padding:12px 15px;margin:18px 0 0;font-size:13px}.pay-table th{background:#f2f5fa}.pay-table td:not(:first-child),.pay-table th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}.pay-table td:last-child{font-weight:bold}.pay-panel h2{margin:0 0 6px;font-size:19px}.pay-panel>p{margin:0 0 20px}@media(max-width:1050px){.pay-form{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.pay-form,.pay-cards{grid-template-columns:1fr}}
</style>
<div class="pay-head"><div><h1>Commission Payments</h1><p>Manage rental company commissions and received payments.</p></div><div style="display:flex;gap:8px;flex-wrap:wrap"><span class="pay-tag">Live balances only</span><a class="btn" href="{{ url_for('owner_portal.commission_report') }}">General Report / PDF</a></div></div>
{% set earned_total = rows|sum(attribute='earned') %}{% set paid_total = rows|sum(attribute='paid') %}
<div class="pay-cards">
<div class="pay-card"><span>Commission earned</span><b>${{ '{:,.2f}'.format(earned_total / 100) }}</b><small>Companies on this page</small></div>
<div class="pay-card received"><span>Payments received</span><b>${{ '{:,.2f}'.format(paid_total / 100) }}</b><small>Companies on this page</small></div>
<div class="pay-card balance"><span>Outstanding balance</span><b>${{ '{:,.2f}'.format((earned_total-paid_total) / 100) }}</b><small>Companies on this page</small></div>
</div>
<section class="panel pay-panel"><h2>Record Commission Payment</h2><p>Enter the details of a payment already received.</p>
<form method="post" id="commission-payment-form" class="pay-form">
<input type="hidden" name="csrf" value="{{ csrf }}">
<div class="pay-field"><label for="payment-company">Rental company</label><select id="payment-company" required><option value="">Select company</option>{% for c in rows %}<option value="{{ url_for('owner_portal.record_commission_payment', company_id=c.id) }}">{{ c.company_name }}</option>{% endfor %}</select></div>
<div class="pay-field"><label for="payment-mode">Payment mode</label><select id="payment-mode" name="mode" required><option value="">Select mode</option><option value="test">Test payment</option><option value="live">Real payment received</option></select></div>
<div class="pay-field"><label for="payment-amount">Amount ($)</label><input id="payment-amount" type="number" name="amount" min="0.01" step="0.01" placeholder="0.00" required></div>
<div class="pay-field"><label for="payment-reference">Payment reference</label><input id="payment-reference" type="text" name="payment_reference" maxlength="200" placeholder="Transaction or receipt ID" required></div>
<div class="pay-field"><label for="payment-date">Payment date</label><input id="payment-date" type="date" name="paid_on" required></div>
<button type="submit">Record Payment</button></form>
<div class="pay-note">This records payments only. No money is transferred. Test payments are excluded from live balances.</div></section>
<script>
document.getElementById('commission-payment-form').addEventListener('submit', function(e) {
    const target = document.getElementById('payment-company').value;
    if (!target || !confirm('Record this commission payment?')) {
        e.preventDefault();
        return;
    }
    this.action = target;
});
</script>
<section class="panel pay-panel"><h2>Rental Company Balances</h2><p>Live commissions and payments by company.</p><div class="table pay-table"><table><thead><tr><th>Rental company</th><th>Commission earned</th><th>Payments received</th><th>Outstanding balance</th><th>Report</th></tr></thead><tbody>
{% for r in rows %}<tr><td><b>{{ r.company_name }}</b></td><td>${{ '{:,.2f}'.format(r.earned / 100) }}</td><td>${{ '{:,.2f}'.format(r.paid / 100) }}</td><td>${{ '{:,.2f}'.format((r.earned-r.paid) / 100) }}</td><td><a class="btn secondary" href="{{ url_for('owner_portal.commission_report',company_id=r.id) }}">PDF / Print</a></td></tr>{% else %}<tr><td colspan="5">No rental companies found.</td></tr>{% endfor %}
</tbody></table></div></section>
<section class="panel pay-panel"><h2>Commission Payment History</h2><p>Latest 100 recorded payments, including clearly labeled test payments.</p><div class="table"><table><thead><tr><th>Rental company</th><th>Payment date</th><th>Payment reference</th><th>Amount</th><th>Mode</th></tr></thead><tbody>
{% for p in payment_history %}<tr><td><b>{{ p.company_name }}</b></td><td>{{ p.paid_on }}</td><td>{{ p.payment_reference }}</td><td>${{ '{:,.2f}'.format(p.amount_cents / 100) }}</td><td><span style="display:inline-block;padding:6px 10px;border-radius:20px;font-weight:700;{% if p.is_test %}background:#fef3c7;color:#92400e{% else %}background:#dcfce7;color:#166534{% endif %}">{{ 'Test' if p.is_test else 'Live' }}</span></td></tr>{% else %}<tr><td colspan="5">No payments recorded yet.</td></tr>{% endfor %}
</tbody></table></div></section>


{% elif tab == 'customers' %}
<h1>Customers</h1>
<form class="customer-access-filter" method="get" action="{{ url_for('owner_portal.dashboard') }}" role="search">
  <input type="hidden" name="tab" value="customers">
  <label for="customer-query">Name or email</label>
  <input id="customer-query" name="q" value="{{ customer_query }}" maxlength="120">
  <label for="customer-status">Status</label>
  <select id="customer-status" name="status">
    <option value="">All statuses</option>
    <option value="active" {% if customer_status=='active' %}selected{% endif %}>Active</option>
    <option value="suspended" {% if customer_status=='suspended' %}selected{% endif %}>Suspended</option>
  </select>
  <button>Search</button>
</form>
<div class="panel table">
<table>
<thead><tr><th>Customer</th><th>Registered</th><th>Status</th><th>Access</th></tr></thead>
<tbody>
{% for customer in rows %}
<tr>
  <td><strong>{{ customer.name }}</strong><br><small>{{ customer.email }}</small></td>
  <td>{{ customer.created_at or '' }}</td>
  <td><strong class="pill {{ 'ok' if not customer.customer_suspended_at else '' }}">{{ 'Suspended' if customer.customer_suspended_at else 'Active' }}</strong></td>
  <td>
    <details>
      <summary>{{ 'Restore access' if customer.customer_suspended_at else 'Suspend customer' }}</summary>
      <form class="customer-access-action" method="post" action="{{ url_for('owner_portal.change_customer_access', customer_id=customer.id) }}">
        <input type="hidden" name="csrf" value="{{ csrf }}">
        <input type="hidden" name="action" value="{{ 'restore' if customer.customer_suspended_at else 'suspend' }}">
        {% if not customer.customer_suspended_at %}
        <label for="customer-rule-{{ customer.id }}">Policy violation</label>
        <select id="customer-rule-{{ customer.id }}" name="rule" required>
          <option value="">Choose a violation</option>
          {% for rule in customer_rules %}<option>{{ rule }}</option>{% endfor %}
        </select>
        {% endif %}
        <label for="customer-reason-{{ customer.id }}">Reason (owner only)</label>
        <textarea id="customer-reason-{{ customer.id }}" name="reason" required maxlength="1000" rows="2"></textarea>
        <button class="{{ 'danger' if not customer.customer_suspended_at else '' }}">
          {{ 'Restore access' if customer.customer_suspended_at else 'Suspend customer' }}
        </button>
      </form>
    </details>
    <a class="customer-history-link" href="{{ url_for('owner_portal.dashboard', tab='customers', q=customer_query, status=customer_status, page=page, history=customer.id) }}#customer-access-history">Action history</a>
  </td>
</tr>
{% else %}
<tr><td colspan="4">No matching customers.</td></tr>
{% endfor %}
</tbody></table>
</div>
{% if history_id %}
<section class="panel" id="customer-access-history">
  <h2>Access history for customer #{{ history_id }}</h2>
  {% for entry in customer_history %}
  <div class="customer-history-entry">
    <strong>{{ 'Suspended' if entry.action=='suspend' else 'Restored' }}</strong>
    <small>{{ entry.created_at.strftime('%Y-%m-%d %H:%M %Z') }} · Owner #{{ entry.owner_id }}</small>
    {% if entry.rule %}<p>{{ entry.rule }}</p>{% endif %}
    <p>{{ entry.reason }}</p>
  </div>
  {% else %}<p>No access actions recorded.</p>
  {% endfor %}
</section>
{% endif %}


{% elif tab == 'dealers' %}
<!-- WESELL_DEALER_DIRECTORY_V2 -->

<h1 class="owner-dealer-title">Dealerships</h1>
{% set directory_status = 'pending' if dealer_pending else none %}
{% set selected_dealer = (rows|selectattr('id', 'equalto', request.args.get('dealer')|int)|first) if rows else none %}
{% if rows and not selected_dealer %}{% set selected_dealer = rows[0] %}{% endif %}
<div class="owner-dealer-grid">
  <section class="owner-dealer-card" aria-label="Dealership directory">
    <div class="owner-dealer-tools">
      <form class="owner-dealer-search" role="search" action="{{ url_for('owner_portal.dashboard') }}" method="get">
        <input type="hidden" name="tab" value="dealers">
        {% if dealer_pending %}<input type="hidden" name="status" value="pending">{% endif %}
        <input type="search" name="q" value="{{ dealer_query }}" maxlength="120" placeholder="Search dealerships" aria-label="Search dealerships by name or city">
        <button type="submit" aria-label="Search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 4.5 4.5"/></svg>
        </button>
      </form>
      <nav class="owner-dealer-filters" aria-label="Filter dealerships">
        <a href="{{ url_for('owner_portal.dashboard', tab='dealers', q=dealer_query or none) }}"{% if not dealer_pending %} aria-current="page"{% endif %}>All dealerships</a>
        <a href="{{ url_for('owner_portal.dashboard', tab='dealers', status='pending', q=dealer_query or none) }}"{% if dealer_pending %} aria-current="page"{% endif %}>Pending review ({{ stats.pending_dealers }})</a>
      </nav>
    </div>
    <div class="owner-dealer-results">
      {% for dealer in rows %}
      <a class="owner-dealer-row" data-dealer="{{ dealer.id }}" href="{{ url_for('owner_portal.dashboard', tab='dealers', page=page if page>1 else none, q=dealer_query or none, status=directory_status, dealer=dealer.id) }}"{% if dealer.id == selected_dealer.id %} aria-current="true"{% endif %}>
        <span><strong>{{ dealer.name }}</strong>{% if dealer.city %}<small>{{ dealer.city }}</small>{% endif %}</span>
        <span class="owner-dealer-status {{ dealer.status|lower }}">{{ dealer.status }}</span>
      </a>
      {% else %}
      <p class="owner-dealer-empty">{% if dealer_query %}No dealerships match your search.{% elif dealer_pending %}No dealerships are awaiting review on this page.{% else %}No dealerships on this page.{% endif %}</p>
      {% endfor %}
    </div>
    {% if page>1 or more %}
    <div class="owner-dealer-pages" aria-label="Dealership pages">
      {% if page>1 %}<a href="{{ url_for('owner_portal.dashboard', tab='dealers', q=dealer_query or none, status=directory_status, page=page-1) }}">Previous</a>{% endif %}
      <span>Page {{ page }}</span>
      {% if more %}<a href="{{ url_for('owner_portal.dashboard', tab='dealers', q=dealer_query or none, status=directory_status, page=page+1) }}">Next</a>{% endif %}
    </div>
    {% endif %}
  </section>
  {% if rows %}
  <div class="owner-dealer-previews">
    {% for dealer in rows %}
    <section class="owner-dealer-card owner-dealer-preview" id="dealer-preview-{{ dealer.id }}" aria-labelledby="dealer-preview-title-{{ dealer.id }}"{% if dealer.id != selected_dealer.id %} hidden{% endif %}>
      <div class="owner-dealer-profile-heading">
        <div><h2 id="dealer-preview-title-{{ dealer.id }}">{{ dealer.name }}</h2>{% if dealer.city %}<p>{{ dealer.city }}</p>{% endif %}</div>
        <span class="owner-dealer-status {{ dealer.status|lower }}">{{ dealer.status }}</span>
      </div>
      <dl class="owner-dealer-profile">
        <div><dt>Contact</dt><dd>{{ dealer.contact_name or '—' }}</dd></div>
        <div><dt>Registered</dt><dd>{{ (dealer.created_at|string)[:10] if dealer.created_at else '—' }}</dd></div>
      </dl>
      <a class="owner-dealer-open" href="{{ url_for('owner_portal.wesell_dealer_file', dealer_id=dealer.id) }}">Open dealership file <span aria-hidden="true">›</span></a>
      <div class="owner-dealer-shortcuts">
        <a href="{{ url_for('owner_portal.wesell_dealer_file', dealer_id=dealer.id, _anchor='documents') }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6"/></svg>
          Documents <span aria-hidden="true">›</span>
        </a>
        <a href="{{ url_for('owner_portal.wesell_dealer_file', dealer_id=dealer.id, _anchor='approval') }}">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg>
          {{ 'Review application' if dealer.status == 'Pending' else 'Review approval' }} <span aria-hidden="true">›</span>
        </a>
      </div>
    </section>
    {% endfor %}
  </div>
  {% endif %}
</div>
{% if rows %}
<script>
(() => {
  const list = document.querySelector('.owner-dealer-results');
  const links = [...list.querySelectorAll('[data-dealer]')];

  function showDealer(link) {
    for (const row of links) {
      const active = row === link;
      if (active) row.setAttribute('aria-current', 'true');
      else row.removeAttribute('aria-current');
      document.getElementById('dealer-preview-' + row.dataset.dealer).hidden = !active;
    }
  }

  list.addEventListener('click', event => {
    const link = event.target.closest('[data-dealer]');
    if (!link || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    if (link.href !== location.href) history.pushState(null, '', link.href);
    showDealer(link);
    if (matchMedia('(max-width: 1050px)').matches) {
      document.getElementById('dealer-preview-' + link.dataset.dealer).scrollIntoView({block: 'nearest'});
    }
  });

  window.addEventListener('popstate', () => {
    const dealer = new URLSearchParams(location.search).get('dealer');
    showDealer(links.find(link => link.dataset.dealer === dealer) || links[0]);
  });
})();
</script>
{% endif %}


{% elif tab == 'dealership_billing' %}
<h1>Dealership Billing</h1>
<div class="owner-billing-grid">
  <section class="panel owner-billing-card" aria-labelledby="owner-billing-dealers">
    <h2 id="owner-billing-dealers">Dealership invoices</h2>
    <dl>
      <div><dt>Open invoices</dt><dd>{{ '{:,}'.format(billing.open_invoices) }}</dd></div>
      <div><dt>Outstanding balance</dt><dd>{{ billing_money(billing.invoice_balance) }}</dd></div>
    </dl>
  </section>
</div>
{{ invoice_content }}
{% elif tab == 'billing' %}
<h1>Billing</h1>
<p>Review rental commission payments.</p>
<div class="owner-billing-grid">
  <section class="panel owner-billing-card" aria-labelledby="owner-billing-rentals">
    <h2 id="owner-billing-rentals">Rental commissions</h2>
    <dl>
      <div><dt>Payments recorded</dt><dd>{{ '{:,}'.format(billing.rental_payment_count) }}</dd></div>
      <div><dt>Payments received</dt><dd>{{ billing_money(billing.rental_payments_received) }}</dd></div>
    </dl>
    <a class="btn" href="{{ url_for('owner_portal.dashboard', tab='payments') }}">View commission payments</a>
  </section>
</div>
{% elif tab=='rentals' %}<h1>Rental Company Approval & Compliance</h1>
        <p><b>Automatic enforcement:</b>
        {{ 'Enabled' if enforcement else 'Disabled - Preview mode' }}</p><p>{{ stats.pending }} companies awaiting approval.</p><div class="panel table"><table><thead><tr><th>Company</th><th>Contact</th><th>City</th><th>Status</th><th>Compliance</th><th>Commission rate</th><th>Action</th></tr></thead><tbody>{% for c in companies %}<tr><td><b>{{ c.company_name }}</b><br><small>{{ c.email }}</small></td><td>{{ c.contact_name }}<br><small>{{ c.phone or '' }}</small></td><td>{{ c.city }}</td><td class="pill {{ 'ok' if c.approved else '' }}">{% if c.approved %}Approved{% elif c.rejected_at %}<span style="color:#b91c1c">Rejected</span><br><small>{{ c.rejection_reason or '' }}</small>{% else %}Not approved{% endif %}</td><td>
        {% if c.compliance_issues %}
        <b style="color:#b91c1c">Review required</b>
        {% for issue in c.compliance_issues %}
        <div style="color:#b91c1c;font-size:12px;white-space:normal">{{ issue }}</div>
        {% endfor %}
        {% else %}
        <b style="color:#15803d">Compliance checks passed</b>
        {% endif %}
        </td><td><form method="post" action="{{ url_for('owner_portal.change_commission',company_id=c.id) }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input aria-label="Commission percentage for {{ c.company_name }}" type="number" name="rate" min="0" max="100" step="0.01" placeholder="Not configured" value="{{ '%.2f'|format(c.commission_bps / 100) if c.commission_bps is not none else '' }}" style="width:110px"> % <button>Save</button></form><small>Blank disables the rate; 0% is a valid agreement.</small></td><td><form method="post" action="{{ url_for('owner_portal.change_status',company_id=c.id) }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="action" value="{{ 'revoke' if c.approved else 'approve' }}"><button class="{{ 'danger' if c.approved else '' }}" onclick="return confirm('Change company approval status?')">{{ 'Revoke' if c.approved else 'Approve' }}</button></form>
    {% if not c.approved and not c.rejected_at %}
    <form method="post" style="margin-top:6px"
          action="{{ url_for('owner_portal.change_status',company_id=c.id) }}"
          onsubmit="var reason=prompt('Enter rejection reason:'); if(!reason || !reason.trim()) return false; this.elements.reason.value=reason.trim(); return confirm('Reject this rental company?');">
        <input type="hidden" name="csrf" value="{{ csrf }}">
        <input type="hidden" name="action" value="reject">
        <input type="hidden" name="reason">
        <button class="danger">Reject</button>
    </form>
    {% endif %}
    </td></tr>{% else %}<tr><td colspan="7">No records on this page.</td></tr>{% endfor %}</tbody></table></div>
{% else %}<h1>{{ sections[tab][0] }}</h1><p>Read-only directory of marketplace records.</p><div class="panel table"><table><thead><tr>{% for col in columns %}<th>{{ col }}</th>{% endfor %}{% if tab=='fleet' %}<th>History</th>{% endif %}</tr></thead><tbody>{% for record in rows %}<tr>{% for value in record.values() %}<td>{% if tab=='fleet' and loop.index0==6 %}{% set status_style = {'available': ('Available','#dcfce7','#166534'), 'active': ('Available','#dcfce7','#166534'), 'reserved': ('Reserved','#fef3c7','#92400e'), 'rented': ('Rented','#dbeafe','#1e40af'), 'maintenance': ('Under Maintenance','#fee2e2','#991b1b'), 'unavailable': ('Unavailable','#e2e8f0','#475569'), 'archived': ('Archived','#f3e8ff','#6b21a8')}.get(value, (value|replace('_',' ')|title,'#e2e8f0','#475569')) %}<span style="display:inline-block;white-space:nowrap;border-radius:20px;padding:6px 10px;font-size:12px;font-weight:700;background:{{ status_style[1] }};color:{{ status_style[2] }}">&#9679; {{ status_style[0] }}</span>{% else %}{{ value if value is not none else '' }}{% endif %}</td>{% endfor %}{% if tab=='fleet' %}<td><a class="btn secondary" href="{{ url_for('owner_portal.vehicle_rental_history',vehicle_id=record.id) }}">View History</a><br><a style="display:inline-block;margin-top:8px;color:#145d9e;font-weight:700" href="{{ url_for('owner_portal.rental_status_history',vehicle_id=record.id) }}">Status History</a></td>{% endif %}</tr>{% else %}<tr><td colspan="{{ columns|length + (1 if tab=='fleet' else 0) }}">No records on this page.</td></tr>{% endfor %}</tbody></table></div>{% endif %}
{% if tab not in ('overview', 'dealers', 'billing', 'dealership_billing') %}<div class="pagination">{% if page>1 %}<a class="btn secondary" href="{{ url_for('owner_portal.dashboard',tab=tab,page=page-1,**({'q':customer_query,'status':customer_status} if tab=='customers' else ({'status':'pending'} if tab=='dealers' and dealer_pending else {}))) }}">Previous</a>{% endif %}Page {{ page }}{% if more %}<a class="btn secondary" href="{{ url_for('owner_portal.dashboard',tab=tab,page=page+1,**({'q':customer_query,'status':customer_status} if tab=='customers' else ({'status':'pending'} if tab=='dealers' and dealer_pending else {}))) }}">Next</a>{% endif %}</div>{% endif %}
</main></div></div></body></html>
"""


# ============================================
# APPROVE OR REVOKE RENTAL COMPANY
# ============================================

@owner_portal.post(
    "/rental-companies/<int:company_id>/status"
)
@owner_required
def change_status(company_id):

    verify_csrf()

    action = request.form.get("action")

    if action not in ("approve", "revoke", "reject"):
        abort(400, "Invalid approval action.")

    reason = request.form.get("reason", "").strip()

    if action == "reject" and (not reason or len(reason) > 1000):
        abort(400, "A reason of up to 1000 characters is required.")

    with rental_db() as conn:
        if action == "reject":
            result = conn.execute(
                """
                UPDATE rental_companies
                SET approved = 0,
                    rejected_at = CURRENT_TIMESTAMP,
                    rejection_reason = ?
                WHERE id = ? AND closed_at IS NULL
                  AND approved = 0 AND rejected_at IS NULL
                """,
                (reason, company_id)
            )
        elif action == "approve":
            result = conn.execute(
                """
                UPDATE rental_companies
                SET approved = 1,
                    rejected_at = NULL,
                    rejection_reason = NULL
                WHERE id = ? AND closed_at IS NULL
                  AND approved = 0
                """,
                (company_id,)
            )
        else:
            result = conn.execute(
                """
                UPDATE rental_companies
                SET approved = 0
                WHERE id = ? AND closed_at IS NULL
                  AND approved = 1
                """,
                (company_id,)
            )

        if result.rowcount != 1:
            abort(409, "Company unavailable or invalid status transition.")

    if action == "approve":
        flash("Rental company approved.")
    elif action == "reject":
        flash("Rental company rejected.")
    else:
        flash("Rental company approval revoked.")

    return redirect(
        url_for("owner_portal.dashboard", tab="rentals")
    )


@owner_portal.post("/dealerships/<int:dealer_id>/status")
@owner_required
def change_dealer_status(dealer_id):
    verify_csrf()
    action = request.form.get("action", "")
    reason = request.form.get("reason", "").strip()
    pending = 'COALESCE(approved, 0)=0 AND rejected_at IS NULL AND revoked_at IS NULL'
    approve = "SET approved=1, rejected_at=NULL, revoked_at=NULL, rejection_reason=NULL"
    updates = {
        "approve": (f"{approve} WHERE id=? AND {pending}", "Dealership approved."),
        "reject": (
            f"SET approved=0, rejected_at=CURRENT_TIMESTAMP, rejection_reason=? WHERE id=? AND {pending}",
            "Dealership application rejected.",
        ),
        "revoke": (
            "SET approved=0, revoked_at=CURRENT_TIMESTAMP WHERE id=? AND approved=1",
            "Dealership approval revoked.",
        ),
        "reapprove": (
            f"{approve} WHERE id=? AND COALESCE(approved, 0)=0 AND (rejected_at IS NOT NULL OR revoked_at IS NOT NULL)",
            "Dealership reapproved.",
        ),
    }
    if action not in updates or not 1 <= len(reason) <= 1000:
        abort(400, "Select a valid action and enter a reason of up to 1000 characters.")

    update, message = updates[action]
    params = (reason, dealer_id) if action == "reject" else (dealer_id,)
    with rental_db() as conn:
        changed = conn.execute(f"UPDATE dealers {update} RETURNING id", params).fetchone()
        if not changed:
            abort(409, "Dealership status changed. Refresh and try again.")
        conn.execute("""
            INSERT INTO wesell_dealer_review_history (dealer_id, owner_id, action, reason)
            VALUES (?, 1, ?, ?)
        """, (dealer_id, action, reason))

    flash(message)
    if request.form.get("return_to_dealer_file") == "1":
        return redirect(url_for("owner_portal.wesell_dealer_file", dealer_id=dealer_id, _anchor="approval"), code=303)
    return redirect(url_for("owner_portal.dashboard", tab="dealers",
                            status="pending" if request.form.get("queue") == "pending" else None,
                            history=dealer_id))


# ============================================
# OWNER LOGOUT
# ============================================

@owner_portal.post("/logout")
@owner_required
def logout():

    verify_csrf()

    session.clear()

    return redirect(
        url_for("owner_portal.login")
    )


# WESELL_RENTAL_PRINT_V1
@owner_portal.get("/rental-records/<int:trip_id>/print")
@owner_required
def print_rental_record(trip_id):
    from rental_portal import _render_rental_record_print
    return _render_rental_record_print(trip_id, owner=True)


_WESELL_STATUS_HISTORY = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Vehicle Status History | WE-SELL</title><style>{{ style }}</style></head><body><header><div><strong>WE-SELL</strong><small> ADMIN CONTROL CENTER</small></div><a style="color:white" href="{{ url_for(\'owner_portal.dashboard\',tab=\'fleet\') }}">Back to rental inventory</a></header><main><div class="panel"><h1>Vehicle Status History</h1><p>{{ vehicle.year }} {{ vehicle.make }} {{ vehicle.model }} · {{ vehicle.company_name }} · Vehicle #{{ vehicle.id }}</p><p>Current status: {% set status_style = {\'available\': (\'Available\',\'#dcfce7\',\'#166534\'), \'active\': (\'Available\',\'#dcfce7\',\'#166534\'), \'reserved\': (\'Reserved\',\'#fef3c7\',\'#92400e\'), \'rented\': (\'Rented\',\'#dbeafe\',\'#1e40af\'), \'maintenance\': (\'Under Maintenance\',\'#fee2e2\',\'#991b1b\'), \'unavailable\': (\'Unavailable\',\'#e2e8f0\',\'#475569\'), \'archived\': (\'Archived\',\'#f3e8ff\',\'#6b21a8\')}.get(vehicle.status, (vehicle.status|replace(\'_\',\' \')|title,\'#e2e8f0\',\'#475569\')) %}<span style="display:inline-block;white-space:nowrap;border-radius:20px;padding:6px 10px;font-size:12px;font-weight:700;background:{{ status_style[1] }};color:{{ status_style[2] }}">&#9679; {{ status_style[0] }}</span></p><p>Changes logged from the date this feature was installed. Manual availability is not a confirmed reservation.</p><div class="table-wrap"><table><thead><tr><th>Previous status</th><th>New status</th><th>Source</th><th>Changed at (UTC)</th></tr></thead><tbody>{% for e in events %}<tr><td>{% set status_style = {\'available\': (\'Available\',\'#dcfce7\',\'#166534\'), \'active\': (\'Available\',\'#dcfce7\',\'#166534\'), \'reserved\': (\'Reserved\',\'#fef3c7\',\'#92400e\'), \'rented\': (\'Rented\',\'#dbeafe\',\'#1e40af\'), \'maintenance\': (\'Under Maintenance\',\'#fee2e2\',\'#991b1b\'), \'unavailable\': (\'Unavailable\',\'#e2e8f0\',\'#475569\'), \'archived\': (\'Archived\',\'#f3e8ff\',\'#6b21a8\')}.get(e.previous_status, (e.previous_status|replace(\'_\',\' \')|title,\'#e2e8f0\',\'#475569\')) %}<span style="display:inline-block;white-space:nowrap;border-radius:20px;padding:6px 10px;font-size:12px;font-weight:700;background:{{ status_style[1] }};color:{{ status_style[2] }}">&#9679; {{ status_style[0] }}</span></td><td>{% set status_style = {\'available\': (\'Available\',\'#dcfce7\',\'#166534\'), \'active\': (\'Available\',\'#dcfce7\',\'#166534\'), \'reserved\': (\'Reserved\',\'#fef3c7\',\'#92400e\'), \'rented\': (\'Rented\',\'#dbeafe\',\'#1e40af\'), \'maintenance\': (\'Under Maintenance\',\'#fee2e2\',\'#991b1b\'), \'unavailable\': (\'Unavailable\',\'#e2e8f0\',\'#475569\'), \'archived\': (\'Archived\',\'#f3e8ff\',\'#6b21a8\')}.get(e.new_status, (e.new_status|replace(\'_\',\' \')|title,\'#e2e8f0\',\'#475569\')) %}<span style="display:inline-block;white-space:nowrap;border-radius:20px;padding:6px 10px;font-size:12px;font-weight:700;background:{{ status_style[1] }};color:{{ status_style[2] }}">&#9679; {{ status_style[0] }}</span></td><td>{{ {\'rental_company\':\'Rental company\',\'archive\':\'Archived by company\',\'reactivate\':\'Reactivated by company\',\'system_or_inventory_sync\':\'System / inventory sync\'}.get(e.source,e.source) }}</td><td>{{ e.changed_at }}</td></tr>{% else %}<tr><td colspan="4">No status changes recorded yet.</td></tr>{% endfor %}</tbody></table></div><p>{% if page>1 %}<a href="{{ url_for(\'owner_portal.rental_status_history\',vehicle_id=vehicle.id,page=page-1) }}">Previous</a> · {% endif %}Page {{ page }}{% if more %} · <a href="{{ url_for(\'owner_portal.rental_status_history\',vehicle_id=vehicle.id,page=page+1) }}">Next</a>{% endif %}</p></div></main></body></html>'


@owner_portal.post("/rental-companies/<int:company_id>/commission")
@owner_required
def change_commission(company_id):
    verify_csrf()
    rate = request.form.get("rate", "").strip()
    if rate == "":
        bps = None
    elif re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", rate) and Decimal(rate) <= 100:
        bps = int(Decimal(rate) * 100)
    else:
        flash("Enter a commission rate from 0 to 100 with up to two decimal places.")
        return redirect(url_for("owner_portal.dashboard", tab="rentals"))
    with rental_db() as conn:
        result = conn.execute("UPDATE rental_companies SET commission_bps=? WHERE id=?", (bps, company_id))
        if result.rowcount != 1:
            abort(404, "Rental company not found.")
    flash("Commission rate saved. No commission has been charged.")
    return redirect(url_for("owner_portal.dashboard", tab="rentals"))


@owner_portal.post("/commission-payments/<int:company_id>/record")
@owner_required
def record_commission_payment(company_id):
    from datetime import date

    verify_csrf()
    target = url_for("owner_portal.dashboard", tab="payments")

    amount = request.form.get("amount", "").strip()
    reference = request.form.get("payment_reference", "").strip()
    mode = request.form.get("mode", "")

    if mode not in ("test", "live"):
        flash("Select a valid payment mode.")
        return redirect(target)

    is_test = mode == "test"

    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", amount):
        flash("Enter a valid payment amount.")
        return redirect(target)

    cents = int(Decimal(amount) * 100)

    if cents <= 0 or not 1 <= len(reference) <= 200:
        flash("Invalid amount or payment reference.")
        return redirect(target)

    try:
        paid_on = date.fromisoformat(request.form.get("paid_on", ""))
    except ValueError:
        flash("Enter a valid payment date.")
        return redirect(target)

    if paid_on > date.today():
        flash("Payment date cannot be in the future.")
        return redirect(target)

    with rental_db() as conn:
        company = conn.execute(
            "SELECT id FROM rental_companies WHERE id=? FOR UPDATE",
            (company_id,)
        ).fetchone()

        if not company:
            abort(404)

        earned = conn.execute("""
            SELECT
            COALESCE((SELECT SUM(commission_cents)
            FROM rental_referrals
            WHERE company_id=? AND status='completed'
            AND (LEFT(UPPER(affiliate_id),12)='WESELL-TEST-')=?),0)
            +
            COALESCE((SELECT SUM(b.commission_cents)
            FROM rental_reservations b
            JOIN rental_vehicles v ON v.id=b.vehicle_id
            WHERE v.company_id=?
            AND b.status IN ('confirmed','completed')
            AND b.is_test=?),0) AS total
        """, (company_id, is_test, company_id, is_test)).fetchone()["total"]

        paid = conn.execute("""
            SELECT COALESCE(SUM(amount_cents),0) AS total
            FROM rental_commission_payments
            WHERE company_id=? AND is_test=?
        """, (company_id, is_test)).fetchone()["total"]

        duplicate = conn.execute("""
            SELECT 1 FROM rental_commission_payments
            WHERE company_id=?
            AND lower(trim(payment_reference))=lower(trim(?))
        """, (company_id, reference)).fetchone()

        if duplicate:
            flash("Duplicate payment reference.")
            return redirect(target)

        if cents > earned - paid:
            flash("Payment exceeds the outstanding commission.")
            return redirect(target)

        result = conn.execute("""
            INSERT INTO rental_commission_payments
            (company_id, amount_cents, payment_reference,
             paid_on, recorded_by, is_test)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
        """, (company_id, cents, reference, paid_on,
              "WE-SELL Owner", is_test))

        if result.rowcount != 1:
            flash("Duplicate payment reference.")
            return redirect(target)

    flash("Commission payment recorded successfully.")
    return redirect(target)


# WESELL_COMMISSION_REPORTS_V1
@owner_portal.get("/commission-report")
@owner_required
def commission_report():
    from datetime import datetime, timezone
    mode = request.args.get("mode", "live")
    if mode not in ("live", "test"):
        abort(400)
    raw = request.args.get("company_id")
    if raw is not None and (not raw.isascii() or not raw.isdigit() or len(raw)>9 or int(raw)<1):
        abort(400)
    company_id = int(raw) if raw is not None else None
    is_test = mode == "test"
    with rental_db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        where = " WHERE c.id=?" if company_id is not None else ""
        args = (company_id,) if company_id is not None else ()
        companies = conn.execute("""SELECT c.id,c.company_name,c.commission_bps,
          COALESCE(r.earned,0)+COALESCE(b.earned,0) AS earned,
          COALESCE(r.revenue,0)+COALESCE(b.revenue,0) AS revenue,
          COALESCE(r.referrals,0) AS referrals, COALESCE(r.completed,0) AS completed,
          COALESCE(p.paid,0) AS paid
          FROM rental_companies c
          LEFT JOIN (SELECT company_id, COUNT(*) AS referrals,
            COUNT(*) FILTER (WHERE status='completed') AS completed,
            SUM(commission_cents) FILTER (WHERE status='completed') AS earned,
            SUM(eligible_amount_cents) FILTER (WHERE status='completed') AS revenue
            FROM rental_referrals WHERE (LEFT(UPPER(affiliate_id),12)='WESELL-TEST-')=? GROUP BY company_id) r ON r.company_id=c.id
          LEFT JOIN (
            SELECT v.company_id,
              SUM(b.commission_cents) AS earned,
              SUM(b.total_amount_cents) AS revenue
            FROM rental_reservations b
            JOIN rental_vehicles v ON v.id=b.vehicle_id
            WHERE b.status IN ('confirmed','completed')
            AND b.is_test=?
            AND b.commission_cents IS NOT NULL
            GROUP BY v.company_id
          ) b ON b.company_id=c.id
          LEFT JOIN (SELECT company_id,SUM(amount_cents) AS paid FROM rental_commission_payments WHERE is_test=? GROUP BY company_id) p ON p.company_id=c.id
          """ + where + " ORDER BY c.company_name,c.id", (is_test,is_test,is_test)+args).fetchall()
        if company_id is not None and not companies:
            abort(404)
        payments = conn.execute("""SELECT c.company_name,p.paid_on,p.payment_reference,p.amount_cents
          FROM rental_commission_payments p JOIN rental_companies c ON c.id=p.company_id
          WHERE p.is_test=?""" + (" AND c.id=?" if company_id is not None else "") +
          " ORDER BY p.paid_on DESC,c.id,p.payment_reference", (is_test,)+args).fetchall()
    totals = {k:sum(c[k] for c in companies) for k in ('earned','paid','revenue','referrals','completed')}
    def money(cents):
        return '${:,.2f}'.format(Decimal(cents)/100)
    response = current_app.make_response(render_template_string(_COMMISSION_REPORT, companies=companies, payments=payments, totals=totals, money=money, mode=mode, company_id=company_id, generated=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')))
    response.headers['Cache-Control']='private, no-store'
    return response

_COMMISSION_REPORT = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>WE-SELL Commission Report</title><style>
*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#102945;font:14px Arial,sans-serif}main{max-width:1050px;margin:24px auto;background:white;padding:32px;border-radius:12px}.brand{font-size:28px;font-weight:900;color:#a67b00;border-bottom:3px solid #d4a900;padding-bottom:12px}h1{font-size:25px}h2{font-size:18px;margin-top:28px}.muted{color:#52657a}.tools{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}.tools a,.tools button{border:0;background:#061d37;color:white;padding:10px 14px;border-radius:7px;text-decoration:none;font:inherit;cursor:pointer}.tools .active{background:#ffc400;color:#061d37}.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:20px 0}.metric{border:1px solid #dce3eb;padding:14px;border-radius:8px}.metric b{display:block;font-size:22px;margin-top:8px}table{width:100%;border-collapse:collapse;table-layout:auto}th,td{text-align:left;padding:9px 6px;border-bottom:1px solid #dce3eb;overflow-wrap:anywhere}th{background:#edf1f6;font-size:12px}.num{text-align:right;white-space:nowrap}.test{color:#92400e;font-weight:bold}footer{margin-top:24px;border-top:1px solid #dce3eb;padding-top:12px;font-size:12px}@media(max-width:650px){main{padding:14px}.metrics{grid-template-columns:1fr}.table{overflow:auto}}@media print{@page{size:auto;margin:12mm}body{background:white;font-size:10pt}main{margin:0;padding:0;max-width:none}.tools{display:none}.metric,tr{break-inside:avoid}thead{display:table-header-group}h2{break-after:avoid}table{font-size:9pt}.metric b{font-size:16pt}}
</style></head><body><main><div class="tools"><a href="{{ url_for('owner_portal.dashboard',tab='payments') }}">Back to payments</a><a class="{{ 'active' if mode=='live' else '' }}" href="{{ url_for('owner_portal.commission_report',company_id=company_id,mode='live') }}">Live report</a><a class="{{ 'active' if mode=='test' else '' }}" href="{{ url_for('owner_portal.commission_report',company_id=company_id,mode='test') }}">Test report</a><button onclick="window.print()">Print / Save as PDF</button></div><div class="brand"><img src="{{ url_for('static', filename='wesell-brand-orange.png') }}" alt="WE-SELL" width="110" height="76" style="display:block;object-fit:contain;background:#fff;border-radius:8px;padding:6px;margin:0 0 8px"></div><h1>{{ 'Rental Company Commission Report' if company_id else 'General Commission Report' }}</h1><p>{{ companies[0].company_name if company_id else 'All rental companies' }} | All-time records | Generated {{ generated }}</p><p class="{{ 'test' if mode=='test' else 'muted' }}">{{ 'TEST REPORT - simulated transactions only' if mode=='test' else 'LIVE REPORT - test transactions excluded' }}</p><div class="metrics"><div class="metric">Commission earned<b>{{ money(totals.earned) }}</b></div><div class="metric">Payments received<b>{{ money(totals.paid) }}</b></div><div class="metric">Outstanding balance<b>{{ money(totals.earned-totals.paid) }}</b></div></div><p>Companies: {{ companies|length }} | Referrals: {{ totals.referrals }} | Completed referrals: {{ totals.completed }} | Eligible rental revenue: {{ money(totals.revenue) }}</p><h2>Company financial summary</h2><div class="table"><table><thead><tr><th>Company</th><th>Current rate</th><th class="num">Earned</th><th class="num">Paid</th><th class="num">Outstanding</th></tr></thead><tbody>{% for c in companies %}<tr><td>{{ c.company_name }} (#{{ c.id }})</td><td>{{ '%.2f'|format(c.commission_bps/100) ~ '%' if c.commission_bps is not none else 'Not set' }}</td><td class="num">{{ money(c.earned) }}</td><td class="num">{{ money(c.paid) }}</td><td class="num">{{ money(c.earned-c.paid) }}</td></tr>{% else %}<tr><td colspan="5">No companies.</td></tr>{% endfor %}</tbody></table></div><h2>Payment history</h2><div class="table"><table><thead><tr><th>Company</th><th>Date</th><th>Reference</th><th class="num">Amount</th></tr></thead><tbody>{% for p in payments %}<tr><td>{{ p.company_name }}</td><td>{{ p.paid_on }}</td><td>{{ p.payment_reference }}</td><td class="num">{{ money(p.amount_cents) }}</td></tr>{% else %}<tr><td colspan="4">No payments recorded.</td></tr>{% endfor %}</tbody></table></div><footer>Confidential | Recorded commissions and payments, not independent bank confirmation. Current rates may differ from historical agreed rates.</footer></main></body></html>"""

# WESELL_DOCUMENTS_V1
@owner_portal.route('/documents',methods=['GET','POST'])
@owner_required
def compliance_documents():
    from datetime import date
    from rental_portal import COMPLIANCE_LABELS
    if request.method=='POST':
        verify_csrf()
        status=request.form.get('status'); reason=request.form.get('reason','').strip()[:1000]
        if status not in ('verified','rejected','reopen') or not reason: abort(400,'Review reason required')
        try: doc_id=int(request.form.get('id',''))
        except ValueError: abort(400)
        with rental_db() as conn:
            doc=conn.execute("SELECT id,kind,status,reason,reviewed_at,company_id,renewal_of_id FROM rental_compliance_documents WHERE id=? AND replaced_at IS NULL FOR UPDATE",(doc_id,)).fetchone()
            if not doc: abort(404)
            if status=='verified' and doc['kind']=='insurance':
                abort(400,'Approve insurance through the Insurance Policy Verification page.')
            if status=='reopen':
                if doc['status'] not in ('verified','rejected'): abort(400,'Document is already pending')
                next_status='pending'
            else:
                if doc['status']!='pending': abort(400,'Document already reviewed')
                next_status=status
            conn.execute("""CREATE TABLE IF NOT EXISTS rental_document_review_audit (
                id BIGSERIAL PRIMARY KEY, document_id BIGINT NOT NULL REFERENCES rental_compliance_documents(id),
                previous_status TEXT NOT NULL, previous_reason TEXT, previous_reviewed_at TIMESTAMPTZ,
                new_status TEXT NOT NULL, new_reason TEXT NOT NULL, recorded_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            result=conn.execute("UPDATE rental_compliance_documents SET status=?,reason=?,reviewed_at=CASE WHEN ?='pending' THEN NULL ELSE now() END WHERE id=? AND replaced_at IS NULL AND (?!='verified' OR expires_on IS NULL OR expires_on>=CURRENT_DATE)",(next_status,reason,next_status,doc_id,next_status))
            if result.rowcount!=1: abort(400,'Document expired')

            # WESELL_RENEWAL_APPROVAL_V1
            if next_status == 'verified' and doc['renewal_of_id']:
                archived = conn.execute(
                    """UPDATE rental_compliance_documents
                       SET replaced_at=now()
                       WHERE id=? AND company_id=? AND kind=?
                       AND status='verified'
                       AND replaced_at IS NULL
                       AND id<>?""",
                    (doc['renewal_of_id'], doc['company_id'],
                     doc['kind'], doc_id)
                )
                if archived.rowcount != 1:
                    abort(409,'Original document changed. Review renewal again.')

            conn.execute("INSERT INTO rental_document_review_audit(document_id,previous_status,previous_reason,previous_reviewed_at,new_status,new_reason) VALUES (?,?,?,?,?,?)",(doc_id,doc['status'],doc['reason'],doc['reviewed_at'],next_status,reason))
        return redirect(url_for('owner_portal.compliance_documents'))
    search = request.args.get('q', '').strip()[:200]
    with rental_db() as conn:
        query = """SELECT d.id,d.kind,d.expires_on,d.status,
            d.reason,d.replaced_at,d.original_filename,
            c.id AS company_id,c.company_name,c.legal_business_name,
            c.license_number,c.business_address
            FROM rental_compliance_documents d
            JOIN rental_companies c ON c.id=d.company_id"""
        if search:
            query += """ WHERE strpos(lower(c.company_name),lower(?)) > 0
                OR strpos(lower(COALESCE(c.legal_business_name,'')),lower(?)) > 0
                ORDER BY d.id DESC"""
            rows = conn.execute(query,(search,search)).fetchall()
        else:
            rows = conn.execute(query + " ORDER BY d.id DESC").fetchall()
    response=current_app.make_response(render_template_string("""<!doctype html><title>Company Verification</title><style>{{ style }}</style><header><strong>WE-SELL | Company Verification</strong><a style="display:inline-block;background:#ffc107;color:#081e35;padding:9px 15px;border-radius:6px;font-size:14px;font-weight:bold;text-decoration:none;margin-left:20px;" href="{{ url_for('owner_portal.dashboard',tab='rentals') }}">&#8592; Back to Portal</a></header><main>
    <!-- WESELL_COMPANY_SEARCH_V1 -->
    <div class="panel" style="margin-bottom:20px;padding:18px;">
        <form method="get"
              action="{{ url_for('owner_portal.compliance_documents') }}"
              style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0;">
            <input type="search" name="q"
                   value="{{ request.args.get('q','') }}"
                   placeholder="Search company or legal business name..."
                   maxlength="200"
                   aria-label="Search company"
                   style="flex:1;min-width:220px;margin:0;padding:12px;border:1px solid #cbd5e1;border-radius:7px;">
            <button type="submit"
                    style="background:#ffc107;color:#081e35;padding:12px 24px;border:0;border-radius:7px;font-weight:bold;cursor:pointer;margin:0;">
                Search
            </button>
            <a href="{{ url_for('owner_portal.compliance_documents') }}"
               style="padding:11px 20px;border:1px solid #cbd5e1;border-radius:7px;text-decoration:none;color:#081e35;font-weight:bold;">
                Clear
            </a>
        </form>
        {% if request.args.get('q','') %}
        <p style="margin:14px 0 0;color:#475569;">
            {{ rows|length }} matching document(s)
        </p>
        {% if not rows %}
        <p>No matching company documents found.</p>
        {% endif %}
        {% endif %}
    </div>
    
<!-- WESELL_COMPANY_FOLDERS_V1 -->
<style>
.company-folder {
    background:white;
    border:1px solid #dbe3ed;
    border-radius:12px;
    margin-bottom:16px;
    overflow:hidden;
}
.company-folder summary {
    display:flex;
    align-items:center;
    gap:16px;
    padding:22px;
    cursor:pointer;
    list-style:none;
}
.company-folder summary:hover {
    background:#f8fafc;
}
.company-folder summary::-webkit-details-marker {
    display:none;
}
.company-folder .folder-icon {
    font-size:38px;
}
.company-folder .folder-name {
    font-size:20px;
    font-weight:bold;
    color:#081e35;
}
.company-folder .folder-meta {
    color:#64748b;
    font-size:13px;
    margin-top:6px;
}
.company-folder .folder-arrow {
    margin-left:auto;
    font-size:22px;
}
.company-folder[open] .folder-arrow {
    transform:rotate(180deg);
}
.folder-documents {
    padding:16px;
    background:#f1f5f9;
    border-top:1px solid #dbe3ed;
}
.folder-documents .panel {
    margin-bottom:12px;
}
</style>

{% for company_id, documents in rows|groupby('company_id') %}
{% set company = documents[0] %}
{% set active = documents|rejectattr('replaced_at')|list %}
<details class="company-folder">
    <summary>
        <span class="folder-icon">&#128193;</span>
        <div>
            <div class="folder-name">
                {{ company.company_name }}
            </div>
            <div class="folder-meta">
                {{ company.legal_business_name or 'Legal name not recorded' }}
            </div>
            <div class="folder-meta">
                {{ documents|length }} Documents |
                {{ active|selectattr('status','equalto','verified')|list|length }} Verified |
                {{ active|selectattr('status','equalto','pending')|list|length }} Pending |
                {{ active|selectattr('status','equalto','rejected')|list|length }} Rejected
            </div>
        </div>
        <span class="folder-arrow">&#8964;</span>
    </summary>
    <div class="folder-documents">
    {% for d in documents %}
    <div class="panel"><h2>{{ d.company_name }} — {{ labels.get(d.kind,d.kind) }}</h2><p>Legal name: {{ d.legal_business_name or 'Not recorded' }} | License: {{ d.license_number or 'Not recorded' }}</p><p>{% if d.replaced_at %}
        <strong style="color:#64748b">Archived</strong>
        | Previous status: {{ d.status|title }}
        {% else %}{{ d.status|title }}{% endif %} | Expires {{ d.expires_on or "No date declared — verify applicability" }} | {{ d.reason }}</p><p><b>Filename:</b> {{ d.original_filename or 'Original filename unavailable' }}</p>
        <a href="{{ url_for('owner_portal.compliance_download',doc_id=d.id) }}">Download PDF</a>
        {% if d.replaced_at %}
        <p style="color:#64748b;font-weight:bold">
        Replaced on {{ d.replaced_at }}.
        Retained for document history.
        </p>
        {% elif d.status=='pending' %}<form method="post"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="id" value="{{ d.id }}"><p>Business address: {{ d.business_address or "Not recorded" }}</p><p><a href="{{ url_for('owner_portal.screen_document',doc_id=d.id) }}">Screen PDF business information</a>
<div style="margin:14px 0;padding:16px;
background:#f8fafc;border:1px solid #dbe3ed;
border-radius:8px;">
<strong style="color:#0b2239;">
Official Business Verification
</strong>
<p style="font-size:14px;color:#475569;">
Confirm business information using official
government records before approving documents.
</p>
<a href="https://data.sandiego.gov/datasets/business-tax-certificates/"
target="_blank" rel="noopener noreferrer"
style="color:#07549e;">
San Diego Business Tax Certificate Records
</a>
<br><br>
<a href="https://bizfileonline.sos.ca.gov/search/business"
target="_blank" rel="noopener noreferrer"
style="color:#07549e;">
California Secretary of State Business Search
</a>
<p style="color:#946200;font-size:13px;">
Official record confirmation requires administrator review.
</p>
</div>

<div style="margin:14px 0;padding:16px;
background:#f8fafc;border:1px solid #dbe3ed;
border-radius:8px;">

<strong style="color:#0b2239;">
Official Insurance Verification
</strong>

<p style="font-size:14px;color:#475569;">
Confirm insurance provider authorization and
commercial rental vehicle coverage.
</p>

<a href="https://www.insurance.ca.gov/01-consumers/120-company/01-coprof/"
target="_blank" rel="noopener noreferrer">
California Insurance Company Verification
</a>

<br><br>

<a href="https://cdicloud.insurance.ca.gov/cal"
target="_blank" rel="noopener noreferrer">
Insurance Agent and Broker License Verification
</a>

<p style="color:#946200;font-size:13px;">
Individual policy validity must be confirmed
directly with the insurer or authorized representative.
</p>
</div>
<a hidden></a></p>
{% if d.kind == 'insurance' %}
<p><a href="{{ url_for('owner_portal.insurance_policy_review',doc_id=d.id) }}">
Open Insurance Policy Verification
</a></p>
{% endif %}
<label>Review evidence / reason</label><input name="reason" required maxlength="1000">{% if d.kind != 'insurance' %}<button style="background:#15803d;color:white" name="status" value="verified">Verify</button>{% else %}<a style="display:inline-block;background:#15803d;color:white;padding:10px 16px;border-radius:6px;text-decoration:none;" href="{{ url_for('owner_portal.insurance_policy_review',doc_id=d.id) }}">Approve Insurance</a>{% endif %} <button style="background:#b91c1c;color:white" name="status" value="rejected">Reject</button></form>{% else %}<form method="post"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="id" value="{{ d.id }}"><label>Reason for reopening</label><input name="reason" required maxlength="1000"><button name="status" value="reopen">Reopen for Review</button></form>{% if d.kind=='insurance' %}<p><a href="{{ url_for('owner_portal.insurance_policy_review',doc_id=d.id) }}">View Insurance Verification History</a></p>{% endif %}{% endif %}</div>{% else %}<p>No documents.</p>{% endfor %}
    </div>
</details>
{% endfor %}
</main>""",style=STYLE,rows=rows,csrf=csrf(),labels=COMPLIANCE_LABELS))
    response.headers['Cache-Control']='private, no-store'
    return response

@owner_portal.get('/documents/<int:doc_id>/download')
@owner_required
def compliance_download(doc_id):
    from flask import send_file
    from io import BytesIO
    with rental_db() as conn:
        row=conn.execute('SELECT content FROM rental_compliance_documents WHERE id=?',(doc_id,)).fetchone()
    if not row: abort(404)
    response=send_file(BytesIO(bytes(row['content'])),mimetype='application/octet-stream',as_attachment=True,download_name='compliance-document.pdf',max_age=0)
    response.headers['Cache-Control']='private, no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    return response

# WESELL_SCREENING_V1
@owner_portal.get('/documents/<int:doc_id>/screen')
@owner_required
def screen_document(doc_id):
    from rental_portal import screen_compliance_pdf
    with rental_db() as conn:
        row=conn.execute("SELECT d.content,c.legal_business_name,c.business_address,c.license_number FROM rental_compliance_documents d JOIN rental_companies c ON c.id=d.company_id WHERE d.id=?",(doc_id,)).fetchone()
    if not row: abort(404)
    result=screen_compliance_pdf(row['content'],row['legal_business_name'],row['business_address'],row['license_number'])
    response=current_app.make_response(render_template_string("""<!doctype html><title>Document screening</title><h1>Document screening</h1><p>{{ result }}</p><p>Administrator must verify issuing authority, validity and expiration independently.</p><a href="{{ url_for('owner_portal.compliance_documents') }}">Back to verification</a>""",result=result))
    response.headers['Cache-Control']='private, no-store'
    return response


# WESELL_INSURANCE_POLICY_V1
@owner_portal.route(
    '/documents/<int:doc_id>/insurance',
    methods=['GET','POST']
)
@owner_required
def insurance_policy_review(doc_id):
    from datetime import date
    from zoneinfo import ZoneInfo
    from datetime import datetime

    today = datetime.now(
        ZoneInfo("America/Los_Angeles")
    ).date()

    fields = [
        ('insurer','Insurance company name'),
        ('naic','NAIC company number'),
        ('policy','Policy number'),
        ('insured','Named insured business'),
        ('representative','Insurance representative'),
        ('reference','Confirmation reference'),
        ('contact','Independently obtained contact details')
    ]

    checks = [
        ('authorized','Insurer authorization confirmed'),
        ('identity','Named insured confirmed'),
        ('active','Policy currently active'),
        ('coverage','Commercial rental coverage confirmed'),
        ('confirmed','Independent confirmation received')
    ]

    if request.method == 'POST':
        verify_csrf()

    with rental_db() as conn:
        doc = conn.execute("""
            SELECT d.id,d.kind,d.status,d.expires_on,
                   d.reason,d.reviewed_at,d.company_id,
                   d.renewal_of_id,
                   c.company_name,c.legal_business_name
            FROM rental_compliance_documents d
            JOIN rental_companies c ON c.id=d.company_id
            WHERE d.id=? AND d.kind='insurance'
            AND d.replaced_at IS NULL
            FOR UPDATE OF d
        """,(doc_id,)).fetchone()

        if not doc:
            abort(404)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS
            rental_insurance_verifications (
                id BIGSERIAL PRIMARY KEY,
                document_id BIGINT NOT NULL
                    REFERENCES rental_compliance_documents(id),
                insurer TEXT NOT NULL,
                naic TEXT NOT NULL,
                policy TEXT NOT NULL,
                insured TEXT NOT NULL,
                representative TEXT NOT NULL,
                reference TEXT NOT NULL,
                contact TEXT NOT NULL,
                effective_on DATE NOT NULL,
                expires_on DATE NOT NULL,
                notes TEXT NOT NULL,
                checklist TEXT NOT NULL,
                is_test BOOLEAN NOT NULL DEFAULT TRUE,
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """)

        if request.method == 'POST':
            if doc['status'] != 'pending':
                abort(400,'Document is not pending.')

            values = [
                request.form.get(key,'').strip()
                for key,label in fields
            ]

            if any(not v or len(v)>300 for v in values):
                abort(400,'Complete all required fields.')

            try:
                effective = date.fromisoformat(
                    request.form.get('effective_on','')
                )
                expires = date.fromisoformat(
                    request.form.get('expires_on','')
                )
            except ValueError:
                abort(400,'Invalid policy dates.')

            if not effective <= today <= expires:
                abort(400,'Policy dates are not currently valid.')

            if doc['expires_on'] != expires:
                abort(400,'Policy expiration differs from uploaded record.')

            selected = [
                key for key,label in checks
                if request.form.get(key)=='yes'
            ]

            if len(selected) != len(checks):
                abort(400,'Complete every confirmation check.')

            notes = request.form.get('notes','').strip()

            if not notes or len(notes)>2000:
                abort(400,'Verification evidence is required.')

            action = request.form.get('action')

            if action not in ('test','approve'):
                abort(400,'Invalid action.')

            is_test = action == 'test'

            if not is_test:
                if request.form.get('live_confirmation') != 'yes':
                    abort(400,'Independent verification required.')

            conn.execute("""
                INSERT INTO rental_insurance_verifications
                (document_id,insurer,naic,policy,insured,
                 representative,reference,contact,
                 effective_on,expires_on,notes,checklist,is_test)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,(
                doc_id,*values,effective,expires,
                notes,','.join(selected),is_test
            ))

            if not is_test:
                reason = 'Insurance verified. Reference: ' + values[5]

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS rental_document_review_audit (
                        id BIGSERIAL PRIMARY KEY,
                        document_id BIGINT NOT NULL
                            REFERENCES rental_compliance_documents(id),
                        previous_status TEXT NOT NULL,
                        previous_reason TEXT,
                        previous_reviewed_at TIMESTAMPTZ,
                        new_status TEXT NOT NULL,
                        new_reason TEXT NOT NULL,
                        recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                """)

                result = conn.execute("""
                    UPDATE rental_compliance_documents
                    SET status='verified',reason=?,reviewed_at=now()
                    WHERE id=? AND status='pending'
                    AND replaced_at IS NULL
                    AND expires_on>=CURRENT_DATE
                """,(reason,doc_id))

                if result.rowcount != 1:
                    abort(400,'Document expired or changed.')

                if doc['renewal_of_id']:
                    archived = conn.execute("""
                        UPDATE rental_compliance_documents
                        SET replaced_at=now()
                        WHERE id=? AND company_id=?
                        AND kind='insurance'
                        AND status='verified'
                        AND replaced_at IS NULL
                        AND id<>?
                    """,(
                        doc['renewal_of_id'],
                        doc['company_id'],doc_id
                    ))

                    if archived.rowcount != 1:
                        abort(409,'Original policy changed.')

                conn.execute("""
                    INSERT INTO rental_document_review_audit
                    (document_id,previous_status,previous_reason,
                     previous_reviewed_at,new_status,new_reason)
                    VALUES (?,?,?,?,?,?)
                """,(
                    doc_id,doc['status'],doc['reason'],
                    doc['reviewed_at'],'verified',reason
                ))

            return redirect(url_for(
                'owner_portal.insurance_policy_review',
                doc_id=doc_id
            ))

        history = conn.execute("""
            SELECT * FROM rental_insurance_verifications
            WHERE document_id=?
            ORDER BY id DESC LIMIT 100
        """,(doc_id,)).fetchall()

    response = current_app.make_response(
        render_template_string("""
        <!doctype html>
        <title>Insurance Policy Verification</title>
        <style>{{ style }}</style>

        <header>
        <div style="display:flex;align-items:center;gap:20px;flex-wrap:wrap;">
        <a style="display:inline-block;background:#ffc107;color:#081e35;padding:9px 15px;border-radius:6px;font-size:14px;font-weight:bold;text-decoration:none;"
           href="{{ url_for('owner_portal.compliance_documents') }}">
        &#8592; Back to Company Verification
        </a>
        <strong>WE-SELL | Insurance Policy Verification</strong>
        </div>
        </header>

        <main>

        <div class="panel">
        <h2>{{ doc.company_name }}</h2>
        <p>Legal name: {{ doc.legal_business_name }}</p>

        <p style="color:#946200;font-weight:bold">
        Insurance approval requires independent confirmation
        from the insurance provider. Test records never approve insurance.
        </p>

        {% if doc.status == 'pending' %}
        <form method="post">
        <input type="hidden" name="csrf" value="{{ csrf }}">

        {% for key,label in fields %}
        <label>{{ label }}</label>
        <input name="{{ key }}" required maxlength="300">
        {% endfor %}

        <label>Policy effective date</label>
        <input type="date" name="effective_on" required>

        <label>Policy expiration date</label>
        <input type="date" name="expires_on"
               value="{{ doc.expires_on or '' }}" required>

        <h3>Verification checklist</h3>

        {% for key,label in checks %}
        <p><label>
        <input type="checkbox" name="{{ key }}"
               value="yes" required style="width:auto">
        {{ label }}
        </label></p>
        {% endfor %}

        <label>Verification evidence / notes</label>
        <textarea name="notes" required maxlength="2000"
                  style="width:100%;min-height:100px"></textarea>

        <p>
        <label>
        <input type="checkbox" name="live_confirmation"
               value="yes" style="width:auto">
        I independently confirmed this actual insurance policy
        with the insurer or authorized representative.
        </label>
        </p>

        <p>
        <button name="action" value="approve"
                style="background:#15803d;color:white">
        Approve Insurance
        </button>

        <button name="action" value="test"
                style="background:#64748b;color:white">
        Save Test Verification
        </button>
        </p>
        </form>
        {% endif %}
        </div>

        <div class="panel">
        <h2>Insurance Verification History</h2>

        {% for h in history %}
        <div style="border-bottom:1px solid #ddd;padding:12px">
        <strong>{{ h.insurer }}</strong>
        <p>Policy: {{ h.policy }}</p>
        <p>Named insured: {{ h.insured }}</p>
        <p>Expiration: {{ h.expires_on }}</p>
        <p>Confirmation: {{ h.reference }}</p>
        <p>Representative: {{ h.representative }}</p>
        <p>Contact: {{ h.contact }}</p>
        <p>NAIC: {{ h.naic }}</p>
        <p>Evidence: {{ h.notes }}</p>
        <p>Recorded: {{ h.recorded_at }}</p>
        {% if h.is_test %}
        <strong style="color:#946200">TEST RECORD</strong>
        {% else %}
        <strong style="color:#15803d">LIVE VERIFICATION</strong>
        {% endif %}
        </div>
        {% else %}
        <p>No insurance verification records.</p>
        {% endfor %}
        </div>
        </main>
        """,style=STYLE,doc=doc,fields=fields,
        checks=checks,history=history,csrf=csrf())
    )

    response.headers['Cache-Control']='private, no-store'
    return response

# WESELL_OWNER_REPORTS_V1
from wesell_owner_reports import register_reports as _register_owner_reports
_register_owner_reports(owner_portal, owner_required, rental_db, "SELECT c.id, c.company_name,\n                    COALESCE((SELECT SUM(r.commission_cents)\n                        FROM rental_referrals r\n                        WHERE r.company_id = c.id\n                        AND r.status = 'completed'\n                        AND upper(r.affiliate_id) NOT LIKE 'WESELL-TEST-%%'), 0) +\n                    COALESCE((SELECT SUM(b.commission_cents)\n                        FROM rental_reservations b\n                        JOIN rental_vehicles v ON v.id=b.vehicle_id\n                        WHERE v.company_id=c.id\n                        AND b.status IN ('confirmed','completed')\n                        AND b.is_test IS FALSE), 0) AS earned,\n                    COALESCE((SELECT SUM(p.amount_cents)\n                        FROM rental_commission_payments p\n                        WHERE p.company_id = c.id\n                        AND p.is_test = FALSE), 0) AS paid\n                FROM rental_companies c\n                ORDER BY c.company_name, c.id")
