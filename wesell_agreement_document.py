"""Editable document content for the Owner Portal's agreement draft."""
INTRO = [
    "The order form and standard terms make up the agreement. The order form governs any conflict about the store, services, fees, or dates. Other changes must identify the section being changed.",
    "Billing periods follow the service start day each month, or the month’s last day when it has no matching date. Each period ends the day before the next starts.",
]
SIGNATURE_TEXT = "Electronic signatures for the dealership and WE-SELL are recorded in the portal. The completed copy includes this agreement and its electronic signature record."


def document_for(fields, terms, order_rows, standard_terms):
    if fields.get("_agreement_document"):
        return fields["_agreement_document"]
    free = terms["free"]
    sections = [
        {"title": title, "body": "\n\n".join(paragraphs), "style": "clause"}
        for title, paragraphs in standard_terms
    ]
    sections.insert(0, {"title": "Standard terms", "body": "", "style": "part"})
    sections.insert(5, {"title": "Term notices and signatures", "body": "", "style": "part"})
    sections.append({"title": "Authorized signatures", "body": SIGNATURE_TEXT, "style": "clause"})
    return {
        "title": fields["title"],
        "subtitle": f"{terms['months']}-month plan with {free} free {'month' if free == 1 else 'months'}",
        "order_heading": "Dealership order form",
        "rows": order_rows(fields, terms),
        "intro": "\n\n".join(INTRO),
        "sections": sections,
        "term_months": terms["months"],
    }


def read_document(form, permitted_terms):
    def clean(raw, maximum):
        value = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(value) > maximum or any(ord(char) < 32 and char not in "\n\t" for char in value):
            raise ValueError(f"Use no more than {maximum:,} characters in each field of this type.")
        return value.replace("\t", " ")

    def line(raw, maximum):
        return " ".join(clean(raw, maximum).split())

    def list_values(name):
        return form.getlist(name)

    title = line(form.get("document_title", ""), 140)
    if not title:
        raise ValueError("Enter the agreement title.")
    term = form.get("document_term_months", type=int)
    if term not in permitted_terms:
        raise ValueError("Select the contract term shown in the agreement.")
    labels, values = list_values("row_label"), list_values("row_value")
    if len(labels) != len(values) or len(labels) > 35:
        raise ValueError("Keep the order form to 35 rows or fewer.")
    rows = []
    for label, value in zip(labels, values):
        label, value = line(label, 140), clean(value, 2000)
        if label or value:
            if not label:
                raise ValueError("Enter a label for each order form row that has a value.")
            rows.append((label, value))

    headings, bodies, kinds = (list_values(name) for name in ("section_title", "section_body", "section_style"))
    if len(headings) != len(bodies) or len(bodies) != len(kinds) or len(kinds) > 30:
        raise ValueError("Keep the agreement to 30 sections or fewer.")
    sections = []
    for heading, body, kind in zip(headings, bodies, kinds):
        heading, body = line(heading, 160), clean(body, 7000)
        if heading or body:
            sections.append({"title": heading, "body": body, "style": "part" if kind == "part" else "clause"})

    document = {
        "title": title, "subtitle": line(form.get("document_subtitle", ""), 180),
        "order_heading": line(form.get("document_order_heading", ""), 160),
        "rows": rows, "intro": clean(form.get("document_intro", ""), 7000),
        "sections": sections, "term_months": term,
    }
    if sum(len(str(value)) for value in document.values()) > 60000:
        raise ValueError("The agreement is too long to save. Shorten the text and try again.")
    return document


def paragraphs(text):
    return [paragraph.strip() for paragraph in text.split("\n\n") if paragraph.strip()]
