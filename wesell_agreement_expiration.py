"""Owner-managed expiration notices for signed dealership agreements."""

from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path
import re
import smtplib
from urllib.parse import quote
from zoneinfo import ZoneInfo

import click
from flask import abort, current_app, flash, redirect, request, send_file, url_for

from wesell_agreement_delivery import email_address, send_smtp

LEAD_DAYS = {12: 60, 6: 30, 3: 15}
PACIFIC = ZoneInfo("America/Los_Angeles")
NOTICE_PDF = Path(__file__).resolve().parent / "templates" / "wesell" / "WE-SELL-Contract-Expiration-Notice.pdf"

SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_agreement_expiration (
    agreement_id TEXT PRIMARY KEY REFERENCES wesell_dealer_agreements(id) ON DELETE RESTRICT,
    term_end DATE NOT NULL,
    renewal_on DATE,
    cancel_by DATE,
    send_on DATE NOT NULL,
    dealer_email TEXT NOT NULL,
    cancellation_email TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled','paused','sending','sent','review')),
    attempted_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    CHECK (renewal_on IS NULL OR renewal_on >= term_end),
    CHECK (send_on <= COALESCE(renewal_on, term_end)),
    CHECK (cancel_by IS NULL OR (cancel_by <= COALESCE(renewal_on, term_end) AND send_on <= cancel_by)),
    CHECK ((renewal_on IS NULL AND cancel_by IS NULL AND cancellation_email IS NULL)
           OR (renewal_on IS NOT NULL AND cancel_by IS NOT NULL AND cancellation_email IS NOT NULL))
)
"""

DUE = """
    a.status = 'signed' AND n.status = 'scheduled' AND n.send_on <= ?
    AND COALESCE(n.cancel_by, n.term_end) >= ?
"""


def init_schema(conn):
    conn.execute(SCHEMA)
    conn.execute("""
        ALTER TABLE wesell_agreement_expiration
        ADD COLUMN IF NOT EXISTS annual_auto_charge BOOLEAN NOT NULL DEFAULT FALSE
        CHECK (NOT annual_auto_charge OR renewal_on IS NOT NULL)
    """)


def get_schedule(conn, agreement_id):
    return conn.execute(
        "SELECT * FROM wesell_agreement_expiration WHERE agreement_id=?", (agreement_id,)
    ).fetchone()


def local_today():
    return datetime.now(PACIFIC).date()


def schedule_from(form, term_months, today):
    renewal_choice = form.get("renewal")
    if renewal_choice not in {"yes", "no", "annual"}:
        raise ValueError("Choose the renewal option in the signed agreement.")
    annual_auto_charge = renewal_choice == "annual"
    if annual_auto_charge and term_months != 12:
        raise ValueError("Annual automatic billing is available for 12-month agreements only.")
    renews = renewal_choice != "no"
    try:
        term_end = date.fromisoformat(form.get("term_end", ""))
        renewal_on = date.fromisoformat(form.get("renewal_on", "")) if renews else None
        cancel_by = date.fromisoformat(form.get("cancel_by", "")) if renews else None
        anchor = renewal_on or term_end
        send_on = anchor - timedelta(days=LEAD_DAYS[term_months])
    except (ValueError, OverflowError):
        raise ValueError("Enter valid dates from the signed agreement.") from None

    if term_end < today or anchor < term_end or (cancel_by and cancel_by > anchor):
        raise ValueError("Check the order of the term end, renewal and cancellation dates.")
    if send_on > (cancel_by or term_end):
        raise ValueError("The standard reminder date falls after the signed cancellation deadline.")
    if cancel_by and cancel_by < today:
        raise ValueError("The cancellation deadline has passed.")
    try:
        dealer_email = str(email_address(form.get("dealer_email", "")))
        cancellation_email = str(email_address(form.get("cancellation_email", ""))) if renews else None
    except ValueError:
        raise ValueError("Enter the formal notice email addresses from the signed agreement.") from None
    return term_end, renewal_on, cancel_by, send_on, dealer_email, cancellation_email, annual_auto_charge


def display_date(day):
    return f"{day:%B} {day.day}, {day.year}"


def make_message(row):
    message = EmailMessage()
    message["To"] = email_address(row["dealer_email"])
    message["Message-ID"] = f"<agreement-expiration-{row['agreement_id']}@gowesell.com>"
    renewal_on = row["renewal_on"]
    annual = row.get("annual_auto_charge", False)
    if annual and (row["term_months"] != 12 or not renewal_on):
        raise ValueError("Annual automatic billing requires a 12-month agreement with a renewal date.")

    heading = "Dealership agreement renewal notice" if renewal_on else "Dealership agreement expiration notice"
    message["Subject"] = f"WE-SELL | {heading}"
    greeting = f"Dear {row['dealership_name']} team,"
    introduction = (
        f"The current {row['term_months']}-month term of your WE-SELL Dealership Marketplace Agreement "
        f"ends on {display_date(row['term_end'])}."
    )

    details = []
    renewal_summary = ""
    cancellation = ""
    if renewal_on:
        renewal_date = display_date(renewal_on)
        deadline = display_date(row["cancel_by"])
        cancellation_address = str(email_address(row["cancellation_email"]))
        message["Reply-To"] = email_address(cancellation_address)
        details = [("Renewal date", renewal_date), ("Cancellation deadline", deadline)]
        if annual:
            details.append(("Renewal term", "12 months"))
            renewal_summary = (
                f"Unless we receive your written notice of nonrenewal by {deadline}, "
                f"your agreement will automatically renew on {renewal_date} for another 12 months. "
                "You will be charged automatically for the renewed term according to the billing "
                "schedule in your signed agreement."
            )
        else:
            renewal_summary = f"Your agreement is scheduled to renew on {renewal_date}."
        cancellation = (
            f"To cancel the renewal, send written notice to {cancellation_address} by {deadline}, "
            "following the notice instructions in your signed agreement."
        )
    else:
        renewal_summary = "Your agreement is scheduled to expire at the end of this term."

    reference = f"Agreement reference {row['agreement_id']}"
    portal = "You can review your signed agreement in the WE-SELL Dealership Portal."
    sign_off = "WE-SELL Dealership Support"
    plain = [greeting, introduction, renewal_summary]
    if cancellation:
        plain.append(cancellation)
    plain.extend((portal, sign_off + ": dealerships@gowesell.com", reference))
    message.set_content("\n\n".join(plain))

    labels = "".join(
        f'<tr><th scope="row" align="left" style="padding:8px 12px;font-weight:600;">{escape(label)}</th>'
        f'<td style="padding:8px 12px;">{escape(value)}</td></tr>'
        for label, value in details
    )
    summary_table = (
        f'<table style="width:100%;border-collapse:collapse;background:#eef4fa;margin:18px 0;">'
        f'{labels}</table>' if labels else ""
    )
    action = ""
    if cancellation:
        address_text = escape(cancellation_address)
        address_link = f'<a href="mailto:{quote(cancellation_address, safe="@")}" style="color:#15568b;">{address_text}</a>'
        action = (
            '<h2 style="font-size:17px;margin:22px 0 6px;">How to cancel the renewal</h2>'
            f'<p style="margin:0 0 16px;">{escape(cancellation).replace(address_text, address_link, 1)}</p>'
        )
    message.add_alternative(f"""<!doctype html>
