"""Rental partner agreement editing, DocuSign routing, and delivery."""
import base64
from datetime import date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from hashlib import sha256
from html import escape
from io import BytesIO
import json
import os
import re
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, make_response, redirect, render_template, request, send_file, url_for

import wesell_agreement_docusign as signing
from rental_portal import RENTAL_SUPPORT_EMAIL
from wesell_agreement_delivery import email_address, send_smtp

TABLE = "wesell_rental_agreements"
STATUS = {
    "draft": "Draft", "sending": "Send needs confirmation",
    "sent": "Awaiting rental company signature", "partner_signed": "Awaiting WE-SELL signature",
    "completed": "Signed by both parties", "declined": "Declined", "voided": "Voided",
}
FIELDS = (
    ("operator", "WE-SELL legal entity", 200), ("operator_contact", "WE-SELL address and notice email", 500),
    ("partner", "Rental company legal name and DBA", 240), ("partner_contact", "Rental company address and notice email", 500),
    ("effective_date", "Effective date (or date of last signature)", 80),
    ("locations", "Approved pickup and return locations", 1500), ("booking", "Booking method and referral URL, if applicable", 1600),
    ("commission", "Commission percentage", 10), ("payment_days", "Days to pay an undisputed statement", 4),
    ("dispute_days", "Days to dispute a statement", 4), ("insurance", "Required insurance, limits, and evidence", 1600),
    ("notice_days", "Days of notice for termination without cause", 4),
    ("operations", "Operational and urgent support contacts", 1000),
    ("partner_signer", "Rental company signer's name and title", 200), ("partner_email", "Rental company signing and delivery email", 254),
    ("owner_signer", "WE-SELL signer's name and title", 200), ("owner_email", "WE-SELL signing email", 254),
)
SUMMARY = "id, company_id, status, details, envelope_id, created_at, delivery_at"
DEFAULT_TERMS = 'This agreement is between the legal operator identified in Schedule A, doing business as WE-SELL (“WE-SELL”), and the rental company identified in Schedule A (“Partner”). It takes effect on the date in Schedule A or, if left blank, on the date of the last signature. Each party shall complete Schedule A before enabling listings.\n\n1. Marketplace services and booking methods\n\nWE-SELL provides a nonexclusive marketplace to display Partner offers and route customers to Partner. Partner may list elsewhere. WE-SELL does not guarantee listing position, traffic, or bookings. Partner authorizes WE-SELL to display and reasonably format Partner’s authorized business name, logo, photos, and listing information to operate and promote Partner’s offers during the term. Partner retains ownership and warrants it has the rights needed to provide that content.\n\nReferral is the default. WE-SELL directs the customer to Partner’s booking site, where Partner handles the booking and sends the confirmation. If Schedule A enables WE-SELL reservations, WE-SELL transmits requests and may communicate Partner’s confirmation. Pending requests do not reserve a vehicle. Partner must keep availability current, promptly accept or decline requests, and prevent duplicate bookings.\n\nPartner is the rental provider and contracts directly with the renter in either booking method. Partner verifies renter eligibility, signs its own rental agreement with the renter, supplies the vehicle, collects renter payments and deposits, handles refunds and chargebacks, and provides pickup, return, roadside, and claims support. WE-SELL handles its own platform support and routes rental issues to Partner. Any arrangement for WE-SELL to collect rental payments requires a separate signed addendum.\n\n2. Listings, prices, and confirmed rentals\n\nPartner shall keep locations, hours, rates, availability, vehicle classes, fuel source, mileage and geographic limits, renter eligibility, accepted payment methods, deposit requirements, and cancellation, refund, and no-show rules accurate. It shall send required taxes and fees and identify mandatory charges and optional items. Each party shall make the price, mileage, and fuel disclosures required for its role. Where California Civil Code § 1939.19 applies, provide the full rental estimate, including mandatory charges and government taxes and fees, when the customer provides dates, location, and vehicle type or class.\n\nPartner shall honor confirmed rates and disclosed conditions. Category listings must identify examples as “or similar.” Partner shall supply the confirmed category or, with the customer’s consent, an equivalent or higher category at no extra rental charge when the confirmed category is unavailable. If Partner cannot fulfill the booking, it shall promptly notify the customer and WE-SELL, stop further bookings for the affected inventory, and issue any refund it owes. Free cancellation and pay at pickup may be displayed only for offers carrying those terms and their disclosed conditions.\n\n3. Booking attribution and commission\n\nAn attributed booking is a rental tied to a WE-SELL reservation or referral ID or to another traceable record accepted by both parties that shows the customer booked through WE-SELL or its tracked referral. The same rental is counted once. Partner shall preserve attribution through booking changes and shall not knowingly divert or relabel a referred booking to avoid commission.\n\nCommission equals the rate in Schedule A multiplied by the base rental charges actually collected and retained for an attributed rental after the customer takes possession and returns the vehicle. Apply discounts and refunds that reduce those base charges. Exclude government taxes and fees, separate mandatory fees, deposits, mileage and fuel charges, optional extras and protection products, damage, tolls, fines, and cancellation or no-show charges. Cancelled, declined, test, duplicate, unfulfilled, and no-show reservations earn zero commission. A chargeback or refund affecting previously invoiced base charges is adjusted on the next statement or the final reconciliation.\n\nPartner shall record booking status and eligible charges in the portal or through the agreed integration and correct inaccurate records promptly. WE-SELL shall issue monthly statements with booking IDs, eligible charges, commission, and adjustments. Partner shall pay undisputed amounts on the schedule in Schedule A and identify disputed entries and the reason in writing by the dispute deadline. The parties shall reconcile disputes in good faith and promptly settle any resulting balance. Each party shall retain records as required by law and share relevant booking records to resolve discrepancies, with unrelated personal data removed.\n\n4. Fleet, permits, insurance, and incidents\n\nPartner shall maintain authority to rent each listed vehicle, all required registrations, licenses, and location permits, and insurance that covers its rental operations, fleet, and authorized drivers as required by applicable law and Schedule A. Before activation and at renewal, Partner shall provide evidence of coverage and required credentials and cooperate with verification. Partner shall promptly report lapses, restrictions, or material changes and immediately withdraw affected vehicles or locations until eligibility is restored.\n\nPartner shall maintain safe, roadworthy vehicles, perform required inspections and maintenance, and withhold vehicles subject to an unresolved safety issue or a recall that bars rental. Partner shall handle emergency response, renter assistance, and insurer reporting, and promptly notify WE-SELL of serious incidents or affected bookings.\n\n5. Customer information and confidentiality\n\nEach party shall protect nonpublic business information and handle customer information in accordance with applicable law and its disclosed privacy practices. Partner may use WE-SELL booking data to quote, fulfill, support, reconcile, or comply with legal duties for the booking. Separate marketing requires an independent lawful basis and any required consent. Each party shall limit access, protect credentials, and retain data only as needed for authorized purposes or legal duties. Partner shall collect payment card and driver’s license details through its approved channels and keep them out of WE-SELL notes, messages, and reconciliation files.\n\nEach party shall promptly notify the other of an actual or reasonably suspected incident affecting shared customer information and cooperate on containment and legally required notices. If the parties’ actual data practices require a separate data agreement, they shall execute it before enabling the affected data exchange.\n\n6. Term, suspension, and termination\n\nThis agreement continues until either party terminates it on the written notice period in Schedule A. Either party may terminate for a material breach that remains uncured for 15 days after written notice. WE-SELL may immediately pause affected listings, bookings, or access where reasonably necessary for safety, expired or missing credentials or insurance, suspected fraud, a security incident, or a legal requirement. WE-SELL shall notify Partner as soon as reasonably practicable and explain the conditions for reinstatement where appropriate.\n\nAt termination, WE-SELL will stop accepting new bookings for Partner. Partner shall honor existing confirmations where lawful and safe. For a booking that cannot be fulfilled lawfully and safely, the parties shall coordinate prompt customer notice and Partner shall handle any required refund. Accrued and later-earned commissions on attributed bookings made before termination remain subject to Section 3. Reconciliation, confidentiality, data protection, claims, and dispute provisions survive as needed to give them effect.\n\n7. Third-party claims and liability\n\nTo the extent permitted by law, Partner shall defend and indemnify WE-SELL against third-party claims and reasonable defense costs to the extent arising from Partner’s rental operations, vehicles, personnel, booking fulfillment, or breach of this agreement. WE-SELL shall defend and indemnify Partner against third-party claims and reasonable defense costs to the extent arising from WE-SELL’s own material breach, negligence, or violation of law in operating the marketplace. Neither party is responsible under this section to the extent a claim was caused by the other party’s acts or omissions.\n\nThe party seeking indemnity shall give prompt notice and reasonable cooperation. A delay excuses performance only to the extent it causes material prejudice. The indemnifying party may control the defense with qualified counsel and must obtain written consent before settling on terms that impose an admission, payment, or ongoing obligation on the protected party. Nothing in this agreement limits liability that applicable law prohibits the parties from limiting.\n\n8. Notices, governing law, and signatures\n\nCalifornia law governs, subject to applicable mandatory law. The parties shall first attempt in good faith to resolve business disputes through their designated contacts. Subject to applicable law, unresolved disputes may be brought in a court with jurisdiction in San Diego County, California. Either party may seek urgent relief without first attempting informal resolution.\n\nFormal notices shall be sent to the notice emails in Schedule A and are effective upon acknowledgment or documented delivery. The parties are independent contractors. This agreement creates no legal partnership, joint venture, employment, or general agency. Neither party may bind the other except as expressly authorized in a signed writing.\n\nThis agreement, its signed schedules, and addenda govern the commercial relationship. Amendments require mutual written assent identifying the changed terms and effective date. The parties consent to electronic signatures and counterparts and shall retain the signed agreement and Schedule A.'


