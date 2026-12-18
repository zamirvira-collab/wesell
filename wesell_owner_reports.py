"""Read-only WE-SELL reporting for the private Owner Portal."""
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from wesell_admin_divisions import division, REPORT_KEYS

from flask import abort, make_response, render_template_string, request, send_file, url_for


MAX_ROWS = 1500
PACIFIC = ZoneInfo("America/Los_Angeles")
REPORTS = {
    "dealerships": ("Dealership approvals", ("ID", "Dealership", "City", "Status"), """
        SELECT id, name, city, CASE WHEN approved=1 THEN 'Approved'
            WHEN rejected_at IS NOT NULL THEN 'Rejected' WHEN revoked_at IS NOT NULL THEN 'Revoked'
            ELSE 'Pending' END AS status
        FROM dealers ORDER BY name, id
    """),
    "agreements": ("Dealership agreements", ("Dealership", "Agreement", "Term (months)", "Status", "Sent"), """
        SELECT dealership_name, title, term_months, status, sent_at
        FROM wesell_dealer_agreements ORDER BY sent_at DESC, id
    """),
    "sales": ("Vehicle inventory", ("ID", "Year", "Make", "Model", "Dealership", "Price", "Visibility"), """
        SELECT v.id, v.year, v.make, v.model, d.name, v.price,
            CASE WHEN v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL THEN 'Active' ELSE 'Hidden' END AS visibility
        FROM vehicles v JOIN dealers d ON d.id=v.dealer_id ORDER BY v.id DESC
    """),
    "inquiries": ("Inquiries and appointments", ("Dealership", "Inquiries", "Confirmed"), """
        SELECT d.name, COUNT(l.id) AS inquiries,
            SUM(CASE WHEN l.status='confirmed' THEN 1 ELSE 0 END) AS confirmed
        FROM dealers d LEFT JOIN leads l ON l.dealer_id=d.id
        GROUP BY d.id, d.name ORDER BY d.name, d.id
    """),
    "invoices": ("Dealership invoice report", ("Dealership", "Invoice", "Description", "Issued", "Due", "Status", "Amount"), """
        SELECT d.name, i.number, i.description, i.issued_on, i.due_on,
            CASE WHEN i.status='open' AND i.due_on<? THEN 'Overdue' ELSE i.status END AS status,
            i.amount_cents
        FROM wesell_dealer_invoices i JOIN dealers d ON d.id=i.dealer_id
    """),
    "rentals": ("Rental company approvals", ("ID", "Company", "City", "Status"), """
        SELECT id, company_name, city, CASE WHEN closed_at IS NOT NULL THEN 'Closed'
            WHEN approved=1 THEN 'Approved' WHEN rejected_at IS NOT NULL THEN 'Rejected'
            ELSE 'Pending' END AS status
        FROM rental_companies ORDER BY company_name, id
    """),
    "fleet": ("Rental inventory", ("ID", "Year", "Make", "Model", "Company", "Daily rate", "Status"), """
        SELECT v.id, v.year, v.make, v.model, c.company_name, v.daily_rate_cents, v.status
        FROM rental_vehicles v JOIN rental_companies c ON c.id=v.company_id ORDER BY v.id DESC
    """),
    "compliance": ("Rental compliance documents", ("Company", "Document type", "Review status", "Expiration"), """
        SELECT c.company_name, d.kind, d.status, d.expires_on
        FROM rental_compliance_documents d JOIN rental_companies c ON c.id=d.company_id
        WHERE d.replaced_at IS NULL ORDER BY d.expires_on NULLS LAST, c.company_name, d.id
    """),
    "commissions": ("Rental commission balances", ("Company ID", "Rental company", "Earned", "Received", "Balance"), None),
    "payments": ("Rental commission payments", ("Rental company", "Paid on", "Reference", "Amount"), """
        SELECT c.company_name, p.paid_on, p.payment_reference, p.amount_cents
        FROM rental_commission_payments p JOIN rental_companies c ON c.id=p.company_id
        WHERE p.is_test IS FALSE ORDER BY p.paid_on DESC, p.company_id, p.payment_reference
    """),
    "customers": ("Customer account summary", ("Account status", "Accounts"), """
        SELECT CASE WHEN customer_suspended_at IS NULL THEN 'Active' ELSE 'Suspended' END AS status,
            COUNT(*) AS accounts
        FROM users WHERE role='buyer' GROUP BY 1 ORDER BY 1
    """),
}
GROUPS = (
    ("Dealerships", ("dealerships", "agreements", "sales")),
    ("Sales", ("inquiries",)),
    ("Finance", ("invoices",)),
    ("Customer Support", ("customers",)),
    ("Rental Companies", ("rentals", "fleet", "compliance", "commissions", "payments")),
)
STATUSES = {"open": "Open, including overdue", "overdue": "Overdue", "paid": "Paid", "void": "Void"}
MONEY_COLUMNS = {
    "sales": (5,), "invoices": (6,), "fleet": (5,), "commissions": (2, 3, 4), "payments": (3,),
}
STATUS_COLUMNS = {"agreements": 3, "invoices": 5, "fleet": 6, "compliance": 2}


