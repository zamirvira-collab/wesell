"""Fillable PDF counterpart to the Owner Portal's editable agreement fields."""
from io import BytesIO
from pathlib import Path
import re

from flask import current_app
from itsdangerous import BadSignature, URLSafeSerializer
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
import reportlab
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor, white
from reportlab.pdfgen import canvas

EDITABLE = (
    ("inventory_limit", "Active listing limit", 6, ()),
    ("term_months", "Initial contract term", 2, (("3 months", "3"), ("6 months", "6"), ("12 months", "12"))),
    ("monthly_price", "Monthly service fee in USD", 12, ()),
    ("start_date", "Service start date (YYYY-MM-DD)", 10, ()),
    ("renewal", "At the end of the initial term", 12, (("Expire at the end of the term", "expires"), ("Renew month to month", "monthly"))),
)
REFERENCE = "wesell_draft_reference"
MAX_UPLOAD = 5 * 1024 * 1024


def token_serializer():
    return URLSafeSerializer(current_app.secret_key, salt="wesell-agreement-editable-pdf-v1")


def fillable_draft(original, fields, draft_id, revision):
    overlay = BytesIO()
    font_dir = Path(reportlab.__file__).resolve().parent / "fonts"
    for name, filename in (("EditableAgreement", "Vera.ttf"), ("EditableAgreementBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(font_dir / filename)))
    doc = canvas.Canvas(overlay, pagesize=(612, 792), invariant=1)
    doc.setTitle("WE-SELL Editable Agreement Draft")
    navy = HexColor("#142c49")
    blue = HexColor("#144e89")
    edge = HexColor("#9eb6d0")
    pale = HexColor("#f3f7fc")
    doc.setFillColor(navy)
    doc.rect(0, 686, 612, 106, stroke=0, fill=1)
    doc.setFillColor(HexColor("#ffce3d"))
    doc.setFont("EditableAgreementBold", 13)
    doc.drawString(48, 751, "WE-SELL")
    doc.setFillColor(white)
    doc.setFont("EditableAgreementBold", 25)
    doc.drawString(48, 716, "Editable Agreement Draft")

    doc.setFillColor(navy)
    doc.setFont("EditableAgreement", 11)
    doc.drawString(48, 658, "Edit the five fields below, then save the PDF with changes.")
    doc.drawString(48, 640, "Upload it in WE-SELL to recalculate the terms and review the updated agreement.")
    doc.drawString(48, 622, "The following pages show the agreement before your PDF edits.")

    form = doc.acroForm
    for index, (key, label, maximum, choices) in enumerate(EDITABLE):
        y = 563 - index * 63
        doc.setFillColor(navy)
        doc.setFont("EditableAgreementBold", 11)
        doc.drawString(48, y + 29, label)
        props = dict(name=key, tooltip=label, x=48, y=y, width=390,
                     height=23, borderColor=edge, fillColor=pale, textColor=blue,
                     fontName="Helvetica", fontSize=11, forceBorder=True)
        value = fields[key]
        if choices:
            form.choice(value=value, options=list(choices), **props)
        else:
            form.textfield(value=value, maxlen=maximum, **props)

    doc.setFillColor(navy)
    doc.setFont("EditableAgreementBold", 10)
    doc.drawString(48, 263, "Draft reference")
    form.textfield(name=REFERENCE, tooltip="Draft reference", value=f"{draft_id} / {revision}",
                   fieldFlags="readOnly", x=48, y=233, width=390, height=21, maxlen=64,
                   borderColor=edge, fillColor=white, textColor=navy, fontSize=10)
    doc.setFont("EditableAgreement", 10)
    doc.drawString(48, 197, "This draft is for editing. Signatures are collected in the Dealer and Owner portals.")
    doc.showPage()
    doc.save()
    overlay.seek(0)

    writer = PdfWriter(clone_from=PdfReader(overlay))
    writer.append(PdfReader(BytesIO(original)), import_outline=False)
    token = token_serializer().dumps([draft_id, revision])
    writer.add_metadata({"/Title": "WE-SELL Editable Agreement Draft", "/WESELLDraftToken": token})
    # PDF viewers can save without retaining custom metadata. Keep a copy in the read-only reference field tooltip.
    reference = writer.get_fields()
    if not reference or REFERENCE not in reference:
        raise ValueError("Could not generate the editable draft.")
    from pypdf.generic import NameObject, TextStringObject
    for ref in writer.pages[0].get("/Annots", []):
        widget = ref.get_object()
        if widget.get("/T") == REFERENCE:
            widget[NameObject("/TU")] = TextStringObject("Draft reference: " + token)
            break
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def read_edits(payload, draft_id, revision):
    if not payload.startswith(b"%PDF-") or len(payload) > MAX_UPLOAD:
        raise ValueError("Choose an editable WE-SELL draft PDF up to 5 MB.")
    try:
        pdf = PdfReader(BytesIO(payload))
        if pdf.is_encrypted:
            raise ValueError("Save the editable draft PDF without a password and upload it again.")
        fields = pdf.get_fields() or {}
        metadata = pdf.metadata or {}
        tooltip = str(fields.get(REFERENCE, {}).get("/TU", ""))
        token = metadata.get("/WESELLDraftToken") or tooltip.removeprefix("Draft reference: ")
        actual = token_serializer().loads(token)
    except (BadSignature, PdfReadError, TypeError, UnicodeError, AttributeError, KeyError) as exc:
        raise ValueError("Use the editable PDF downloaded from this WE-SELL draft.") from exc
    if actual != [draft_id, revision]:
        raise ValueError("This PDF belongs to a different draft or an older revision. Download the current editable PDF.")
    if str(fields.get(REFERENCE, {}).get("/V", "")) != f"{draft_id} / {revision}":
        raise ValueError("The draft reference changed. Download the editable PDF again.")
    edits = {}
    for key, label, maximum, choices in EDITABLE:
        field = fields.get(key, {})
        value = field.get("/V")
        if field.get("/FT") != ("/Ch" if choices else "/Tx") or not isinstance(value, str):
            raise ValueError(f"{label} is missing. Save the PDF with your changes instead of printing it.")
        value = value.strip()
        # Some viewers save the option label instead of its export value.
        if choices:
            value = dict(choices).get(value, value)
        if not value or len(value) > maximum or not re.fullmatch(r"[\x20-\x7e]+", value):
            raise ValueError(f"Enter a valid value for {label}.")
        edits[key] = value
    return edits
