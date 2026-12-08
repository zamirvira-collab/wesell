"""Shared PDF signature page and matching Docusign fields."""
from io import BytesIO

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
MARKER = "/WesellSignatureLayout"
LAYOUT_VERSION = 1
COLUMNS = (54, 318)
COLUMN_WIDTH = 240
FIELDS = (
    ("Signature", "signHereTabs", 244, 38),
    ("Printed name", "fullNameTabs", 317, 24),
    ("Title", "textTabs", 375, 24),
    ("Date signed", "dateSignedTabs", 433, 24),
)


def with_signature_page(pdf):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, NumberObject
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen import canvas

    reader = PdfReader(BytesIO(pdf))
    if len(reader.pages) and reader.pages[-1].get(MARKER) == LAYOUT_VERSION:
        return pdf, len(reader.pages)

    sheet = BytesIO()
    page = canvas.Canvas(sheet, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    page.setFillColor(HexColor("#10223c"))
    page.rect(54, 708, 504, 32, fill=1, stroke=0)
    page.setFillColor(HexColor("#ffd052"))
    page.setFont("Helvetica-Bold", 12)
    page.drawString(66, 719, "WE-SELL")
    page.setFillColor(HexColor("#10223c"))
    page.setFont("Helvetica-Bold", 24)
    page.drawString(54, 666, "Agreement signatures")
    page.setFont("Helvetica", 11)
    page.drawString(54, 640, "Each party signs through its authorized representative.")
    for x, label in zip(COLUMNS, ("Dealership representative", "WE-SELL representative")):
        page.setFillColor(HexColor("#edf2f7"))
        page.rect(x, 583, COLUMN_WIDTH, 29, fill=1, stroke=0)
        page.setFillColor(HexColor("#10223c"))
        page.setFont("Helvetica-Bold", 11)
        page.drawString(x + 10, 593, label)
        for field_label, _, y, height in FIELDS:
            page.setFillColor(HexColor("#344d66"))
            page.setFont("Helvetica", 10)
            page.drawString(x + 10, PAGE_HEIGHT - y + 8, field_label)
            page.setStrokeColor(HexColor("#a7b9cb"))
            page.line(x + 10, PAGE_HEIGHT - y - height, x + COLUMN_WIDTH - 10, PAGE_HEIGHT - y - height)
    page.save()
    writer = PdfWriter(clone_from=reader)
    signature_page = writer.add_page(PdfReader(sheet).pages[0])
    signature_page[NameObject(MARKER)] = NumberObject(LAYOUT_VERSION)
    output = BytesIO()
    writer.write(output)
    return output.getvalue(), len(writer.pages)


def signing_tabs(page_number, signer_index):
    tabs = {}
    for _, kind, y, _ in FIELDS:
        position = {
            "documentId": "1", "pageNumber": str(page_number),
            "xPosition": str(COLUMNS[signer_index] + 12), "yPosition": str(y),
        }
        if kind == "textTabs":
            position.update(tabLabel="SignerTitle", required="true", width="205", maxLength="60")
        tabs[kind] = [position]
    return tabs