def get_invoice_filters(conn, today):
    filters, labels, options = {}, [], {}
    clauses, arguments = [], [today]
    dealers = conn.execute("SELECT id, name FROM dealers ORDER BY name, id").fetchall()
    options["dealers"] = dealers
    dealer = request.args.get("dealer", "")
    if dealer:
        selected = next((item for item in dealers if str(item["id"]) == dealer), None)
        if selected is None:
            abort(400, "Select an existing dealership.")
        clauses.append("i.dealer_id=?")
        arguments.append(selected["id"])
        labels.append(selected["name"])
        filters["dealer"] = dealer

    status = request.args.get("status", "")
    if status:
        if status not in STATUSES:
            abort(400, "Select a valid invoice status.")
        clauses.append("i.status=?")
        arguments.append("open" if status == "overdue" else status)
        if status == "overdue":
            clauses.append("i.due_on<?")
            arguments.append(today)
        labels.append(STATUSES[status])
        filters["status"] = status

    for key, operator in (("start", ">="), ("end", "<=")):
        raw = request.args.get(key, "")
        if raw:
            try:
                issued = date.fromisoformat(raw)
            except ValueError:
                abort(400, "Enter a valid issue date.")
            filters[key] = issued.isoformat()
            clauses.append(f"i.issued_on{operator}?")
            arguments.append(issued)
            labels.append(f"Issued {'from' if key == 'start' else 'through'} {issued}")
    if filters.get("start", "") > filters.get("end", "9999-12-31"):
        abort(400, "The issue date range is reversed.")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where + " ORDER BY i.issued_on DESC, i.id DESC", arguments, filters, labels, options


def currency(dollars):
    return f"-${abs(dollars):,.2f}" if dollars < 0 else f"${dollars:,.2f}"


def table_values(key, records):
    result = []
    for record in records:
        values = list(record.values())
        if key == "commissions":
            values.append(values[2] - values[3])
        for index in MONEY_COLUMNS.get(key, ()):
            value = values[index]
            if value is not None:
                dollars = Decimal(str(value)) if key == "sales" else Decimal(value) / 100
                values[index] = currency(dollars)
        if key in STATUS_COLUMNS:
            index = STATUS_COLUMNS[key]
            values[index] = str(values[index]).replace("_", " ").capitalize() if values[index] is not None else None
        result.append(tuple(
            value.astimezone(PACIFIC).strftime("%Y-%m-%d %H:%M") if isinstance(value, datetime) and value.tzinfo
            else (str(value) if value is not None else "—") for value in values
        ))
    return result


def totals_for(key, records):
    if key == "invoices":
        due = sum(row["amount_cents"] for row in records if row["status"] in ("open", "Overdue"))
        past_due = sum(row["amount_cents"] for row in records if row["status"] == "Overdue")
        paid = sum(row["amount_cents"] for row in records if row["status"] == "paid")
        totals = (("Outstanding", due), ("Overdue", past_due), ("Marked paid", paid))
    elif key == "commissions":
        earned = sum(row["earned"] for row in records)
        paid = sum(row["paid"] for row in records)
        totals = (("Earned", earned), ("Received", paid), ("Balance", earned - paid))
    elif key == "payments":
        totals = (("Received", sum(row["amount_cents"] for row in records)),)
    else:
        return []
    return [(label, currency(Decimal(amount) / 100)) for label, amount in totals]


def load_report(conn, key, commissions_sql, now):
    title, headers, query = REPORTS[key]
    args, filters, labels, options = [], {}, [], {}
    if key == "invoices":
        suffix, args, filters, labels, options = get_invoice_filters(conn, now.date())
        query += suffix
    elif key == "commissions":
        query = commissions_sql
        labels = ["Live transactions"]
    elif key == "payments":
        labels = ["Live transactions"]
    records = conn.execute(query.strip() + " LIMIT ?", (*args, MAX_ROWS + 1)).fetchall()
    rows = table_values(key, records[:MAX_ROWS])
    metadata = " · ".join(labels or ["All records"]) + f" · {len(rows):,} rows"
    warning = f"Showing the first {MAX_ROWS:,} rows. The report is incomplete." if len(records) > MAX_ROWS else ""
    return dict(title=title, headers=headers, rows=rows, metadata=metadata,
                stamp=now.strftime("%Y-%m-%d %H:%M %Z"), warning=warning,
                filters=filters, options=options, totals=totals_for(key, records[:MAX_ROWS]))


