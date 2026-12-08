"""Owner-only drafting, PDF preview and publication for dealership agreements."""

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import re
from uuid import uuid4
from xml.sax.saxutils import escape

from flask import abort, flash, make_response, redirect, render_template, request, send_file, url_for

from wesell_agreement_profiles import (
    COMPANY_FIELDS, DEALER_FIELDS, DEAL_FIELDS, draft_fields, init_profiles, profile_form, register_profiles,
)
from wesell_agreement_delivery import deliver_after_commit, queue_delivery
# WESELL_AGREEMENT_FILLABLE_V1
# WESELL_AGREEMENT_REVIEW_EDIT_V1
# WESELL_AGREEMENT_EMBEDDED_V1
from wesell_agreement_fillable import MAX_UPLOAD, fillable_draft, read_edits
from wesell_agreement_widgets import AgreementWidget, FORM_FIELDS
# WESELL_AGREEMENT_WORD_V1
from wesell_agreement_signatures import with_signature_page
from wesell_agreement_word import check_word_pdf, init_word_schema, make_word, read_word_pdf
# WESELL_AGREEMENT_ONLINE_V1
from wesell_agreement_document import document_for, paragraphs, read_document

PLANS = {3: 1, 6: 1, 12: 2}
STANDARD_TERMS = [('1 Marketplace Services',
  ['WE-SELL will provide the listing and buyer inquiry services shown in the order form for '
   'the covered store. The agreement takes effect when both parties sign. The service start '
   'date in the order form controls activation and billing as specified there. Feed-based '
   'publication depends on receiving a usable feed and any required provider approval.',
   'WE-SELL may review, correct formatting, or remove listings that are inaccurate, unlawful, '
   'or inconsistent with this agreement. WE-SELL does not guarantee placement, lead volume, '
   'or vehicle sales. Dealer is responsible for its listings, pricing, availability, customer '
   'communications, and any sale or financing it arranges.']),
 ('2 Inventory and Feed Authorization',
  ['Dealer grants WE-SELL a nonexclusive license during the service term to receive, store, '
   'format, and display the covered store’s vehicle inventory, photos, prices, and listing '
   'information to operate the agreed marketplace services. Dealer confirms it has permission '
   'to supply that content and will correct inaccurate listings and promptly report vehicles '
   'that are sold, removed, or unavailable.',
   'If the order form identifies an inventory provider, Dealer authorizes WE-SELL to request '
   'and receive the covered store’s listing data from that provider for the agreed services. '
   'WE-SELL will use the provider’s approved connection process. The provider may require '
   'separate authorization or an agreement. The authorization covers listing data and '
   'excludes dealership credentials, customer records, credit applications, and payment data.',
   'Dealer may request that a feed be disconnected through the formal notice channel. WE-SELL '
   'will stop new imports and unpublish affected listings unless Dealer arranges another '
   'authorized source. Disconnecting a feed does not by itself cancel the order.']),
 ('3 Buyer Inquiries',
  ['WE-SELL will route inquiries associated with Dealer’s listings to its portal and send '
   'alerts to the configured lead inbox if email delivery is enabled. WE-SELL will include '
   'buyer contact information in alert emails when the buyer chooses to share it by that '
   'channel. Dealer will keep its inbox and portal access current and restrict access to '
   'authorized staff.',
   'Dealer may use inquiry information to respond to the buyer and handle the requested '
   'transaction. Dealer must protect it, follow the buyer’s contact preferences and '
   'applicable privacy and communications requirements, and obtain any separate permissions '
   'needed for unrelated marketing. Dealer must promptly notify WE-SELL of any unauthorized '
   'access involving inquiry information received through the service.']),
 ('4 Fees and Changes',
  ['Dealer will pay the fees and applicable taxes listed in the order form under its billing '
   'schedule. Any additional charge, package change, or increase requires both parties’ '
   'written agreement before taking effect. WE-SELL will ask Dealer to approve a revised '
   'order before charging it for a higher inventory limit.']),
 ('5 Term Renewal and Cancellation',
  ['The initial term starts on the service start date and ends on the date in the order form. '
   'The free period counts toward the initial term. During the paid portion, WE-SELL bills '
   'the recurring service fee monthly in advance. The promotion applies to the initial term '
   'only. If the order form selects monthly renewal, each renewal is billed at the stated '
   'monthly fee. Otherwise, service ends at the initial term end date unless the parties sign '
   'an extension.',
   'Either party may stop a renewal by giving written notice at least the number of calendar '
   'days stated in the order form before the applicable period ends. A late notice takes '
   'effect at the first later period end that meets that notice period. The initial term '
   'remains in effect through its end date unless the parties agree otherwise in writing or '
   'termination for breach applies.',
   'Either party may terminate for a material breach that the other party fails to cure '
   'within 15 calendar days after receiving written notice. WE-SELL may suspend affected '
   'access or listings sooner for a material security, fraud, or legal issue and will notify '
   'Dealer when practicable. At termination, WE-SELL will stop the covered service and remove '
   'public listings. Dealer remains responsible for amounts accrued through the effective end '
   'date. WE-SELL will refund prepaid fees for service after that date.']),
 ('6 Formal Notices',
  ['Send cancellation, nonrenewal, and breach notices to the other party’s notice email on '
   'the order form. The sender should keep a copy and delivery record. If delivery fails, the '
   'sender must resend the notice to a valid notice address. Each party must tell the other '
   'in writing when its notice address changes.']),
 ('7 Governing Law and Agreement Changes',
  ['California law governs this agreement. The parties will first try to resolve disputes by '
   'contacting each other directly. This agreement is the complete agreement for the selected '
   'services. Changes require written agreement by authorized representatives of both '
   'parties.']),
 ('8 Electronic Records and Signatures',
  ['Each signer confirms authority to bind the party named below. The parties may sign '
   'electronically after agreeing to use electronic records, or sign on paper by arrangement. '
   'WE-SELL will make the completed agreement available for each party to download and '
   'retain.'])]