# Suggested commercial terms for editable drafts.
SUGGESTED = {
    "payment_days": "30",
    "dispute_days": "15",
    "notice_days": "30",
    "insurance": "Maintain insurance covering rental operations, listed vehicles, and authorized drivers as required by applicable law. Provide current proof of coverage before activation and at renewal. Any additional minimum limits must be stated in this schedule.",
}


def join_contact(*values):
    return " / ".join(str(value).strip() for value in values if value and str(value).strip())


def referral_link(value):
    try:
        url = urlsplit(value)
        host = (url.hostname or "").rstrip(".").lower()
        if url.scheme == "https" and "." in host and not url.username and not url.password and not re.search(
            r"(?:^|\.)example\.(?:com|net|org)$|\.(?:example|test|invalid|localhost)$", host
        ):
            return value
    except ValueError:
        pass
    return ""


def draft_defaults(conn, company):
    shared_table = conn.execute("SELECT to_regclass('wesell_agreement_defaults') AS name").fetchone()
    profile = {}
    if shared_table and shared_table["name"]:
        from wesell_agreement_profiles import company_values

        profile = company_values(conn)

    cities = conn.execute("""
        SELECT DISTINCT TRIM(pickup_city) AS city FROM rental_vehicles
        WHERE company_id=? AND archived_at IS NULL AND status IN ('available','active')
          AND TRIM(pickup_city)<>''
        ORDER BY city
        LIMIT 20
    """, (company["id"],)).fetchall()
    address = company.get("business_address") or ""
    email = company.get("email") or ""
    phone = company.get("phone") or ""
    account_name = company["company_name"] or ""
    legal_name = company.get("legal_business_name") or ""
    partner_name = (f"{legal_name} (DBA {account_name})"
                    if legal_name and account_name and legal_name.casefold() != account_name.casefold()
                    else legal_name or account_name)
    owner_name = os.getenv("WESELL_DOCUSIGN_REVIEWER_NAME", "").strip()
    owner_email = os.getenv("WESELL_DOCUSIGN_REVIEWER_EMAIL", "").strip()
    operator_email = os.getenv("WESELL_RENTAL_NOTICE_EMAIL", "").strip() or profile.get("wesell_notice_email") or ""
    operator_address = os.getenv("WESELL_RENTAL_BUSINESS_ADDRESS", "").strip() or profile.get("wesell_address") or ""
    booking_url = (company.get("booking_url") or "").strip()
    booking = ("Partner-site referral " + booking_url if referral_link(booking_url)
               else "" if booking_url else "WE-SELL reservation requests")
    commission = company.get("commission_bps")
    defaults = dict.fromkeys((name for name, _, _ in FIELDS), "")
    defaults.update(SUGGESTED)
    defaults.update(
        terms=DEFAULT_TERMS,
        operator=os.getenv("WESELL_RENTAL_LEGAL_ENTITY", "").strip() or profile.get("wesell_entity") or "",
        operator_contact=join_contact(operator_address, operator_email),
        partner=partner_name, partner_contact=join_contact(address, email),
        locations="; ".join(dict.fromkeys(row["city"] for row in cities)),
        booking=booking, commission=f"{Decimal(commission) / 100:.2f}" if commission is not None else "",
        operations=" | ".join(part for part in (
            "WE-SELL Rental Support " + RENTAL_SUPPORT_EMAIL,
            "Rental company " + join_contact(email, phone) if email or phone else "",
        ) if part),
        partner_signer=company.get("contact_name") or "", partner_email=email,
        owner_signer=owner_name, owner_email=owner_email,
    )
    for name, _, limit in FIELDS:
        if len(defaults[name]) > limit:
            defaults[name] = ""
    return defaults