def pdf_report(report):
    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    fonts = Path(reportlab.__file__).parent / "fonts"
    for name, filename in (("WESELLReport", "Vera.ttf"), ("WESELLReportBold", "VeraBd.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))

    stream = BytesIO()
    document = SimpleDocTemplate(stream, pagesize=landscape(letter), leftMargin=42, rightMargin=42,
                                 topMargin=42, bottomMargin=43, title=report["title"], author="WE-SELL")
    navy = colors.HexColor("#102945")
    styles = {
        "brand": ParagraphStyle("brand", fontName="WESELLReportBold", fontSize=11, leading=15, textColor=navy),
        "title": ParagraphStyle("title", fontName="WESELLReportBold", fontSize=23, leading=29, textColor=navy),
        "body": ParagraphStyle("body", fontName="WESELLReport", fontSize=9, leading=12, textColor=navy),
        "header": ParagraphStyle("header", fontName="WESELLReportBold", fontSize=9, leading=12,
                                 textColor=colors.white),
    }

    def p(value, style="body"):
        return Paragraph(escape(str(value)), styles[style])

    from reportlab.platypus import Image as ReportImage

    brand_path = Path(__file__).resolve().parent / "static" / "wesell-brand-orange.png"
    brand = ReportImage(str(brand_path), width=96, height=66, kind="proportional", hAlign="LEFT")
    content = [brand, Spacer(1, 8), p(report["title"], "title"),
               p(report["metadata"]), p("Generated " + report["stamp"]), Spacer(1, 16)]
    if report["warning"]:
        content.extend([p(report["warning"]), Spacer(1, 10)])
    if report["totals"]:
        content.extend([p("Totals for rows shown: " + "  |  ".join(
            f"{label} {amount}" for label, amount in report["totals"])), Spacer(1, 12)])
    if report["rows"]:
        headers = report["headers"]
        weights = [2.4 if h == "Description" else 1.6 if h in {"Dealership", "Rental company", "Company", "Agreement"}
                   else 0.65 if h in {"ID", "Year"} else 1 for h in headers]
        cells = [[p(h, "header") for h in headers]]
        cells.extend([p(value) for value in row] for row in report["rows"])
        table = LongTable(cells, colWidths=[document.width * w / sum(weights) for w in weights],
                          repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f0f4f9")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
        ]))
        content.append(table)
    else:
        content.append(p("No records match this report."))

    def footer(canvas, doc):
        canvas.setStrokeColor(colors.HexColor("#d6e0eb"))
        canvas.line(42, 34, 750, 34)
        canvas.setFont("WESELLReport", 8)
        canvas.setFillColor(navy)
        canvas.drawString(42, 21, "WE-SELL Owner Portal  |  Confidential")
        canvas.drawRightString(750, 21, f"Page {doc.page}")

    document.build(content, onFirstPage=footer, onLaterPages=footer)
    stream.seek(0)
    return stream


def register_reports(portal, owner_required, rental_db, commissions_sql):
    @portal.get("/reports")
    @portal.get("/reports/<key>")
    @owner_required
    def reports(key=None):
        allowed = REPORT_KEYS[division()]
        if key is not None and key not in allowed:
            abort(404)
        report = None
        if key:
            with rental_db() as conn:
                report = load_report(conn, key, commissions_sql, datetime.now(PACIFIC))
        if key and request.args.get("format") == "pdf":
            response = send_file(pdf_report(report), mimetype="application/pdf", as_attachment=True,
                                 download_name=f"WE-SELL-{key}-report.pdf")
        else:
            response = make_response(render_template_string(
                TEMPLATE, report=report, groups=tuple((label, tuple(k for k in keys if k in allowed))
                    for label, keys in GROUPS if any(k in allowed for k in keys)),
                registry={k: REPORTS[k] for k in allowed}, key=key, statuses=STATUSES,
            ))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ report.title if report else 'Reports' }} | WE-SELL Owner Portal</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5fa;color:#102945;font:15px/1.5 system-ui,sans-serif}