FIELDS = (
    ("title", "Agreement title", 140, "text"),
    ("wesell_entity", "WE-SELL legal name and entity type", 160, "text"),
    ("wesell_address", "WE-SELL business address", 220, "text"),
    ("dealer_legal_name", "Dealership legal name and entity type", 160, "text"),
    ("dealer_trade_name", "Dealership trade name", 140, "text"),
    ("dealer_address", "Covered store address", 220, "text"),
    ("dealer_license", "Dealer license number", 80, "text"),
    ("order_reference", "Order reference and version", 100, "text"),
    ("admin_name", "Dealership portal administrator", 120, "text"),
    ("admin_email", "Portal administrator email", 254, "email"),
    ("lead_email", "Lead inbox", 254, "email"),
    ("billing_email", "Billing email", 254, "email"),
    ("dealer_notice_email", "Dealership notice email", 254, "email"),
    ("wesell_notice_email", "WE-SELL notice email", 254, "email"),
    ("listing_type", "Vehicle inventory type", 12, "listing"),
    ("inventory_limit", "Active listing limit", 6, "number"),
    ("feed_source", "Inventory source", 140, "text"),
    ("services", "Included services and approved add-ons", 800, "textarea"),
    ("term_months", "Initial contract term", 2, "term"),
    ("monthly_price", "Monthly service fee in USD", 12, "money"),
    ("start_date", "Service start date", 10, "date"),
    ("renewal", "At the end of the initial term", 12, "renewal"),
    ("notice_days", "Written notice in calendar days for monthly renewal", 3, "number"),
    ("special_terms", "Special terms", 1000, "textarea"),
)
FIELD_GROUPS = (
    ("Parties and order", FIELDS[:8]),
    ("Contacts", FIELDS[8:14]),
    ("Inventory and services", FIELDS[14:18]),
    ("Price dates and renewal", FIELDS[18:]),
)
OPTIONAL_FIELDS = {"dealer_trade_name", "special_terms", "notice_days", "lead_email"}
INLINE_FIELDS = {field[0]: field for field in COMPANY_FIELDS + DEALER_FIELDS if field[0] not in DEAL_FIELDS}
DRAFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_dealer_agreement_drafts (
    id TEXT PRIMARY KEY,
    dealer_id INTEGER NOT NULL REFERENCES dealers(id) ON DELETE RESTRICT,
    fields_json TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    updated_at TIMESTAMPTZ NOT NULL,
    agreement_id TEXT UNIQUE REFERENCES wesell_dealer_agreements(id) ON DELETE RESTRICT
)
"""

def init_draft_schema(conn):
    conn.execute(DRAFT_SCHEMA)
    init_profiles(conn)
    init_word_schema(conn)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS wesell_agreement_drafts_by_dealer
        ON wesell_dealer_agreement_drafts (dealer_id, updated_at DESC)
    """)