def effective_date_value(value):
    if not value:
        return ""
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Choose an effective date from the calendar or use the date of the final signature.")


def display_date(value):
    if not value:
        return "Date of last signature"
    try:
        parsed = date.fromisoformat(effective_date_value(value))
    except ValueError:
        return value
    return f"{parsed:%B} {parsed.day}, {parsed.year}"


def initialize():
    from rental_portal import db

    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS wesell_rental_agreements (
                id TEXT PRIMARY KEY,
                company_id INTEGER NOT NULL REFERENCES rental_companies(id),
                status TEXT NOT NULL DEFAULT 'draft',
                details TEXT NOT NULL,
                draft_pdf BYTEA,
                pdf_sha256 TEXT,
                envelope_id TEXT UNIQUE,
                first_attempt TIMESTAMPTZ,
                signed_pdf BYTEA,
                signed_sha256 TEXT,
                delivery_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS wesell_rental_agreements_company
            ON wesell_rental_agreements(company_id, created_at DESC)
        """)


def details_from_form():
    result = {name: request.form.get(name, "").strip() for name, _, _ in FIELDS}
    result["terms"] = request.form.get("terms", "").strip()
    for name, label, limit in (*FIELDS, ("terms", "Agreement terms", 25000)):
        value = result[name]
        if len(value) > limit or any(ord(c) < 32 and c not in "\n\r\t" for c in value):
            raise ValueError(f"Check the length and characters in {label}.")
        if name in {"partner_email", "owner_email"} and value:
            result[name] = str(email_address(value))
    result["effective_date"] = effective_date_value(result["effective_date"])
    result["_defaults_saved"] = True
    return result


def validate_send(data):
    for name, label, _ in FIELDS:
        if name != "effective_date" and not data.get(name):
            raise ValueError(f"Complete {label} before sending.")
    effective_date_value(data.get("effective_date", ""))
    booking = data["booking"]
    links = re.findall(r"https?://[^\s,;]+", booking, re.IGNORECASE)
    if any(not referral_link(link) for link in links) or (
        re.search(r"referral|partner.site|external", booking, re.IGNORECASE) and not links
    ):
        raise ValueError("Use a real HTTPS booking URL for a partner referral, or choose WE-SELL reservations.")
    if not data.get("terms"):
        raise ValueError("Enter the agreement terms before sending.")
    if email_address(data["partner_email"]).addr_spec.casefold() == email_address(data["owner_email"]).addr_spec.casefold():
        raise ValueError("Use a different email address for each signer.")
    if not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,2})?", data["commission"]):
        raise ValueError("Enter a commission percentage with up to two decimal places.")
    if not Decimal(data["commission"]) <= 100:
        raise ValueError("Commission must be between 0 and 100 percent.")
    for name in ("payment_days", "dispute_days", "notice_days"):
        if not re.fullmatch(r"[0-9]{1,4}", data[name]) or int(data[name]) < 1:
            raise ValueError("Payment, dispute, and notice deadlines must be positive whole numbers.")


def pdf_for(data, identifier, draft):
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

    dst = BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(dst, pagesize=letter, title="WE-SELL Rental Marketplace Partner Agreement")
    blocks = [Paragraph("Rental Marketplace Partner Agreement", styles["Title"])]
    for part in re.split(r"\n\s*\n", data["terms"]):
        if part.strip():
            style = styles["Heading2"] if re.match(r"^[1-8]\. [^\n]+$", part) else styles["BodyText"]
            blocks.append(Paragraph(escape(part).replace("\n", "<br/>"), style))
    blocks.append(Paragraph("Schedule A. Partner and commercial terms", styles["Heading2"]))
    for name, label, _ in FIELDS[:-4]:
        value = display_date(data.get(name, "")) if name == "effective_date" else data.get(name) or "____________"
        blocks.append(Paragraph(f"<b>{label}</b> {escape(value).replace(chr(10), '<br/>')}", styles["BodyText"]))
    blocks.append(PageBreak())
    blocks.append(Paragraph("Authorized signatures", styles["Heading1"]))

    def decorate(canvas, pdf):
        canvas.setFont("Helvetica", 9)
        canvas.drawString(54, 753, "DRAFT FOR REVIEW" if draft else "WE-SELL / RENTAL MARKETPLACE PARTNER AGREEMENT")
        canvas.drawRightString(558, 753, f"{identifier[:12]}  /  {pdf.page}")

    document.build(blocks, onFirstPage=decorate, onLaterPages=decorate)
    return dst.getvalue()


def envelope_for(pdf, data, identifier):
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen.canvas import Canvas

    reader = PdfReader(BytesIO(pdf))
    page = str(len(reader.pages))
    overlay = BytesIO()
    canvas = Canvas(overlay, pagesize=letter)
    canvas.setFont("Helvetica", 10)
    canvas.drawString(78, 672, "The authorized representatives sign this agreement and Schedule A.")
    signers = []
    for recipient_id, y, caption, stem in (
        ("1", 220, "Rental company authorized representative", "partner"),
        ("2", 375, "WE-SELL authorized representative", "owner"),
    ):
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(78, 792 - y + 25, caption)
        canvas.setFont("Helvetica", 10)
        canvas.drawString(365, 792 - y + 25, "Date signed")
        canvas.drawString(78, 792 - y + 9, data[f"{stem}_signer"][:85])
        tab = {"documentId": "1", "pageNumber": page, "yPosition": str(y)}
        signers.append({
            "name": data[f"{stem}_signer"], "email": data[f"{stem}_email"],
            "recipientId": recipient_id, "routingOrder": recipient_id,
            "tabs": {"signHereTabs": [{**tab, "xPosition": "78"}],
                     "dateSignedTabs": [{**tab, "xPosition": "365"}]},
        })
    canvas.save()
    overlay.seek(0)
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    writer.pages[-1].merge_page(PdfReader(overlay).pages[0])
    final = BytesIO()
    writer.write(final)
    payload = {
        "status": "sent", "transactionId": identifier,
        "emailSubject": "Review and sign your WE-SELL rental marketplace agreement",
        "emailBlurb": "Please review the agreement and Schedule A, then sign on behalf of your rental company.",
        "documents": [{"documentId": "1", "name": "WE-SELL Rental Marketplace Partner Agreement",
                       "fileExtension": "pdf", "documentBase64": base64.b64encode(final.getvalue()).decode()}],
        "recipients": {"signers": signers},
    }
    brand = os.getenv("WESELL_DOCUSIGN_BRAND_ID", "").strip()
    if brand:
        payload["brandId"] = brand
    return payload, final.getvalue()


def read(conn, identifier, company_id=None, fields=SUMMARY):
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        abort(404)
    if company_id is None:
        row = conn.execute(f"SELECT {fields} FROM {TABLE} WHERE id=?", (identifier,)).fetchone()
    else:
        row = conn.execute(f"SELECT {fields} FROM {TABLE} WHERE id=? AND company_id=? AND envelope_id IS NOT NULL",
                           (identifier, company_id)).fetchone()
    if row is None:
        abort(404)
    return row


def begin_send(db, identifier, revision):
    if not signing.enabled():
        raise ValueError("Enable the existing WE-SELL DocuSign integration before sending.")
    signing.setting("CONNECT_SECRET")
    # A separate transaction holds the lock across durable staging and API calls.
    with db() as guard:
        locked = guard.execute("SELECT pg_try_advisory_xact_lock(hashtext(?), hashtext(?)) AS acquired",
                               (TABLE, identifier)).fetchone()
        if not locked["acquired"]:
            raise ValueError("This agreement is already being sent.")
        with db() as conn:
            row = read(conn, identifier, fields=SUMMARY + ", first_attempt, draft_pdf, pdf_sha256")
            if row["status"] not in {"draft", "sending"}:
                raise ValueError("This agreement has already been sent.")
            if row["status"] == "draft" and revision != sha256(row["details"].encode()).hexdigest():
                raise ValueError("The draft changed. Refresh and review it before sending.")
            data = json.loads(row["details"])
            validate_send(data)
            first = row["first_attempt"]
            if first and signing.utcnow() - first > timedelta(days=6):
                raise ValueError("Confirm the envelope in DocuSign before attempting another send.")
            pdf = pdf_for(data, identifier, draft=False)
            payload, exact_pdf = envelope_for(pdf, data, identifier)
            if first and sha256(bytes(row["draft_pdf"])).hexdigest() != row["pdf_sha256"]:
                raise ValueError("The frozen agreement failed its integrity check.")
            if first:
                payload["documents"][0]["documentBase64"] = base64.b64encode(bytes(row["draft_pdf"])).decode()
            else:
                updated = conn.execute(f"""UPDATE {TABLE} SET status='sending', draft_pdf=?, pdf_sha256=?,
                    first_attempt=? WHERE id=? AND status='draft' AND details=? RETURNING id""",
                    (exact_pdf, sha256(exact_pdf).hexdigest(), signing.utcnow(), identifier, row["details"])).fetchone()
                if not updated:
                    raise ValueError("The draft changed. Refresh and review it before sending.")
        client = signing.Docusign()
        envelope = client.find(identifier) if first else None
        if not envelope:
            envelope = client.create(payload)
        with db() as conn:
            conn.execute(f"UPDATE {TABLE} SET status='sent', envelope_id=? WHERE id=? AND status='sending'",
                         (envelope, identifier))


def synchronize(db, identifier, envelope):
    client = signing.Docusign()
    overall = client.status(envelope)
    if overall == "completed":
        signed_pdf = client.completed(envelope)
        with db() as conn:
            conn.execute(f"""UPDATE {TABLE} SET status='completed', signed_pdf=?, signed_sha256=?
                WHERE id=? AND envelope_id=? AND status<>'completed'""",
                (signed_pdf, sha256(signed_pdf).hexdigest(), identifier, envelope))
    elif overall in {"declined", "voided"}:
        with db() as conn:
            conn.execute(f"UPDATE {TABLE} SET status=? WHERE id=? AND envelope_id=? AND status IN ('sent','partner_signed')",
                         (overall, identifier, envelope))
        return
    elif any(str(person["recipientId"]) == "1" and person["status"] == "completed"
             for person in client.recipients(envelope)):
        with db() as conn:
            conn.execute(f"UPDATE {TABLE} SET status='partner_signed' WHERE id=? AND status='sent'", (identifier,))
    if overall == "completed":
        deliver(db, identifier)


def deliver(db, identifier):
    with db() as conn:
        row = conn.execute(f"""SELECT details, signed_pdf, signed_sha256 FROM {TABLE}
            WHERE id=? AND status='completed' AND delivery_at IS NULL FOR UPDATE""", (identifier,)).fetchone()
        if not row:
            return
        pdf = bytes(row["signed_pdf"])
        if sha256(pdf).hexdigest() != row["signed_sha256"]:
            raise ValueError("The completed PDF failed its integrity check.")
        data = json.loads(row["details"])
        recipient = email_address(data["partner_email"])
        msg = EmailMessage()
        msg["To"] = str(recipient)
        msg["Subject"] = "Your signed WE-SELL rental marketplace agreement"
        msg["Message-ID"] = f"<wesell-rental-{identifier}@gowesell.com>"
        msg["Reply-To"] = RENTAL_SUPPORT_EMAIL
        msg.set_content("Both parties have signed your WE-SELL Rental Marketplace Partner Agreement. The completed PDF is attached. A copy is also available under Agreements in the Rental Company Portal." + f"\n\nWE-SELL Rental Support\n{RENTAL_SUPPORT_EMAIL}")
        msg.add_attachment(pdf, maintype="application", subtype="pdf", filename="WE-SELL-Rental-Agreement-Signed.pdf")
        send_smtp(msg)
        conn.execute(f"UPDATE {TABLE} SET delivery_at=CURRENT_TIMESTAMP WHERE id=?", (identifier,))


def register(app, owner, rental):
    from rental_portal import current_company, db, rental_login_required
    from we_sell_admin_portal import csrf, owner_required, verify_csrf

    def private(response):
        response = make_response(response)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def page(**values):
        return private(render_template("wesell/rental_agreements.html", statuses=STATUS, fields=FIELDS, **values))

    def list_rows(conn, company_id, sent_only=False):
        scope = " AND envelope_id IS NOT NULL" if sent_only else ""
        return conn.execute(f"SELECT {SUMMARY} FROM {TABLE} WHERE company_id=?{scope} ORDER BY created_at DESC",
                            (company_id,)).fetchall()

    def file_response(row, pdf, signed):
        suffix = "Signed" if signed else "Draft"
        return private(send_file(BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                                 download_name=f"WE-SELL-Rental-Agreement-{row['id'][:12]}-{suffix}.pdf", max_age=0))

    def signed_bytes(row):
        pdf = row["signed_pdf"]
        if row["status"] != "completed" or not pdf:
            abort(404)
        if sha256(bytes(pdf)).hexdigest() != row["signed_sha256"]:
            abort(500)
        return bytes(pdf)

    @owner.route("/rental-agreements", methods=["GET", "POST"])
    @owner_required
    def rental_agreements():
        if request.method == "POST":
            verify_csrf()
        company_id = (request.form if request.method == "POST" else request.args).get("company", type=int)
        with db() as conn:
            companies = conn.execute("SELECT id, company_name FROM rental_companies ORDER BY company_name, id").fetchall()
            records = list_rows(conn, company_id) if company_id else ()
            if request.method == "POST":
                company = conn.execute("SELECT * FROM rental_companies WHERE id=?", (company_id,)).fetchone()
                if not company:
                    abort(404)
                identifier = uuid4().hex
                data = draft_defaults(conn, company)
                data["_defaults_saved"] = True
                conn.execute(f"INSERT INTO {TABLE} (id, company_id, details) VALUES (?, ?, ?)",
                             (identifier, company_id, json.dumps(data)))
                return redirect(url_for("owner_portal.rental_agreement_edit", identifier=identifier), code=303)
        return page(owner=True, companies=companies, company_id=company_id, records=records, token=csrf())

    @owner.route("/rental-agreements/<identifier>", methods=["GET", "POST"])
    @owner_required
    def rental_agreement_edit(identifier):
        if request.method == "POST":
            verify_csrf()
        with db() as conn:
            row = read(conn, identifier)
        data = json.loads(row["details"])
        def editor(values, error=None):
            legacy_date = ""
            if values.get("effective_date"):
                try:
                    values["effective_date"] = effective_date_value(values["effective_date"])
                except ValueError:
                    legacy_date = values["effective_date"]
            return page(owner=True, record=row, data=values, token=csrf(),
                        revision=sha256(row["details"].encode()).hexdigest(), error=error,
                        legacy_date=legacy_date, suggested=suggested,
                        today=datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat())

        suggested = False
        if request.method == "GET":
            if row["status"] == "draft" and not data.get("_defaults_saved"):
                with db() as conn:
                    company = conn.execute("SELECT * FROM rental_companies WHERE id=?", (row["company_id"],)).fetchone()
                    defaults = draft_defaults(conn, company)
                missing = {key: value for key, value in defaults.items() if value and not data.get(key)}
                data.update(missing)
                suggested = bool(missing)
            return editor(data)
        action = request.form.get("action")
        try:
            if action == "save":
                try:
                    data = details_from_form()
                except ValueError as error:
                    return editor(request.form.to_dict(), str(error)), 400
                with db() as conn:
                    changed = conn.execute(f"UPDATE {TABLE} SET details=? WHERE id=? AND status='draft' RETURNING id",
                                           (json.dumps(data), identifier)).fetchone()
                    if not changed:
                        raise ValueError("The agreement is locked for signing.")
                flash("Draft saved.", "success")
            elif action == "send":
                begin_send(db, identifier, request.form.get("revision"))
                flash("DocuSign sent the agreement to the rental company signer.", "success")
            elif action == "sync" and row["envelope_id"]:
                synchronize(db, identifier, row["envelope_id"])
                flash("DocuSign status refreshed.", "success")
            elif action == "deliver" and row["status"] == "completed":
                deliver(db, identifier)
                flash("Final PDF delivery checked.", "success")
            else:
                abort(400)
        except ValueError as error:
            flash(str(error), "error")
        except Exception as error:
            from werkzeug.exceptions import HTTPException
            if isinstance(error, HTTPException):
                raise
            current_app.logger.warning("Rental agreement action failed (%s).", type(error).__name__)
            flash("The action could not finish. Check the agreement status and try again.", "error")
        return redirect(url_for("owner_portal.rental_agreement_edit", identifier=identifier), code=303)

    @owner.get("/rental-agreements/<identifier>/pdf")
    @owner_required
    def rental_agreement_owner_pdf(identifier):
        with db() as conn:
            row = read(conn, identifier, fields=SUMMARY + ", signed_pdf, signed_sha256, draft_pdf, pdf_sha256")
        if row["status"] == "completed":
            return file_response(row, signed_bytes(row), True)
        if row["draft_pdf"]:
            pdf = bytes(row["draft_pdf"])
            if sha256(pdf).hexdigest() != row["pdf_sha256"]:
                abort(500)
        else:
            data = json.loads(row["details"])
            _, pdf = envelope_for(pdf_for(data, identifier, draft=True), data, identifier)
        return file_response(row, pdf, False)

    @rental.get("/agreements")
    @rental_login_required
    def rental_agreement_list():
        company_id = current_company()["id"]
        with db() as conn:
            records = list_rows(conn, company_id, sent_only=True)
        return page(owner=False, records=records)

    @rental.get("/agreements/<identifier>/pdf")
    @rental_login_required
    def rental_agreement_pdf(identifier):
        with db() as conn:
            row = read(conn, identifier, current_company()["id"], fields=SUMMARY + ", signed_pdf, signed_sha256")
        return file_response(row, signed_bytes(row), True)

    def receive(envelope):
        with db() as conn:
            row = conn.execute(f"SELECT id FROM {TABLE} WHERE envelope_id=?", (envelope,)).fetchone()
        if not row:
            return None
        try:
            synchronize(db, row["id"], envelope)
        except Exception as error:
            current_app.logger.warning("Rental agreement DocuSign sync failed (%s).", type(error).__name__)
            return "", 503
        return "", 204

    app.extensions["wesell_rental_agreement_connect"] = receive
