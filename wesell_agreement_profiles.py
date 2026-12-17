"""Reusable profile and defaults for WE-SELL dealer agreements."""
import json
import re

from flask import abort, flash, redirect, render_template, request, session, url_for
from secrets import compare_digest, token_urlsafe

DEAL_FIELDS = {"term_months", "monthly_price", "start_date", "renewal", "inventory_limit"}
COMPANY_FIELDS = (
    ("wesell_entity", "WE-SELL legal name and entity type", 160, "text"),
    ("wesell_address", "WE-SELL business address", 220, "text"),
    ("wesell_notice_email", "WE-SELL notice email", 254, "email"),
    ("services", "Standard included services", 800, "textarea"),
    ("listing_type", "Default vehicle inventory type", 12, "listing"),
    ("inventory_limit", "Default active listing limit", 6, "number"),
    ("feed_source", "Default inventory source", 140, "text"),
    ("notice_days", "Written notice days for monthly renewal", 3, "number"),
)
DEALER_FIELDS = (
    ("dealer_legal_name", "Dealership legal name and entity type", 160, "text"),
    ("dealer_trade_name", "Dealership trade name", 140, "text"),
    ("dealer_address", "Full covered store address", 220, "text"),
    ("dealer_license", "Dealer license number", 80, "text"),
    ("admin_name", "Dealership portal administrator", 120, "text"),
    ("admin_email", "Portal administrator email", 254, "email"),
    ("lead_email", "Lead inbox for the agreement", 254, "email"),
    ("billing_email", "Billing email", 254, "email"),
    ("dealer_notice_email", "Dealership notice email", 254, "email"),
    ("listing_type", "Vehicle inventory type", 12, "listing"),
    ("feed_source", "Inventory source", 140, "text"),
)
INITIAL_DEFAULTS = {"services": "Vehicle listings and buyer inquiries",
                    "wesell_notice_email": "dealerships@gowesell.com"}
TITLE = "Dealership Marketplace Agreement"