def list_drafts(conn, dealer_id):
    return [
        {**dict(row), "fields": json.loads(row["fields_json"])}
        for row in conn.execute("""
            SELECT id, fields_json, updated_at FROM wesell_dealer_agreement_drafts
            WHERE dealer_id=? AND agreement_id IS NULL ORDER BY updated_at DESC, id
        """, (dealer_id,)).fetchall()
    ]


def now():
    return datetime.now(timezone.utc)


def month_offset(start, offset):
    year, month = divmod(start.year * 12 + start.month - 1 + offset, 12)
    return date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


def input_fields():
    fields = {}
    for key, label, maximum, kind in FIELDS:
        if key not in DEAL_FIELDS:
            continue
        value = request.form.get(key, "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if kind != "textarea":
            value = " ".join(value.split())
        if len(value) > maximum or any(ord(char) < 32 and char != "\n" for char in value):
            abort(400, description=f"{label} must fit within {maximum} characters.")
        fields[key] = value
    return fields


def terms_from(fields):
    missing = [label for key, label, _, _ in FIELDS if key not in OPTIONAL_FIELDS and not fields.get(key)]
    if missing:
        raise ValueError("Complete these fields before previewing: " + ", ".join(missing) + ".")
    for key, label, _, kind in FIELDS:
        if kind == "email" and fields.get(key) and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", fields[key]):
            raise ValueError(f"Enter a valid {label.lower()}.")
    if fields["listing_type"] not in {"New", "Used", "Both"}:
        raise ValueError("Choose New, Used, or Both for vehicle inventory.")
    if not re.fullmatch(r"[1-9][0-9]{0,5}", fields["inventory_limit"]):
        raise ValueError("Enter a positive active listing limit.")
    if fields["term_months"] not in {"3", "6", "12"}:
        raise ValueError("Choose a 3, 6, or 12-month initial term.")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?", fields["monthly_price"]):
        raise ValueError("Enter the monthly fee as a USD amount, for example 125.00.")
    if fields["renewal"] not in {"expires", "monthly"}:
        raise ValueError("Choose whether the contract expires or renews monthly.")
    if fields["renewal"] == "monthly" and not re.fullmatch(r"[1-9][0-9]{0,2}", fields.get("notice_days", "")):
        raise ValueError("Enter the written notice period for monthly renewal.")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["start_date"]):
        raise ValueError("Enter a valid service start date.")
    try:
        start = date.fromisoformat(fields["start_date"])
        months = int(fields["term_months"])
        free = PLANS[months]
        first_paid = month_offset(start, free)
        ends = month_offset(start, months) - timedelta(days=1)
    except (OverflowError, ValueError):
        raise ValueError("Enter a valid service start date.") from None
    fee = Decimal(fields["monthly_price"])
    fmt = lambda day: day.strftime("%B %d, %Y").replace(" 0", " ")
    renewal = "Expires at the end of the initial term"
    if fields["renewal"] == "monthly":
        renewal = f"Renews monthly at ${fee:,.2f} with {fields['notice_days']} calendar days’ written notice"
    return {
        "months": months, "free": free, "paid": months - free,
        "monthly": f"${fee:,.2f}", "total": f"${fee * (months - free):,.2f}",
        "start": fmt(start), "end": fmt(ends), "first_paid": fmt(first_paid), "renewal": renewal,
    }


