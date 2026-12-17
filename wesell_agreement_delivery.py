import wesell_agreement_docusign as docusign
"""Agreement email handoffs and downloadable countersigned PDFs."""
from datetime import datetime, timedelta, timezone
from email.headerregistry import Address
from email.message import EmailMessage
from hashlib import sha256
from io import BytesIO
import json
import os
import re
import smtplib
import ssl
from urllib.parse import urlsplit

from flask import abort, current_app, flash, has_request_context, redirect, request, url_for

STAGES = {
    "invite": "Dealership signature request",
    "review": "WE-SELL review and signature request",
    "complete": "Signed copy to dealership",
}
AGREEMENT_STATUS = {"invite": "sent", "review": "dealer_signed", "complete": "signed"}
AGREEMENT_SENDER = "dealerships@gowesell.com"

def init_delivery(conn):
    docusign.init_schema(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_delivery_contacts (
            agreement_id TEXT PRIMARY KEY REFERENCES wesell_dealer_agreements(id),
            dealer_email TEXT NOT NULL,
            reviewer_email TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_delivery (
            agreement_id TEXT NOT NULL REFERENCES wesell_dealer_agreements(id),
            stage TEXT NOT NULL CHECK (stage IN ('invite','review','complete')),
            status TEXT NOT NULL CHECK (status IN ('pending','sending','sent','failed','skipped')),
            claimed_at TIMESTAMPTZ,
            sent_at TIMESTAMPTZ,
            error TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (agreement_id, stage)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_signed_pdfs (
            agreement_id TEXT PRIMARY KEY REFERENCES wesell_dealer_agreements(id),
            pdf BYTEA NOT NULL,
            pdf_sha256 TEXT NOT NULL CHECK (LENGTH(pdf_sha256) = 64)
        )
    """)


def queue_delivery(conn, agreement_id, stage, contacts=None):
    if contacts is not None:
        conn.execute("""
            INSERT INTO wesell_agreement_delivery_contacts (agreement_id, dealer_email, reviewer_email)
            VALUES (?, ?, ?) ON CONFLICT (agreement_id) DO NOTHING
        """, (agreement_id, contacts["admin_email"], contacts["wesell_notice_email"]))
    conn.execute("""
        INSERT INTO wesell_agreement_delivery (agreement_id, stage, status)
        VALUES (?, ?, 'pending') ON CONFLICT (agreement_id, stage) DO NOTHING
    """, (agreement_id, stage))


def agreement_deliveries(conn, identifier):
    return conn.execute("""
        SELECT stage, status, claimed_at, sent_at, error FROM wesell_agreement_delivery
        WHERE agreement_id=? ORDER BY CASE stage WHEN 'invite' THEN 1 WHEN 'review' THEN 2 ELSE 3 END
    """, (identifier,)).fetchall()


# WESELL_AGREEMENT_LINK_FIX_V1
def local_dev_origin():
    if not has_request_context():
        return ""
    env = request.environ
    bind = env.get("SERVER_NAME")
    port = env.get("SERVER_PORT", "")
    if ("werkzeug.socket" not in env or bind not in {"127.0.0.1", "::1"}
            or env.get("REMOTE_ADDR") not in {"127.0.0.1", "::1"}
            or request.scheme != "http" or not str(port).isdigit() or not 1 <= int(port) <= 65535):
        return ""
    if any(header in request.headers for header in ("Forwarded", "X-Forwarded-Host", "X-Forwarded-For", "X-Forwarded-Proto")):
        return ""
    literal = f"[{bind}]" if bind == "::1" else bind
    if request.host not in {f"{literal}:{port}", f"localhost:{port}"}:
        return ""
    return f"http://{literal}:{port}"


def base_url():
    raw = (os.environ.get("WESELL_AGREEMENT_BASE_URL") or local_dev_origin()
           or os.environ.get("WESELL_PUBLIC_BASE_URL") or "https://www.gowesell.com").strip().rstrip("/")
    parsed = urlsplit(raw)
    if (not parsed.hostname or parsed.username is not None or parsed.path or parsed.query or parsed.fragment
            or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}))):
        raise ValueError("Check WESELL_AGREEMENT_BASE_URL.")
    return raw


def email_address(value):
    if not value or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()):
        raise ValueError("A valid signing email address is missing.")
    try:
        return Address(addr_spec=value.strip())
    except Exception as exc:
        raise ValueError("A valid signing email address is missing.") from exc


def signed_pdf(row):
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    original = bytes(row["pdf"])
    if sha256(original).hexdigest() != row["pdf_sha256"]:
        raise ValueError("The original agreement failed its integrity check.")
    heading = ParagraphStyle("heading", fontName="Helvetica-Bold", fontSize=21, leading=26, spaceAfter=18)
    body = ParagraphStyle("body", fontSize=10, leading=15, alignment=TA_LEFT, spaceAfter=7)
    details = [
        ("Agreement", row["title"]), ("Dealership", row["dealership_name"]),
        ("Agreement reference", row["id"]), ("SHA-256 of the reviewed agreement", row["pdf_sha256"]),
    ]
    story = [Paragraph("WE-SELL Electronic Signature Record", heading)]
    for label, value in details:
        story.append(Paragraph(f"<b>{escape(label)}</b><br/>{escape(value)}", body))
    for key in ("dealer_signature", "owner_signature"):
        record = json.loads(row[key])
        story.append(Spacer(1, 10))
        story.extend(Paragraph(f"<b>{escape(label)}</b><br/>{escape(value)}", body) for label, value in (
            ("Party", record["party"]), ("Signed by", record["name"]), ("Title", record["title"]),
            ("Account", record["account"]), ("Signed at", record["signed_at"]), ("Consent", record["consent"]),
        ))
    sheet = BytesIO()
    SimpleDocTemplate(sheet, invariant=1, title="WE-SELL Electronic Signature Record").build(story)
    sheet.seek(0)
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(BytesIO(original)))
    writer.append_pages_from_reader(PdfReader(sheet))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def archive_signed_pdf(conn, row):
    pdf = signed_pdf(row)
    conn.execute("""
        INSERT INTO wesell_agreement_signed_pdfs (agreement_id, pdf, pdf_sha256)
        VALUES (?, ?, ?)
    """, (row["id"], pdf, sha256(pdf).hexdigest()))


def completed_pdf(conn, row):
    archive = conn.execute("""
        SELECT pdf, pdf_sha256 FROM wesell_agreement_signed_pdfs WHERE agreement_id=?
    """, (row["id"],)).fetchone()
    if archive is None:
        return signed_pdf(row)
    pdf = bytes(archive["pdf"])
    if sha256(pdf).hexdigest() != archive["pdf_sha256"]:
        raise ValueError("The signed agreement failed its integrity check.")
    return pdf


def send_smtp(message):
    # Agreement mail must never fall back to the personal or general SMTP account.
    host = os.environ.get("WESELL_AGREEMENT_SMTP_HOST", "").strip()
    username = os.environ.get("WESELL_AGREEMENT_SMTP_USER", "").strip()
    password = os.environ.get("WESELL_AGREEMENT_SMTP_PASSWORD", "")
    try:
        port = int(os.environ.get("WESELL_AGREEMENT_SMTP_PORT", "587"))
    except ValueError:
        raise ValueError("Check the dealership agreement SMTP port.") from None
    if not host or not username or not password or port not in (465, 587):
        raise ValueError("Configure dealership agreement SMTP for dealerships@gowesell.com before retrying.")
    message["From"] = Address(display_name="WE-SELL Dealerships", addr_spec=AGREEMENT_SENDER)
    if not message["Reply-To"]:
        message["Reply-To"] = email_address(AGREEMENT_SENDER)
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=8, context=context) as smtp:
            smtp.login(username, password)
            smtp.send_message(message, from_addr=AGREEMENT_SENDER)
    else:
        with smtplib.SMTP(host, port, timeout=8) as smtp:
            smtp.starttls(context=context)
            smtp.login(username, password)
            smtp.send_message(message, from_addr=AGREEMENT_SENDER)


def message_for(row, stage, dealer_email, reviewer_email, resend_stamp=None, final_pdf=None):
    if stage == "invite":
        raise ValueError("Dealership signing invitations are sent through Docusign.")
    endpoint = "owner_portal.wesell_agreements_detail" if stage == "review" else "wesell_dealer_agreement"
    link = base_url() + url_for(endpoint, agreement_id=row["id"])
    message = EmailMessage()
    message["To"] = email_address(reviewer_email if stage == "review" else dealer_email)
    suffix = resend_stamp.strftime("-%Y%m%d%H%M%S%f") if resend_stamp else ""
    message["Message-ID"] = f"<agreement-{row['id']}-{stage}{suffix}@gowesell.com>"
    message["Subject"] = f"WE-SELL | {STAGES[stage]} | {row['dealership_name']}"
    actions = {
        "review": "The dealership has signed. Open the agreement in the Owner Portal to review and countersign.",
        "complete": "Both parties have signed. The completed PDF is attached for your records. A copy is also available in your Dealer Portal.",
    }
    message.set_content(f"{row['title']}\n{row['dealership_name']}\n\n{actions[stage]}\n\n{link}\n\n"
                        "If you are prompted to sign in, sign in to continue to the agreement.\n")
    if stage == "complete":
        message["Reply-To"] = email_address(AGREEMENT_SENDER)
        message.set_content(message.get_content().rstrip() + "\n\nWE-SELL Dealership Support: dealerships@gowesell.com\n")
        message.add_attachment(final_pdf if final_pdf is not None else signed_pdf(row), maintype="application", subtype="pdf",
                               filename=f"WE-SELL-Signed-Agreement-{row['id'][:12]}.pdf")
    return message


def attempt_delivery(conn, identifier, stage, resend=False):
    stamp = datetime.now(timezone.utc)
    claim = conn.execute("""
        UPDATE wesell_agreement_delivery SET status='sending', claimed_at=?, error=''
        WHERE agreement_id=? AND stage=? AND
              (status IN ('pending','failed') OR (status='sending' AND claimed_at<?)
               OR (?=1 AND status='sent' AND EXISTS (
                   SELECT 1 FROM wesell_dealer_agreements a WHERE a.id=? AND a.status=?
               )))
        RETURNING stage
    """, (stamp, identifier, stage, stamp - timedelta(minutes=5), int(resend),
          identifier, AGREEMENT_STATUS[stage])).fetchone()
    conn.commit()
    if not claim:
        return False
    row = conn.execute("""
        SELECT a.*, c.dealer_email, c.reviewer_email
        FROM wesell_dealer_agreements a LEFT JOIN wesell_agreement_delivery_contacts c ON c.agreement_id=a.id
        WHERE a.id=?
    """, (identifier,)).fetchone()
    state = "skipped"
    error = "This signing step has already closed."
    if row["status"] == AGREEMENT_STATUS[stage]:
        try:
            if stage == "invite" and not (docusign.enabled() or docusign.manages(conn, identifier)):
                raise ValueError("Docusign is disabled. Connect your account, set WESELL_DOCUSIGN_ENABLED=1, restart WE-SELL, and retry this invitation.")
            from wesell_agreement_profiles import dealership_values
            dealer_email = row["dealer_email"]
            if not dealer_email:
                dealer = conn.execute("SELECT * FROM dealers WHERE id=?", (row["dealer_id"],)).fetchone()
                dealer_email = dealership_values(conn, dict(dealer)).get("admin_email")
            # New signing requests and review notifications go to the business mailbox,
            # independently of the administrator login and historical contact records.
            reviewer_email = AGREEMENT_SENDER
            if stage == "invite":
                dealer = conn.execute("SELECT * FROM dealers WHERE id=?", (row["dealer_id"],)).fetchone()
                profile = dealership_values(conn, dict(dealer))
                docusign.invite(conn, row, profile.get("admin_name") or row["dealership_name"],
                                str(email_address(dealer_email)), str(email_address(reviewer_email)), resend)
            else:
                final_pdf = completed_pdf(conn, row) if stage == "complete" else None
                send_smtp(message_for(row, stage, dealer_email, reviewer_email,
                                      stamp if resend else None, final_pdf=final_pdf))
            state, error = "sent", ""
        except Exception as exc:
            current_app.logger.warning("Agreement email stage %s failed (%s).", stage, type(exc).__name__)
            conn.rollback()
            state = "failed"
            error = str(exc) if isinstance(exc, ValueError) else "Delivery failed. Check the signing provider settings and retry."
    conn.execute("""
        UPDATE wesell_agreement_delivery SET status=?, error=?, sent_at=?
        WHERE agreement_id=? AND stage=? AND claimed_at=?
    """, (state, error, datetime.now(timezone.utc) if state == "sent" else None, identifier, stage, stamp))
    conn.commit()
    return True


def retry_route(owner_portal, db, owner_required, verify_owner_csrf):
    @owner_portal.post("/agreements/<agreement_id>/email/<stage>")
    @owner_required
    def wesell_agreement_email_retry(agreement_id, stage):
        verify_owner_csrf()
        if stage not in STAGES or not re.fullmatch(r"[a-f0-9]{32}", agreement_id):
            abort(404)
        conn = db()
        resend = request.form.get("action") == "resend"
        processed = attempt_delivery(conn, agreement_id, stage, resend=resend)
        flash("Email status updated." if processed else "This email has already been processed or is no longer needed.")
        return redirect(url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id), code=303)


def deliver_after_commit(conn, identifier, stage):
    try:
        attempt_delivery(conn, identifier, stage)
    except Exception:
        conn.rollback()
        current_app.logger.warning("Agreement email could not be processed after saving the signing step.")