<html lang="en">
<body style="margin:0;background:#f4f7fa;color:#182d45;font-family:Arial,sans-serif;font-size:16px;line-height:1.55;">
  <table role="presentation" width="100%" style="border-collapse:collapse;">
    <tr><td align="center" style="padding:24px 12px;">
      <table role="presentation" width="100%" style="max-width:620px;border:1px solid #dbe5ef;background:#fff;border-collapse:collapse;">
        <tr><td style="padding:16px 24px;background:#122b45;color:#fff;font-size:22px;font-weight:700;">WE-SELL</td></tr>
        <tr><td style="padding:24px;">
          <h1 style="margin:0 0 18px;font-size:25px;line-height:1.25;">{escape(heading)}</h1>
          <p>{escape(greeting)}</p>
          <p>{escape(introduction)}</p>
          {summary_table}
          <p><strong>{escape(renewal_summary)}</strong></p>
          {action}
          <p>{escape(portal)}</p>
          <p style="margin-top:24px;">{escape(sign_off)} &middot; <a href="mailto:dealerships@gowesell.com">dealerships@gowesell.com</a></p>
          <p style="margin-bottom:0;color:#49617b;font-size:13px;overflow-wrap:anywhere;">{escape(reference)}</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>
""", subtype="html")
    return message


def due_rows(conn, today):
    return conn.execute(
        f"""SELECT n.*, a.dealership_name, a.term_months
            FROM wesell_agreement_expiration n JOIN wesell_dealer_agreements a ON a.id=n.agreement_id
            WHERE {DUE} ORDER BY n.send_on, n.agreement_id""", (today, today)
    ).fetchall()


def send_due_notice(conn, agreement_id, today):
    row = conn.execute(
        f"""UPDATE wesell_agreement_expiration n
            SET status='sending', attempted_at=CURRENT_TIMESTAMP
            FROM wesell_dealer_agreements a
            WHERE n.agreement_id=a.id AND n.agreement_id=? AND {DUE}
            RETURNING n.*, a.dealership_name, a.term_months""", (agreement_id, today, today)
    ).fetchone()
    conn.commit()
    if not row:
        return "skipped"

    status = "sent"
    try:
        send_smtp(make_message(row))
    except (ValueError, smtplib.SMTPAuthenticationError, smtplib.SMTPConnectError,
            smtplib.SMTPHeloError, smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused,
            smtplib.SMTPDataError, smtplib.SMTPNotSupportedError) as error:
        # SMTP explicitly rejected delivery, or local configuration prevented it.
        status = "scheduled"
        current_app.logger.warning("Expiration notice %s failed (%s).", agreement_id, type(error).__name__)
    except Exception as error:
        # The server may have accepted the message before the connection failed.
        status = "review"
        current_app.logger.warning("Expiration notice %s needs review (%s).", agreement_id, type(error).__name__)

    conn.execute(
        """UPDATE wesell_agreement_expiration SET status=?,
               sent_at=CASE WHEN ?='sent' THEN CURRENT_TIMESTAMP ELSE NULL END
           WHERE agreement_id=? AND status='sending'""", (status, status, agreement_id)
    )
    conn.commit()
    return status


def register(app, owner_portal, db, owner_required, verify_owner_csrf, private):
    @owner_portal.get("/agreements/expiration-notice.pdf")
    @owner_required
    def wesell_agreement_expiration_document():
        return private(send_file(
            NOTICE_PDF, as_attachment=True, mimetype="application/pdf", max_age=0
        ))

    @owner_portal.post("/agreements/<agreement_id>/expiration")
    @owner_required
    def wesell_agreement_expiration_schedule(agreement_id):
        verify_owner_csrf()
        if not re.fullmatch(r"[a-f0-9]{32}", agreement_id):
            abort(404)
        conn = db()
        row = conn.execute(
            "SELECT status, term_months FROM wesell_dealer_agreements WHERE id=?", (agreement_id,)
        ).fetchone()
        if row is None:
            abort(404)
        if row["status"] != "signed":
            abort(409, description="Both parties must sign before scheduling an expiration notice.")
        action = request.form.get("action")
        target = url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id) + "#expiration"
        if action == "pause":
            saved = conn.execute(
                """UPDATE wesell_agreement_expiration SET status='paused'
                   WHERE agreement_id=? AND status='scheduled' RETURNING agreement_id""", (agreement_id,)
            ).fetchone()
        elif action == "schedule":
            try:
                values = schedule_from(request.form, row["term_months"], local_today())
            except ValueError as error:
                flash(str(error))
                return redirect(target, code=303)
            saved = conn.execute(
                """INSERT INTO wesell_agreement_expiration
                       (agreement_id, term_end, renewal_on, cancel_by, send_on, dealer_email,
                        cancellation_email, annual_auto_charge)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (agreement_id) DO UPDATE SET
                       term_end=excluded.term_end, renewal_on=excluded.renewal_on, cancel_by=excluded.cancel_by,
                       send_on=excluded.send_on, dealer_email=excluded.dealer_email,
                       cancellation_email=excluded.cancellation_email, annual_auto_charge=excluded.annual_auto_charge,
                       status='scheduled', attempted_at=NULL
                   WHERE wesell_agreement_expiration.status IN ('scheduled','paused')
                   RETURNING agreement_id""", (agreement_id, *values)
            ).fetchone()
        else:
            abort(400)
        conn.commit()
        flash(("Expiration notice paused." if action == "pause" else "Expiration notice scheduled.")
              if saved else "This notice is already being processed or has been sent.")
        return redirect(target, code=303)

    @app.cli.command("agreement-expiration-notices")
    @click.option("--send", is_flag=True, help="Send due notices. The default is a preview.")
    def agreement_expiration_notices(send):
        """Process dealership expiration notices using Pacific calendar dates."""
        conn = db()
        today = local_today()
        if send:
            conn.execute(
                """UPDATE wesell_agreement_expiration SET status='review'
                   WHERE status='sending' AND attempted_at < CURRENT_TIMESTAMP - INTERVAL '1 hour'"""
            )
            conn.commit()
        rows = due_rows(conn, today)
        counts = {"sent": 0, "scheduled": 0, "review": 0, "skipped": 0}
        if send:
            for row in rows:
                counts[send_due_notice(conn, row["agreement_id"], local_today())] += 1
            click.echo(f"Sent {counts['sent']}. Retry pending {counts['scheduled']}. "
                       f"Needs review {counts['review']}. Skipped {counts['skipped']}.")
            if counts["scheduled"] or counts["review"]:
                raise click.ClickException("Some expiration notices could not be confirmed.")
        else:
            click.echo(f"{len(rows)} expiration notice(s) due as of {today} Pacific.")