def order_rows(fields, terms):
    free_period = "First month" if terms["free"] == 1 else "First two months"
    return [
        ("WE-SELL contracting entity", fields["wesell_entity"] + "\n" + fields["wesell_address"]),
        ("Dealership and covered store", "\n".join(filter(None, (
            fields["dealer_legal_name"], fields["dealer_trade_name"],
            fields["dealer_address"], "Dealer license " + fields["dealer_license"],
        )))),
        ("Order reference and version", fields["order_reference"]),
        ("Portal access and lead delivery", fields["admin_name"] + " · " + fields["admin_email"] + "\nLead inbox " + (fields.get("lead_email") or "Not configured")),
        ("Billing and formal notices", "Billing " + fields["billing_email"] + "\nDealer notices " + fields["dealer_notice_email"] + "\nWE-SELL notices " + fields["wesell_notice_email"]),
        ("Included services", fields["services"]),
        ("Inventory and feed", f"{fields['listing_type']} · Limit {fields['inventory_limit']}\nSource {fields['feed_source']}"),
        ("Initial term", f"{terms['months']} months · {terms['start']} through {terms['end']}"),
        ("Promotional period", f"{free_period} free. The first paid period starts {terms['first_paid']}."),
        ("Paid service fees", f"{terms['monthly']} per paid month · {terms['paid']} paid months\n{terms['total']} total initial recurring fees before applicable taxes"),
        ("Renewal and cancellation", terms["renewal"]),
        ("Special terms", fields["special_terms"] or "None"),
    ]


def make_pdf(fields, terms, interactive=False):
    from pathlib import Path
    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font_dir = Path(reportlab.__file__).resolve().parent / "fonts"
    for name, filename in (("AgreementSans", "Vera.ttf"), ("AgreementBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(font_dir / filename)))
    # Surface unsupported characters before sending so the document can never silently drop them.
    regular = pdfmetrics.getFont("AgreementSans").face.charToGlyph
    bold = pdfmetrics.getFont("AgreementBold").face.charToGlyph
    for key, label, _, _ in FIELDS:
        if any(ord(char) not in regular or ord(char) not in bold for char in fields.get(key, "") if char != "\n"):
            raise ValueError(f"{label} contains a character the PDF font cannot display. Revise the field and preview again.")

    content = document_for(fields, terms, order_rows, STANDARD_TERMS)
    text_values = [content["title"], content["subtitle"], content["order_heading"], content["intro"]]
    text_values.extend(value for row in content["rows"] for value in row)
    text_values.extend(section[key] for section in content["sections"] for key in ("title", "body"))
    if any(ord(char) not in regular or ord(char) not in bold
           for value in text_values for char in value if char != "\n"):
        raise ValueError("The agreement contains a character the PDF font cannot display.")

    navy = colors.HexColor("#142c49")
    ink = colors.HexColor("#202832")
    gray = colors.HexColor("#e1e7ef")
    styles = {
        "brand": ParagraphStyle("brand", fontName="AgreementBold", fontSize=10, leading=14, textColor=navy, spaceAfter=6),
        "title": ParagraphStyle("title", fontName="AgreementBold", fontSize=23, leading=29, textColor=navy, spaceAfter=7),
        "subtitle": ParagraphStyle("sub", fontName="AgreementSans", fontSize=10, leading=14, textColor=ink, spaceAfter=11),
        "heading": ParagraphStyle("heading", fontName="AgreementBold", fontSize=11, leading=15, textColor=navy, spaceBefore=7, spaceAfter=4, keepWithNext=True),
        "body": ParagraphStyle("body", fontName="AgreementSans", fontSize=9.25, leading=13.2, textColor=ink, spaceAfter=5),
        "cell": ParagraphStyle("cell", fontName="AgreementSans", fontSize=8.7, leading=12, textColor=ink),
        "label": ParagraphStyle("label", fontName="AgreementBold", fontSize=8.7, leading=12, textColor=navy),
    }

    def p(value, style):
        return Paragraph(escape(value).replace("\n", "<br/>"), styles[style])

    def footer(canvas, document):
        canvas.setFont("AgreementSans", 8)
        canvas.setFillColor(navy)
        canvas.drawString(52, 29, "WE-SELL Dealership Marketplace Agreement")
        canvas.drawRightString(560, 29, str(document.page))

    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=letter, leftMargin=52, rightMargin=52,
                                 topMargin=42, bottomMargin=47, invariant=1,
                                 title=content["title"], author="WE-SELL")
    rows = [[p(label, "label"), p(value, "cell")] for label, value in content["rows"]]
    if interactive:
        fields_to_edit = [
            [p(label, "label"), AgreementWidget(key, fields[key])]
            for key, (label, _, _) in FORM_FIELDS.items()
        ]
        rows = fields_to_edit + rows
    if rows:
        order_form = Table(rows, colWidths=(160, 335), hAlign="LEFT", splitInRow=1)
        order_form.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), .45, gray),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, colors.HexColor("#f4f7fb")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
    story = [
        p("WE-SELL", "brand"), p(content["title"], "title"),
        *([p(content["subtitle"], "subtitle")] if content["subtitle"] else []),
        *([p(content["order_heading"], "heading")] if content["order_heading"] else []),
        *([p("Edit the blue fields. Totals and dates below reflect the last saved version.", "body")] if interactive else []),
    ]
    if rows:
        story.extend([order_form, Spacer(1, 10)])
    story.extend(p(text, "body") for text in paragraphs(content["intro"]))
    for section in content["sections"]:
        if section["style"] == "part":
            story.append(PageBreak())
        if section["title"]:
            story.append(p(section["title"], "title" if section["style"] == "part" else "heading"))
        story.extend(p(text, "body") for text in paragraphs(section["body"]))
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return with_signature_page(output.getvalue())[0]


