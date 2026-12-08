"""Editable Word export and exact PDF import for owner-reviewed agreements."""
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PdfReadError


def init_word_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_word_pdf (
            draft_id TEXT PRIMARY KEY REFERENCES wesell_dealer_agreement_drafts(id),
            revision INTEGER NOT NULL,
            term_months INTEGER NOT NULL CHECK (term_months IN (3,6,12)),
            pdf BYTEA NOT NULL
        )
    """)


def read_word_pdf(conn, draft, include_pdf=True):
    columns = "term_months, pdf" if include_pdf else "term_months"
    return conn.execute(f"""
        SELECT {columns} FROM wesell_agreement_word_pdf
        WHERE draft_id=? AND revision=?
    """, (draft["id"], draft["revision"])).fetchone()


def check_word_pdf(data):
    if not data.startswith(b"%PDF-"):
        raise ValueError("Export the edited Word document as a PDF and choose that PDF.")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted or len(reader.pages) == 0 or reader.get_fields():
            raise ValueError("Upload a regular, unprotected PDF exported from Word.")
    except (PdfReadError, TypeError, KeyError) as exc:
        raise ValueError("WE-SELL could not read this PDF. Export a fresh PDF from Word.") from exc


def make_word(fields, terms, rows, sections):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = fields["title"]
    doc.core_properties.author = "WE-SELL"
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(.72)
    section.bottom_margin = Inches(.66)
    section.left_margin = section.right_margin = Inches(.8)
    for name, size in (("Normal", 10.5), ("Title", 25), ("Heading 1", 19), ("Heading 2", 11.5)):
        style = doc.styles[name]
        style.font.name = "Calibri"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string("000000")
        style.paragraph_format.line_spacing = 1.12
        style.paragraph_format.space_after = Pt(6)
        if name != "Normal":
            style.font.bold = True
    title_style = doc.styles["Title"].element.get_or_add_pPr()
    for border in title_style.findall(qn("w:pBdr")):
        title_style.remove(border)

    heading = doc.add_paragraph("WE-SELL")
    heading.runs[0].bold = True
    doc.add_paragraph(fields["title"], "Title")
    free = terms["free"]
    promotion = "free month" if free == 1 else "free months"
    doc.add_paragraph(f"{terms['months']} month plan with {free} {promotion}")
    doc.add_paragraph("Dealership order form", "Heading 2")
    table = doc.add_table(rows=0, cols=2)
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    widths = (2.20, 4.70)
    for column, width in zip(table.columns, widths):
        column.width = Inches(width)
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement("w:" + edge)
        for key, value in (("val", "single"), ("sz", "5"), ("color", "D9D9D9")):
            border.set(qn("w:" + key), value)
        borders.append(border)
    table._tbl.tblPr.append(borders)
    margins = OxmlElement("w:tblCellMar")
    for side, amount in (("top", "64"), ("bottom", "64"), ("start", "110"), ("end", "110")):
        item = OxmlElement("w:" + side)
        item.set(qn("w:w"), amount)
        item.set(qn("w:type"), "dxa")
        margins.append(item)
    table._tbl.tblPr.append(margins)
    for index, values in enumerate([("Order field", "Agreement details"), *rows]):
        row = table.add_row()
        row_props = row._tr.get_or_add_trPr()
        row_props.append(OxmlElement("w:cantSplit"))
        if index == 0:
            row_props.append(OxmlElement("w:tblHeader"))
        for column, value in enumerate(values):
            cell = row.cells[column]
            cell.width = Inches(widths[column])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), "23374D" if index == 0 else "F4F6F8" if index % 2 == 0 else "FFFFFF")
            cell._tc.get_or_add_tcPr().append(shade)
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(0)
            run = paragraph.add_run(value)
            run.font.size = Pt(10)
            run.bold = index == 0 or column == 0
            if index == 0:
                run.font.color.rgb = RGBColor.from_string("FFFFFF")

    p = doc.add_paragraph("The order form and standard terms make up the agreement. The order form governs any conflict about the store, services, fees, or dates. Other changes must identify the section being changed.")
    p.paragraph_format.space_before = Pt(10)
    doc.add_paragraph("Billing periods follow the service start day each month, or the month’s last day when it has no matching date. Each period ends the day before the next starts.")
    doc.add_page_break()
    doc.add_paragraph("Standard terms", "Heading 1")
    for title, paragraphs in sections:
        if title.startswith("5 "):
            doc.add_page_break()
            doc.add_paragraph("Term notices and signatures", "Heading 1")
        doc.add_paragraph(title, "Heading 2")
        for text in paragraphs:
            doc.add_paragraph(text)
    doc.add_paragraph("Authorized signatures", "Heading 2")
    doc.add_paragraph("Electronic signatures for the dealership and WE-SELL are recorded in the portal. The completed copy includes this agreement and its electronic signature record.")
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run("WE-SELL Dealership Marketplace Agreement  |  ").font.size = Pt(9)
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)
    output = BytesIO()
    doc.save(output)
    return output.getvalue()