def init_profiles(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_defaults (
            id INTEGER PRIMARY KEY CHECK (id=1), fields_json TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_dealer_profiles (
            dealer_id INTEGER PRIMARY KEY REFERENCES dealers(id) ON DELETE CASCADE,
            fields_json TEXT NOT NULL
        )
    """)


def values(conn, dealer_id=None):
    if dealer_id is None:
        row = conn.execute("SELECT fields_json FROM wesell_agreement_defaults WHERE id=1").fetchone()
    else:
        row = conn.execute("SELECT fields_json FROM wesell_agreement_dealer_profiles WHERE dealer_id=?",
                           (dealer_id,)).fetchone()
    return json.loads(row["fields_json"]) if row else {}


def nonblank(items):
    return {key: value for key, value in items.items() if value}


def first(row, *keys):
    return next((str(row[key]).strip() for key in keys if row.get(key) and str(row[key]).strip()), "")


def company_values(conn):
    return {**INITIAL_DEFAULTS, **nonblank(values(conn))}


def dealership_values(conn, dealer, use_saved_profile=True):
    dealer_id = dealer["id"]
    account = conn.execute("""
        SELECT u.name, u.email FROM users u
        LEFT JOIN wesell_dealer_staff s ON s.user_id=u.id
        WHERE u.dealer_id=? AND u.role='dealer' AND s.user_id IS NULL
        ORDER BY CASE WHEN LOWER(u.email)=LOWER(?) THEN 0 ELSE 1 END, u.id LIMIT 1
    """, (dealer_id, first(dealer, "email"))).fetchone()
    lead = conn.execute("SELECT lead_email FROM wesell_dealer_settings WHERE dealer_id=?", (dealer_id,)).fetchone()
    office = first(dealer, "email", "contact_email")
    street = first(dealer, "address", "business_address", "street_address")
    full_address = " ".join(dict.fromkeys(part for part in (
        street, first(dealer, "city"), first(dealer, "state"), first(dealer, "zip_code", "postal_code"),
    ) if part)) if street else ""
    stored = {
        "dealer_legal_name": first(dealer, "legal_business_name", "legal_name", "registered_business_name"),
        "dealer_trade_name": first(dealer, "name"),
        "dealer_address": full_address,
        "dealer_license": first(dealer, "dealer_license_number", "license_number", "dealer_license"),
        "admin_name": account["name"] if account else first(dealer, "contact_name"),
        "admin_email": (account["email"] if account else office),
        "lead_email": first(dict(lead), "lead_email") if lead else first(dealer, "lead_email"),
        "billing_email": first(dealer, "billing_email") or office,
        "dealer_notice_email": first(dealer, "notice_email", "dealer_notice_email") or office,
        "listing_type": first(dealer, "inventory_type", "listing_type").title(),
        "feed_source": first(dealer, "inventory_provider", "feed_source", "inventory_source"),
    }
    if stored["listing_type"] not in {"New", "Used", "Both"}:
        stored["listing_type"] = ""
    profile = nonblank(values(conn, dealer_id)) if use_saved_profile else {}
    # A live lead delivery setting takes precedence over the contract-only profile.
    lead_email = stored["lead_email"]
    stored.update(profile)
    if lead_email:
        stored["lead_email"] = lead_email
    return nonblank(stored)


def draft_fields(conn, dealer, draft_id, revision, previous, changes=None):
    company = company_values(conn)
    previous_terms = {key: value for key, value in previous.items() if key in DEAL_FIELDS}
    grandfathered = previous if not previous.get("_autofill") else previous_terms
    dealer_profile = dealership_values(conn, dealer)
    limit = previous.get("inventory_limit") or company.get("inventory_limit", "")
    fields = {**grandfathered, **company, **dealer_profile, **previous_terms, **(changes or {}), "_autofill": True}
    if changes is None:
        fields["inventory_limit"] = limit
    fields["title"] = TITLE
    fields["order_reference"] = f"WS-{draft_id.upper()} / v{revision}" if draft_id else ""
    # Existing custom terms are retained on their original drafts.
    fields["special_terms"] = previous.get("special_terms", "")
    return fields


def profile_form(specification):
    result = {}
    for key, label, maximum, kind in specification:
        value = request.form.get(key, "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if kind != "textarea":
            value = " ".join(value.split())
        if len(value) > maximum or any(ord(char) < 32 and char != "\n" for char in value):
            raise ValueError(f"Enter a valid {label.lower()} up to {maximum} characters.")
        if value and kind == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError(f"Enter a valid {label.lower()}.")
        if value and kind == "number" and not re.fullmatch(r"[1-9][0-9]*", value):
            raise ValueError(f"Enter a positive whole number for {label.lower()}.")
        if value and kind == "listing" and value not in {"New", "Used", "Both"}:
            raise ValueError("Select New, Used, or Both.")
        result[key] = value
    return result


def register_profiles(app, owner_portal, db, dealer_required, current_dealership, owner_required,
                      owner_csrf, verify_owner_csrf, private):
    def page(specification, fields, token, back, heading, description, error=""):
        return private(render_template("wesell/agreement_profile.html", specification=specification,
                                       fields=fields, token=token, back=back, heading=heading,
                                       description=description, error=error))

    @owner_portal.route("/agreements/settings", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_defaults():
        conn = db()
        fields = company_values(conn)
        error = ""
        if request.method == "POST":
            verify_owner_csrf()
            try:
                fields = profile_form(COMPANY_FIELDS)
            except ValueError as exc:
                error = str(exc)
                fields = {key: request.form.get(key, "") for key, *_ in COMPANY_FIELDS}
            if not error:
                conn.execute("""
                    INSERT INTO wesell_agreement_defaults (id, fields_json) VALUES (1, ?)
                    ON CONFLICT (id) DO UPDATE SET fields_json=excluded.fields_json
                """, (json.dumps(fields),))
                conn.commit()
                flash("WE-SELL agreement defaults saved.")
                return redirect(url_for("owner_portal.wesell_agreement_defaults"), code=303)
        return page(COMPANY_FIELDS, fields, owner_csrf(), url_for("owner_portal.wesell_agreements_index"),
                    "WE-SELL agreement defaults", "Save WE-SELL’s verified legal details and the standard settings used for agreements.", error)

    def dealer_profile_page(dealer_id, owner):
        conn = db()
        dealer = conn.execute("SELECT * FROM dealers WHERE id=?", (dealer_id,)).fetchone()
        if not dealer:
            abort(404)
        dealer = dict(dealer)
        fields = dealership_values(conn, dealer)
        back = (url_for("owner_portal.wesell_agreements_index", dealer=dealer_id) if owner
                else url_for("wesell_dealer_agreements"))
        error = ""
        if request.method == "POST":
            if owner:
                verify_owner_csrf()
            elif not session.get("csrf") or not compare_digest(session["csrf"].encode(), request.form.get("csrf", "").encode()):
                abort(400, "Invalid form token.")
            try:
                submitted = profile_form(DEALER_FIELDS)
            except ValueError as exc:
                error = str(exc)
                fields = {key: request.form.get(key, "") for key, *_ in DEALER_FIELDS}
            if not error:
                source = dealership_values(conn, dealer, use_saved_profile=False)
                overrides = {key: value for key, value in nonblank(submitted).items() if source.get(key) != value}
                conn.execute("""
                    INSERT INTO wesell_agreement_dealer_profiles (dealer_id, fields_json) VALUES (?, ?)
                    ON CONFLICT (dealer_id) DO UPDATE SET fields_json=excluded.fields_json
                """, (dealer_id, json.dumps(overrides)))
                conn.commit()
                flash("Dealership agreement profile saved.")
                return redirect(request.path, code=303)
        if not owner and not session.get("csrf"):
            session["csrf"] = token_urlsafe(32)
        return page(DEALER_FIELDS, fields, owner_csrf() if owner else session["csrf"], back,
                    dealer["name"] + " agreement profile",
                    "WE-SELL uses this profile for agreement details. Billing and notice emails default to the dealership business email when available. Changes to this profile do not change where live leads are delivered.", error)

    @owner_portal.route("/agreements/profile/<int:dealer_id>", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_dealer_profile(dealer_id):
        if not 1 <= dealer_id <= 2_147_483_647:
            abort(404)
        return dealer_profile_page(dealer_id, True)

    @app.route("/dealer/agreements/profile", methods=["GET", "POST"])
    @dealer_required
    def wesell_dealer_agreement_profile():
        return dealer_profile_page(current_dealership()["id"], False)