def register_editor(app, owner_portal, db, dealer_required, current_dealership,
                    owner_required, owner_csrf, verify_owner_csrf, private):
    register_profiles(app, owner_portal, db, dealer_required, current_dealership,
                      owner_required, owner_csrf, verify_owner_csrf, private)
    def fetch_dealer(dealer_id):
        if not 1 <= dealer_id <= 2_147_483_647:
            abort(404)
        row = db().execute("SELECT * FROM dealers WHERE id=?", (dealer_id,)).fetchone()
        if not row:
            abort(404)
        return dict(row)

    def draft_for(draft_id):
        if not re.fullmatch(r"[a-f0-9]{32}", draft_id):
            abort(404)
        row = db().execute(
            "SELECT * FROM wesell_dealer_agreement_drafts WHERE id=?", (draft_id,)
        ).fetchone()
        if not row:
            abort(404)
        return dict(row)

    def assemble(conn, dealer, draft_id, revision, previous, changes=None):
        fields = draft_fields(conn, dealer, draft_id, revision, previous, changes)
        inline = dict(previous.get("_inline_fields", {}))
        editable = {key for key in INLINE_FIELDS if not fields.get(key)}
        if changes is not None:
            specification = [INLINE_FIELDS[key] for key in sorted(editable) if key in request.form]
            inline.update(profile_form(specification))
        fields.update({key: inline[key] for key in editable if inline.get(key)})
        fields["_inline_fields"] = inline
        return fields, editable

    def edit_page(dealer, fields, draft=None, terms=None, error=None, pdf_digest=None,
                  editable=(), review_fields=None, word_pdf=None, document=None, document_error=None):
        manual_document = fields.get("_agreement_document")
        return private(render_template(
            "wesell/agreement_editor.html", dealer=dealer, fields=fields, groups=FIELD_GROUPS,
            draft=draft, terms=terms, error=error, token=owner_csrf(), plans=PLANS, pdf_digest=pdf_digest,
            deal_fields=DEAL_FIELDS, standard_terms=STANDARD_TERMS, optional_fields=OPTIONAL_FIELDS,
            inline_editable=editable, review_fields=fields if review_fields is None else review_fields,
            word_pdf=word_pdf, manual_document=manual_document, document_error=document_error,
            document=document or (document_for(fields, terms, order_rows, STANDARD_TERMS) if terms and not word_pdf else None),
        ))

    def inline_error(conn, dealer, draft_id, revision, previous, changes, error, draft=None):
        fields, editable = assemble(conn, dealer, draft_id, revision, previous)
        fields.update(changes)
        fields.update({key: request.form[key] for key in editable if key in request.form})
        return edit_page(dealer, fields, draft=draft, error=str(error), editable=editable), 422

    def save_review_changes(draft, fields, changes):
        updated = {**fields, **changes}
        identifier = draft["id"]
        revision = draft["revision"]
        updated["order_reference"] = f"WS-{identifier.upper()} / v{revision + 1}"
        make_pdf(updated, terms_from(updated))

        conn = db()
        result = conn.execute("""
            UPDATE wesell_dealer_agreement_drafts
            SET fields_json=?, revision=revision+1, updated_at=?
            WHERE id=? AND revision=? AND agreement_id IS NULL RETURNING id
        """, (json.dumps(updated), now(), identifier, revision)).fetchone()
        if not result:
            conn.rollback()
            abort(409, description="This draft changed. Reopen the review before saving.")
        conn.commit()

    def submitted_revision():
        return request.form.get("revision", type=int)

    def sent_detail(agreement_id):
        return redirect(url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id), code=303)

    @owner_portal.route("/agreements/new/<int:dealer_id>", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_new(dealer_id):
        dealer = fetch_dealer(dealer_id)
        if request.method == "POST":
            verify_owner_csrf()
            changes = input_fields()
            draft_id = uuid4().hex
            conn = db()
            try:
                fields, _ = assemble(conn, dealer, draft_id, 1, {}, changes)
            except ValueError as error:
                return inline_error(conn, dealer, "", 1, {}, changes, error)
            conn.execute("""
                INSERT INTO wesell_dealer_agreement_drafts (id, dealer_id, fields_json, revision, updated_at)
                VALUES (?, ?, ?, 1, ?)
            """, (draft_id, dealer_id, json.dumps(fields), now()))
            conn.commit()
            action = request.form.get("action")
            target = "owner_portal.wesell_agreement_review" if action == "preview" else "owner_portal.wesell_agreement_edit"
            return redirect(url_for(target, draft_id=draft_id), code=303)
        fields, editable = assemble(db(), dealer, "", 1, {})
        return edit_page(dealer, fields, editable=editable)

    @owner_portal.route("/agreements/drafts/<draft_id>", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_edit(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        previous = json.loads(draft["fields_json"])
        if previous.get("_agreement_document") or read_word_pdf(db(), draft, include_pdf=False):
            return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id), code=303)
        dealer = fetch_dealer(draft["dealer_id"])
        if request.method == "POST":
            verify_owner_csrf()
            changes = input_fields()
            conn = db()
            try:
                fields, _ = assemble(conn, dealer, draft_id, draft["revision"] + 1, previous, changes)
            except ValueError as error:
                return inline_error(conn, dealer, draft_id, draft["revision"], previous, changes, error, draft)
            actual = conn.execute("""
                UPDATE wesell_dealer_agreement_drafts
                SET fields_json=?, revision=revision+1, updated_at=?
                WHERE id=? AND revision=? AND agreement_id IS NULL RETURNING id
            """, (json.dumps(fields), now(), draft_id, submitted_revision())).fetchone()
            if not actual:
                abort(409, description="This draft changed in another window. Reopen it before editing.")
            conn.commit()
            if request.form.get("action") == "preview":
                return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id), code=303)
            flash("Draft saved.", "success")
            return redirect(url_for("owner_portal.wesell_agreement_edit", draft_id=draft_id), code=303)
        fields, editable = assemble(db(), dealer, draft_id, draft["revision"], previous)
        return edit_page(dealer, fields, draft=draft, editable=editable)

    @owner_portal.route("/agreements/drafts/<draft_id>/review", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_review(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        fields = json.loads(draft["fields_json"])
        dealer = fetch_dealer(draft["dealer_id"])
        word_pdf = read_word_pdf(db(), draft)
        if request.method == "POST":
            verify_owner_csrf()
            if submitted_revision() != draft["revision"]:
                abort(409, description="This draft changed. Reopen the current review before continuing.")
            action = request.form.get("action")
            if action == "save_document":
                if word_pdf:
                    abort(409, description="The current draft uses an uploaded PDF.")
                if request.content_length is not None and request.content_length > 600_000:
                    abort(413, description="This agreement is too long to save.")
                terms = terms_from(fields)
                content = None
                try:
                    content = read_document(request.form, PLANS)
                    save_review_changes(draft, fields, {"_agreement_document": content})
                except ValueError as error:
                    digest = sha256(make_pdf(fields, terms)).hexdigest()
                    return edit_page(dealer, fields, draft=draft, terms=terms, pdf_digest=digest,
                                     document=content, document_error=str(error)), 422
                flash("Agreement saved. Review the updated PDF below.", "success")
                return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id,
                                        _anchor="agreement-pdf"), code=303)
            if action == "update_deal":
                if word_pdf or fields.get("_agreement_document"):
                    abort(409, description="Edit the full agreement to update the active document.")
                changes = input_fields()
                try:
                    save_review_changes(draft, fields, changes)
                except ValueError as error:
                    terms = terms_from(fields)
                    original_digest = sha256(make_pdf(fields, terms)).hexdigest()
                    return edit_page(dealer, fields, draft=draft, terms=terms, pdf_digest=original_digest,
                                     error=str(error), review_fields=changes), 422
                flash("Deal terms updated. Review the updated PDF before sending.", "success")
                return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id,
                                        _anchor="agreement-pdf"), code=303)
            if request.form.get("reviewed") != "yes":
                abort(409, description="Confirm the current agreement before sending.")
        try:
            terms = terms_from(fields)
            if word_pdf:
                terms["months"] = word_pdf["term_months"]
                pdf, _ = with_signature_page(bytes(word_pdf["pdf"]))
            else:
                if fields.get("_agreement_document"):
                    terms["months"] = fields["_agreement_document"]["term_months"]
                pdf = make_pdf(fields, terms)
        except ValueError as error:
            current, editable = assemble(db(), dealer, draft_id, draft["revision"], fields)
            return edit_page(dealer, current, draft=draft, error=str(error), editable=editable), 422
        digest = sha256(pdf).hexdigest()
        if request.method == "GET":
            return edit_page(dealer, fields, draft=draft, terms=terms, pdf_digest=digest, word_pdf=bool(word_pdf))
        if request.form.get("pdf_digest") != digest:
            abort(409, description="This PDF has changed. Preview the current agreement before sending.")

        identifier = uuid4().hex
        conn = db()
        try:
            conn.execute("""
                INSERT INTO wesell_dealer_agreements
                    (id, dealer_id, dealership_name, title, term_months, pdf, pdf_sha256, status, sent_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'sent', ?)
            """, (identifier, dealer["id"], dealer["name"],
                  (fields.get("_agreement_document") or {}).get("title", fields["title"]),
                  terms["months"], pdf, digest, now()))
            sent = conn.execute("""
                UPDATE wesell_dealer_agreement_drafts SET agreement_id=?, updated_at=?
                WHERE id=? AND revision=? AND agreement_id IS NULL RETURNING id
            """, (identifier, now(), draft_id, draft["revision"])).fetchone()
            if not sent:
                abort(409, description="This draft changed or was already sent. Reopen it to continue.")
            queue_delivery(conn, identifier, "invite", fields)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        deliver_after_commit(conn, identifier, "invite")
        flash("Agreement saved. Check the signing invitation status below.", "success")
        return sent_detail(identifier)

    @owner_portal.get("/agreements/drafts/<draft_id>/pdf")
    @owner_required
    def wesell_agreement_draft_pdf(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return redirect(url_for("owner_portal.wesell_agreements_file",
                                    agreement_id=draft["agreement_id"], copy="pdf"))
        if request.args.get("revision", type=int) != draft["revision"]:
            abort(409, description="This preview is out of date. Reopen the draft and preview again.")
        word_pdf = read_word_pdf(db(), draft)
        if word_pdf:
            pdf, _ = with_signature_page(bytes(word_pdf["pdf"]))
        else:
            fields = json.loads(draft["fields_json"])
            try:
                pdf = make_pdf(fields, terms_from(fields))
            except ValueError as error:
                abort(422, description=str(error))
        return private(send_file(BytesIO(pdf), mimetype="application/pdf",
                                 download_name="WE-SELL-Agreement-Preview.pdf", max_age=0))


    @owner_portal.route("/agreements/drafts/<draft_id>/editable-pdf", methods=["GET", "POST"])
    @owner_required
    def wesell_agreement_editable_pdf(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        if read_word_pdf(db(), draft, include_pdf=False):
            abort(409, description="Edit your Word file and upload its revised PDF.")
        fields = json.loads(draft["fields_json"])
        if fields.get("_agreement_document"):
            abort(409, description="Use the full agreement editor for this draft.")
        if request.method == "GET":
            if request.args.get("revision", type=int) != draft["revision"]:
                abort(409, description="Open the current agreement review to download an editable PDF.")
            try:
                original = make_pdf(fields, terms_from(fields))
                pdf = fillable_draft(original, fields, draft_id, draft["revision"])
            except ValueError as error:
                abort(422, description=str(error))
            return private(send_file(BytesIO(pdf), mimetype="application/pdf",
                                     download_name="WE-SELL-Editable-Agreement-Draft.pdf",
                                     as_attachment=True, max_age=0))

        if request.content_length is not None and request.content_length > MAX_UPLOAD + 64 * 1024:
            abort(413, description="Choose an editable PDF up to 5 MB.")
        verify_owner_csrf()
        if submitted_revision() != draft["revision"]:
            abort(409, description="This draft changed. Open its current review and download another editable PDF.")
        upload = request.files.get("edited_pdf")
        try:
            changes = read_edits(upload.stream.read(MAX_UPLOAD + 1) if upload else b"",
                                 draft_id, draft["revision"])
            save_review_changes(draft, fields, changes)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id), code=303)
        flash("PDF edits applied. Review the updated agreement before sending.", "success")
        return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id), code=303)


    @owner_portal.get("/agreements/drafts/<draft_id>/interactive-pdf")
    @owner_required
    def wesell_agreement_interactive_pdf(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        if request.args.get("revision", type=int) != draft["revision"]:
            abort(409, description="Open the latest agreement review to edit its PDF.")
        if read_word_pdf(db(), draft, include_pdf=False):
            abort(409, description="Edit your Word file and upload its revised PDF.")
        fields = json.loads(draft["fields_json"])
        if fields.get("_agreement_document"):
            abort(409, description="Use the full agreement editor for this draft.")
        try:
            pdf = make_pdf(fields, terms_from(fields), interactive=True)
        except ValueError as error:
            abort(422, description=str(error))
        return private(send_file(BytesIO(pdf), mimetype="application/pdf", max_age=0))


    @owner_portal.get("/agreements/drafts/<draft_id>/word")
    @owner_required
    def wesell_agreement_word(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        if request.args.get("revision", type=int) != draft["revision"]:
            abort(409, description="Open the latest review before downloading the Word draft.")
        fields = json.loads(draft["fields_json"])
        try:
            terms = terms_from(fields)
            content = make_word(fields, terms, order_rows(fields, terms), STANDARD_TERMS)
        except ValueError as error:
            abort(422, description=str(error))
        return private(send_file(
            BytesIO(content), as_attachment=True, max_age=0,
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            download_name=f"WE-SELL-Agreement-{draft_id[:8]}-Draft.docx",
        ))

    @owner_portal.post("/agreements/drafts/<draft_id>/word-pdf")
    @owner_required
    def wesell_agreement_word_pdf(draft_id):
        draft = draft_for(draft_id)
        if draft["agreement_id"]:
            return sent_detail(draft["agreement_id"])
        if request.content_length is not None and request.content_length > MAX_UPLOAD + 64 * 1024:
            abort(413, description="Choose a PDF up to 5 MB.")
        verify_owner_csrf()
        revision = draft["revision"]
        if submitted_revision() != revision:
            abort(409, description="Open the latest agreement review before uploading.")
        plan = request.form.get("word_term_months", type=int)
        if plan not in PLANS:
            abort(400, description="Choose the contract term shown in the edited document.")
        upload = request.files.get("word_pdf")
        payload = upload.stream.read(MAX_UPLOAD + 1) if upload else b""
        if len(payload) > MAX_UPLOAD:
            abort(413, description="Choose a PDF up to 5 MB.")
        try:
            check_word_pdf(payload)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id), code=303)
        conn = db()
        try:
            changed = conn.execute("""
                UPDATE wesell_dealer_agreement_drafts SET revision=revision+1, updated_at=?
                WHERE id=? AND revision=? AND agreement_id IS NULL RETURNING revision
            """, (now(), draft_id, revision)).fetchone()
            if not changed:
                abort(409, description="The agreement changed. Reopen the latest review before uploading.")
            conn.execute("""
                INSERT INTO wesell_agreement_word_pdf (draft_id, revision, term_months, pdf)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (draft_id) DO UPDATE SET
                    revision=excluded.revision, term_months=excluded.term_months, pdf=excluded.pdf
            """, (draft_id, changed["revision"], plan, payload))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        flash("Edited agreement uploaded. Review this PDF before sending it.", "success")
        return redirect(url_for("owner_portal.wesell_agreement_review", draft_id=draft_id,
                                _anchor="agreement-pdf"), code=303)
