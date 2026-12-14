"""WE-SELL About, Support, Feedback, and the private submissions inbox."""
import re
import cars_agreements
from time import time
from uuid import uuid4

from wesell_sites import is_travelers
from flask import abort, make_response, redirect, render_template_string, request, session, url_for


SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_public_messages (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('support', 'feedback')),
    topic TEXT NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    message TEXT NOT NULL,
    account_type TEXT NOT NULL DEFAULT '',
    business TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS wesell_public_messages_recent
ON wesell_public_messages (kind, created_at DESC, id);
"""

ACCOUNTS = {"customer": "Customer", "dealership": "Dealership", "rental": "Rental company", "other": "Other"}

TOPICS = {
    "support": (
        ("account", "Account or sign-in"),
        ("rental", "Rental search or reservation"),
        ("seller", "Sell my car"),
        ("listing", "Vehicle listing or inquiry"),
        ("business", "Dealership or rental company account"),
        ("safety", "Report a listing, safety, or fraud concern"),
        ("privacy", "Privacy request"),
        ("other", "Other"),
    ),
    "feedback": (
        ("suggestion", "Feature suggestion"),
        ("problem", "Website problem"),
        ("experience", "Marketplace experience"),
        ("other", "Other"),
    ),
}


def init_schema(connect):
    conn = connect()
    try:
        conn.execute("SELECT pg_advisory_xact_lock(1786541230)")
        conn.execute(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def private_page(template, **context):
    response = make_response(render_template_string(template, **context))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def register(app, owner, db, owner_required, owner_csrf, verify_owner_csrf, connect=None):
    # WESELL_SUPPORT_CHAT_V1
    from wesell_support_chat import register_chat

    register_chat(app)

    @app.get("/about-us")
    def wesell_about_us():
        return render_template_string(PUBLIC_PAGE, kind="about", title="About Us")

    def message_form(kind):
        # WESELL_DEALERSHIP_SUPPORT_VIEW
        dealership_help = kind == "support" and not is_travelers()
        title = kind.title()
        if kind == "support":
            title = "WE-SELL Cars Support" if dealership_help else "Rentals Support"
        contact_url = url_for(f"wesell_{kind}")
        topics = TOPICS[kind]
        accounts = ACCOUNTS
        if dealership_help:
            topics = tuple((key, "Dealership advertising, inventory or billing" if key == "business" else label)
                           for key, label in topics if key != "rental")
            accounts = {key: label for key, label in ACCOUNTS.items() if key != "rental"}
        elif kind == "support":
            topics = tuple((key, "Rental company account" if key == "business" else label)
                           for key, label in topics if key not in ("listing","seller"))
            accounts = {key: label for key, label in ACCOUNTS.items() if key != "dealership"}
        values = dict(name="", email="", topic="", message="", account_type="", business="", phone="")
        if dealership_help and request.args.get("area") in ("advertise", "dealer"):
            values.update(account_type="dealership", topic="business")
            title = "Advertise on WE-SELL Cars" if request.args.get("area") == "advertise" else "Dealer Support"
        elif dealership_help and request.args.get("area") == "privacy":
            values.update(topic="privacy")
        errors = []
        if request.method == "POST":
            values = {key: request.form.get(key, "").strip() for key in values}
            if request.form.get("website"):
                abort(400)
            if request.form.get("seller_request") == "1":
                if not dealership_help:
                    abort(400)
                cars_agreements.require_acceptance()
                fields = {"year": 4, "make": 50, "model": 50, "trim": 60, "mileage": 7,
                          "zip_code": 5, "condition": 16, "asking_price": 8, "vin": 17, "notes": 2000}
                car = {key: request.form.get(key, "").strip() for key in fields}
                if (any(len(car[k]) > limit for k, limit in fields.items())
                    or not all((values["name"], values["phone"], car["make"], car["model"]))
                    or not re.fullmatch(r"[0-9]{4}", car["year"])
                    or not 1990 <= int(car["year"]) <= 2027
                    or not re.fullmatch(r"[0-9]{5}", car["zip_code"])
                    or not re.fullmatch(r"[0-9]+", car["mileage"])
                    or not re.fullmatch(r"[0-9]*", car["asking_price"])
                    or car["condition"] not in ("good","fair","excellent","needs_repairs")
                    or (car["vin"] and not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", car["vin"].upper()))):
                    errors.append("Check the vehicle and contact details. You can correct the request below.")
                values.update(topic="seller", account_type="customer", business="",
                              message="Seller request\n" + "\n".join(
                                  f"{k.replace('_', ' ').title()} — {v[:fields[k]]}" for k,v in car.items() if v))
            if values["topic"] not in dict(topics):
                errors.append("Choose a topic.")
            if kind == "support":
                if values["account_type"] not in accounts:
                    errors.append("Choose which type of account you need help with.")
                if len(values["business"]) > 120 or len(values["phone"]) > 30:
                    errors.append("Use no more than 120 characters for the business name and 30 for the phone.")
            else:
                values.update(account_type="", business="", phone="")
            if len(values["name"]) > 100:
                errors.append("Use 100 characters or fewer for your name.")
            email = values["email"]
            if (kind == "support" or email) and (len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
                errors.append("Enter a valid email address so we can reply.")
            if not 10 <= len(values["message"]) <= 4000:
                errors.append("Enter a message between 10 and 4,000 characters.")
            if any("\x00" in value for value in values.values()):
                errors.append("Remove invalid characters from the form.")
            now = int(time())
            last = session.get("wesell_last_public_message", 0)
            result = 422
            if type(last) is int and 0 <= now - last < 15:
                errors.append("Please wait a few seconds before sending another message.")
                result = 429
            if not errors:
                reference = ("S-" if kind == "support" else "F-") + uuid4().hex.upper()
                conn = db()
                conn.execute("""
                    INSERT INTO wesell_public_messages(id,kind,topic,name,email,message,account_type,business,phone)
                    VALUES(?,?,?,?,?,?,?,?,?)
                """, (reference, kind, values["topic"], values["name"], email, values["message"],
                      values["account_type"], values["business"], values["phone"]))
                if request.form.get("seller_request") == "1":
                    cars_agreements.record(conn, "seller", reference)
                if kind == "support" and dealership_help:
                    from wesell_support_notifications import (
                        mark_schema_ready, queue_notification, start_worker,
                    )
                    queue_notification(conn, reference)
                conn.commit()
                if kind == "support" and dealership_help and connect is not None:
                    mark_schema_ready()
                    try:
                        start_worker(app, connect)
                    except Exception as exc:
                        app.logger.error("Cars support notification worker could not start (%s).", type(exc).__name__)
                session["wesell_last_public_message"] = now
                session["wesell_public_message_receipt"] = {"kind": kind, "reference": reference}
                return redirect(contact_url, code=303)
            response = private_page(PUBLIC_PAGE, kind=kind, title=title, topics=topics, accounts=accounts, values=values,
                            dealership_help=dealership_help, contact_url=contact_url, errors=errors)
            response.status_code = result
            return response

        receipt = session.get("wesell_public_message_receipt") or {}
        reference = session.pop("wesell_public_message_receipt")["reference"] if receipt.get("kind") == kind else None
        return private_page(PUBLIC_PAGE, kind=kind, title=title, topics=topics, accounts=accounts, values=values,
                            dealership_help=dealership_help, contact_url=contact_url,
                            errors=errors, reference=reference)

    @app.route("/support", methods=["GET", "POST"])
    def wesell_support():
        return message_form("support")

    @app.route("/feedback", methods=["GET", "POST"])
    def wesell_feedback():
        return message_form("feedback")

    @owner.get("/website-messages")
    @owner_required
    def website_messages():
        kind = request.args.get("kind", "")
        if kind not in ("", *TOPICS):
            abort(400)
        state = request.args.get("state", "")
        state_clauses = {"": "", "new": " AND reviewed_at IS NULL", "reviewed": " AND reviewed_at IS NOT NULL"}
        if state not in state_clauses:
            abort(400)
        page = max(1, min(100000, request.args.get("page", 1, type=int)))
        rows = db().execute("""
            SELECT id,kind,topic,name,email,message,account_type,business,phone,created_at,reviewed_at
            FROM wesell_public_messages WHERE (?='' OR kind=?)
        """ + state_clauses[state] + " ORDER BY created_at DESC, id DESC LIMIT 51 OFFSET ?",
            (kind, kind, (page - 1) * 50)).fetchall()
        return private_page(INBOX, rows=rows[:50], page=page, more=len(rows) > 50, kind=kind,
                            state=state, accounts=ACCOUNTS, topics={key: dict(value) for key, value in TOPICS.items()}, csrf=owner_csrf())

    @owner.post("/website-messages/<reference>/review")
    @owner_required
    def review_website_message(reference):
        verify_owner_csrf()
        conn = db()
        result = conn.execute("""
            UPDATE wesell_public_messages SET reviewed_at=COALESCE(reviewed_at,CURRENT_TIMESTAMP)
            WHERE id=? RETURNING id
        """, (reference,)).fetchone()
        if not result:
            abort(404)
        conn.commit()
        return redirect(url_for("owner_portal.website_messages"), code=303)


PUBLIC_PAGE = """{% extends 'base.html' %}
{% block title %}{{ title }} | WE-SELL{% endblock %}
{% block content %}
<style>
.ws-info{max-width:1040px;margin:auto;padding:46px 22px 66px;color:#102945}
.ws-info h1{font-size:clamp(33px,5vw,52px);margin:0 0 12px;line-height:1.12;letter-spacing:-.025em}
.ws-info h2{font-size:21px;line-height:1.25;margin:0 0 8px}.ws-info p{margin:0 0 14px;line-height:1.6}
.ws-info a{color:#145982;text-underline-offset:3px}.ws-info a:focus-visible,.ws-info button:focus-visible{outline:3px solid #17688f;outline-offset:3px}
.ws-info .intro{color:#455d73;font-size:17px;max-width:660px}.ws-info .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:14px;margin:24px 0}
.ws-info .card,.ws-info form{padding:20px;border:1px solid #dbe5ee;border-radius:12px;background:#f7f9fc}
.ws-info .actions{display:flex;gap:18px;flex-wrap:wrap;margin:24px 0 0}
.ws-info form{max-width:720px;margin-top:20px;display:grid;gap:13px}
.ws-info label{display:grid;gap:5px;font-weight:650}.ws-info input:not([type=hidden]),.ws-info textarea,.ws-info select{font:inherit;box-sizing:border-box;width:100%;padding:9px 10px;border:1px solid #a9bdce;border-radius:7px;background:#fff;color:#102945}
.ws-info textarea{min-height:145px;resize:vertical}.ws-info button{justify-self:start;background:#123b62;color:#fff;border:0;border-radius:8px;padding:11px 16px;font:inherit;font-weight:750;cursor:pointer}
.ws-info .notice{background:#e8f4ee;padding:14px 17px;border-radius:8px;margin:18px 0}.ws-info .errors{background:#fff0ee;padding:14px 33px;border-radius:8px}
{% if dealership_help %}body.ws-cars #ws-chat-launcher{display:none!important}{% endif %}
.ws-info .support-form{grid-area:form}.ws-info .support-side{grid-area:side;background:#eaf5f2;border-left:4px solid #218478;padding:22px;border-radius:0 10px 10px 0}
.ws-info .support-grid{display:grid;grid-template-columns:minmax(0,2.1fr) minmax(0,1fr);grid-template-areas:"form side";align-items:start;gap:22px;margin-top:24px}
.ws-info .support-grid form{margin:0;background:white;box-shadow:0 8px 25px #1838510b}
.ws-info .fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.ws-info .support-side h2:not(:first-child){margin-top:22px}
@media(max-width:750px){.ws-info .support-grid{grid-template-columns:1fr;grid-template-areas:"form" "side"}}
@media(max-width:520px){.ws-info .fields{grid-template-columns:1fr}}
.ws-info .hint{color:#435b70;font-size:14px;margin:0}.ws-info .receipt{overflow-wrap:anywhere}
</style>
<div class="ws-info"><h1>{{ 'About WE-SELL' if kind == 'about' else title }}</h1>
{% if kind == 'about' %}
<p class="intro">{{ 'Find a rental from a local company with WE-SELL Travelers.' if is_travelers() else 'WE-SELL Cars connects buyers with local dealerships and private sellers.' }}</p>
<div class="cards">
{% if is_travelers() %}<section class="card"><h2>Find a rental</h2><p>Compare local rental options. Depending on the listing, send a reservation request through WE-SELL or continue to the rental company’s website.</p></section>
{% else %}<section class="card"><h2>Find a car</h2><p>Compare prices and mileage, then ask about availability.</p><a href="/dealerships">Search cars →</a></section>
<section class="card"><h2>Sell your car</h2><p>Send your vehicle details privately to the Cars team.</p><a href="{{ url_for('sell_car') }}">Start a request →</a></section>{% endif %}
<section class="card"><h2>Reach more customers</h2><p>{{ 'Rental companies can list their fleet and receive requests.' if is_travelers() else 'Dealerships can showcase inventory and manage buyer inquiries.' }}</p></section>
</div>
<p>{{ 'Confirm booking details with the rental provider.' if is_travelers() else 'Complete the sale directly with the seller.' }}</p>
<div class="actions"><a href="/">Explore WE-SELL</a><a href="{{ url_for('wesell_support') }}">Contact support</a><a href="{{ url_for('wesell_feedback') }}">Share feedback</a></div>
{% else %}
{% if kind == 'support' %}
{% if dealership_help %}
<p class="intro">Ask about a car, a seller listing, a test drive, or your dealership account.</p>
<p>Email the Cars team at <a href="mailto:dealerships@gowesell.com">dealerships@gowesell.com</a>.</p>
{% else %}
<p class="intro">Get help with your rental search, reservation request, or booking questions.</p>
<p>Email Rentals Support at <a href="mailto:rentals@gowesell.com">rentals@gowesell.com</a>.</p>
{% endif %}

{% else %}
<p class="intro">Tell us what worked, what was confusing, or what would make WE-SELL easier to use.</p>
<p>If you need help with a specific account or {{ 'booking' if is_travelers() else 'listing' }}, <a href="{{ url_for('wesell_support') }}">contact Support</a>.</p>
{% endif %}
{% if reference %}
<section class="notice" role="status"><h2>{{ 'Support request received' if kind == 'support' else 'Feedback received' }}</h2>
<p class="receipt">Reference <strong>{{ reference }}</strong></p></section>
<a href="{{ contact_url }}">Send another {{ 'request' if kind == 'support' else 'message' }}</a>
{% else %}
{% if errors %}<ul class="errors" role="alert">{% for error in errors %}<li>{{ error }}</li>{% endfor %}</ul>{% endif %}
{% if kind == 'support' %}<div class="support-grid">{% endif %}
<form method="post" action="{{ contact_url }}"{% if kind == 'support' %} class="support-form" id="ws-support-request" tabindex="-1"{% endif %}>
{% if kind == 'support' %}<h2>Contact WE-SELL</h2>{% endif %}
<input type="hidden" name="csrf" value="{{ csrf }}">
<div hidden><label>Leave empty<input name="website" tabindex="-1" autocomplete="off"></label></div>
{% if kind == 'support' %}
<div class="fields">
<label>I’m contacting you as<select name="account_type" required><option value="">Select one</option>
{% for key,label in accounts.items() %}<option value="{{ key }}"{% if values.account_type == key %} selected{% endif %}>{{ label }}</option>{% endfor %}
</select></label>
<label>Business name (optional)<input name="business" autocomplete="organization" maxlength="120" value="{{ values.business }}"></label>
</div>
{% endif %}
<label>Topic<select name="topic" required><option value="">Choose a topic</option>
{% for key,label in topics %}<option value="{{ key }}"{% if values.topic == key %} selected{% endif %}>{{ label }}</option>{% endfor %}
</select></label>
<div class="fields"><label>Name (optional)<input name="name" autocomplete="name" maxlength="100" value="{{ values.name }}"></label>
<label>Email{% if kind == 'feedback' %} (optional){% endif %}<input type="email" name="email" autocomplete="email" maxlength="254" value="{{ values.email }}"{% if kind == 'support' %} required{% endif %}></label>
</div>
{% if kind == 'support' %}<label>Phone (optional)<input type="tel" name="phone" autocomplete="tel" maxlength="30" value="{{ values.phone }}"></label>{% endif %}
<label>Message<textarea name="message" required minlength="10" maxlength="4000" aria-describedby="ws-message-hint">{{ values.message }}</textarea></label>
<p class="hint" id="ws-message-hint">Do not include passwords, card numbers, or ID documents.</p>
{% if not is_travelers() %}<p>We store your details and message to review and respond. Leave out sensitive documents. <a href="/cars/privacy" target="_blank" rel="noopener">Privacy Policy</a></p>{% endif %}
<button type="submit">{{ 'Send support request'  if kind == 'support' else 'Send feedback' }}</button>
</form>
{% if kind == 'support' %}
<aside class="support-side">
<button id="ws-chat-open" type="button" aria-haspopup="dialog" aria-controls="ws-chat" hidden>Chat with WE-SELL</button>
{% if dealership_help %}
<h2>Vehicle listings and appointments</h2>
<p>For current pricing, availability, or a test drive, contact the dealership shown on the listing. For help with a WE-SELL inquiry or the Dealership Portal, use this form.</p>
<h2>Help us find your request</h2>
<p>Include the dealership name, listing link, or appointment date if you have it.</p>
{% else %}
<h2>Existing rental booking</h2>
<p>For pickup, changes, or refunds on a booking made on a rental company’s website, contact the company shown on your confirmation.</p>
<h2>Help us find your request</h2>
<p>Include a booking reference or listing link if you have one.</p>
{% endif %}
<a href="{{ url_for('wesell_feedback') }}">Share a suggestion instead</a>
</aside></div>
{% endif %}
{% endif %}
{% endif %}</div>
{% if kind == 'support' and not reference %}{% include 'wesell/support_chat.html' %}{% endif %}
{% endblock %}"""

INBOX = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Website Messages | WE-SELL</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5fa;color:#102945;font:16px/1.6 system-ui,sans-serif}
main{max-width:1000px;margin:auto;padding:30px 20px 55px}a{color:#184e79}h1{margin:14px 0}p{margin:6px 0}
form,nav{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin:16px 0}label{display:grid;font-weight:650}
select,button{font:inherit;padding:7px 10px;border-radius:7px;border:1px solid #aec0ce}button{background:#193d60;color:white;cursor:pointer}
details{border:1px solid #dce4ed;background:#fff;border-radius:10px;padding:14px;margin:10px 0;overflow-wrap:anywhere}
summary{font-weight:720;cursor:pointer}.message{white-space:pre-wrap}.meta{color:#415a73;font-size:14px}
</style></head><body><main>
<a href="{{ url_for('owner_portal.dashboard') }}">Back to Owner Portal</a><h1>Website Messages</h1>
<form method="get">
<label>Type<select name="kind"><option value="">All messages</option>
{% for key,label in [('support','Support'),('feedback','Feedback')] %}<option value="{{ key }}"{% if kind == key %} selected{% endif %}>{{ label }}</option>{% endfor %}</select></label>
<label>Status<select name="state"><option value="">All statuses</option>
{% for key,label in [('new','New'),('reviewed','Reviewed')] %}<option value="{{ key }}"{% if state == key %} selected{% endif %}>{{ label }}</option>{% endfor %}</select></label>
<button>Filter messages</button></form>
{% for row in rows %}
<details><summary>{{ row.kind|title }} · {{ topics[row.kind].get(row.topic, row.topic) }} · {{ 'Reviewed' if row.reviewed_at else 'New' }}</summary>
<p class="meta">{{ row.id }} · {{ row.created_at }}</p>
{% if row.name %}<p>From {{ row.name }}</p>{% endif %}
{% if row.email %}<p>Email {{ row.email }}</p>{% endif %}
{% if row.account_type %}<p>Account type {{ accounts.get(row.account_type, row.account_type) }}</p>{% endif %}
{% if row.business %}<p>Business {{ row.business }}</p>{% endif %}
{% if row.phone %}<p>Phone {{ row.phone }}</p>{% endif %}
<p class="message">{{ row.message }}</p>
{% if not row.reviewed_at %}
<form method="post" action="{{ url_for('owner_portal.review_website_message', reference=row.id) }}">
<input type="hidden" name="csrf" value="{{ csrf }}"><button>Mark reviewed</button></form>
{% endif %}</details>
{% else %}<p>No messages match these filters.</p>{% endfor %}
{% if page > 1 or more %}<nav aria-label="Message pages">
{% if page > 1 %}<a href="{{ url_for('owner_portal.website_messages', kind=kind, state=state, page=page-1) }}">Previous</a>{% endif %}
{% if more %}<a href="{{ url_for('owner_portal.website_messages', kind=kind, state=state, page=page+1) }}">Next</a>{% endif %}
</nav>{% endif %}</main></body></html>"""