main{max-width:1240px;margin:auto;padding:26px 22px 48px}a{color:#194d78;text-underline-offset:3px}
h1{font-size:clamp(26px,5vw,38px);line-height:1.2;margin:14px 0}h2{font-size:20px;margin:0 0 10px}
p{margin:7px 0}.tools,.filters{display:flex;align-items:end;gap:12px;flex-wrap:wrap;margin:16px 0}
.groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px;margin:22px 0}
.groups section,.filters,.table,.empty{background:white;border:1px solid #dce4ed;border-radius:12px;padding:16px}
.groups a{display:block;padding:8px 0}.groups a+a{border-top:1px solid #ebeff4}
.btn,button{background:#193d60;color:white;border:0;border-radius:7px;padding:9px 13px;font:inherit;font-weight:650;text-decoration:none;cursor:pointer}
label{display:grid;gap:4px;font-size:13px;font-weight:650}input,select{padding:7px;border:1px solid #aebdcd;border-radius:6px;min-height:40px;font:inherit}
.table{overflow:auto;padding:0}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px 12px;border-bottom:1px solid #e2e9f1;vertical-align:top;overflow-wrap:anywhere}
th{background:#193d60;color:white}tr:nth-child(even){background:#f7faff}.meta{color:#4b6176}
.warning{background:#fff3d6;padding:9px 12px;border-radius:6px;margin:12px 0}
@media print{.tools,.filters,.back{display:none}body{background:white}main{padding:0}thead{display:table-header-group}tr{break-inside:avoid}}
</style></head><body>{% if g.get("ws_owner_sidebar") %}{% include "wesell/_owner_sidebar.html" %}{% endif %}<main>
{% if report %}
<a class="back" href="{{ url_for('owner_portal.reports') }}">All reports</a>
{% if key == 'invoices' %} · <a class="back" href="{{ url_for('owner_portal.wesell_owner_dealer_billing', dealer=report.filters.get('dealer')) }}">Dealership Billing</a>{% endif %}
<img src="{{ url_for('static', filename='wesell-brand-orange.png') }}" alt="WE-SELL" width="112" height="76" style="display:block;object-fit:contain;margin:0 0 12px">
<h1>{{ report.title }}</h1>
{% if key == 'invoices' %}
<form class="filters" method="get">
<label>Dealership<select name="dealer"><option value="">All dealerships</option>
{% for d in report.options.dealers %}<option value="{{ d.id }}"{% if d.id|string == report.filters.get('dealer') %} selected{% endif %}>{{ d.name }}</option>{% endfor %}
</select></label>
<label>Status<select name="status"><option value="">All statuses</option>
{% for id, label in statuses.items() %}<option value="{{ id }}"{% if id == report.filters.get('status') %} selected{% endif %}>{{ label }}</option>{% endfor %}
</select></label>
<label>Issue date from<input name="start" type="date" value="{{ report.filters.get('start','') }}"></label>
<label>Issue date through<input name="end" type="date" value="{{ report.filters.get('end','') }}"></label>
<button>Apply filters</button><a href="{{ url_for('owner_portal.reports', key=key) }}">Clear filters</a>
</form>
{% endif %}
<p class="meta">{{ report.metadata }} · Generated {{ report.stamp }}</p>
<div class="tools"><a class="btn" href="{{ url_for('owner_portal.reports', key=key, format='pdf', **report.filters) }}">Download PDF</a></div>
{% if report.warning %}<p class="warning">{{ report.warning }}</p>{% endif %}
{% if report.totals %}<p class="meta">Totals for rows shown · {% for label, amount in report.totals %}<strong>{{ label }} {{ amount }}</strong>{{ " · " if not loop.last else "" }}{% endfor %}</p>{% endif %}
{% if report.rows %}
<div class="table"><table aria-label="{{ report.title }}"><thead><tr>{% for column in report.headers %}<th scope="col">{{ column }}</th>{% endfor %}</tr></thead>
<tbody>{% for row in report.rows %}<tr>{% for value in row %}<td>{{ value }}</td>{% endfor %}</tr>{% endfor %}</tbody></table></div>
{% else %}<p class="empty">No records match this report.</p>{% endif %}
{% else %}
<a class="back" href="{{ url_for('owner_portal.dashboard') }}">Back to Owner Portal</a>
<img src="{{ url_for('static', filename='wesell-brand-orange.png') }}" alt="WE-SELL" width="112" height="76" style="display:block;object-fit:contain;margin:0 0 12px">
<h1>Reports</h1>
<div class="groups">{% for group, keys in groups %}<section><h2>{{ group }}</h2>
{% for id in keys %}<a href="{{ url_for('owner_portal.reports', key=id) }}">{{ registry[id][0] }}</a>{% endfor %}
</section>{% endfor %}</div>
{% endif %}
</main></body></html>"""
