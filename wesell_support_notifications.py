"""Durable email notifications for WE-SELL Cars public support messages."""

from datetime import datetime, timedelta, timezone
from email.headerregistry import Address
from email.message import EmailMessage
import logging
import os
import re
import smtplib
import ssl
import threading
import time
from zoneinfo import ZoneInfo

from wesell_customer_pages import TOPICS


TABLE = "wesell_cars_support_email_notifications"
RECIPIENT = "dealerships@gowesell.com"
STAGING_SERVICE_ID = "srv-dcevvv6tlv9c73bu4avg"
MAX_ATTEMPTS = 8
LEASE = timedelta(minutes=10)
POLL_SECONDS = 3
RETRY_DELAYS = (60, 300, 900, 3600, 21600, 86400, 86400, 86400)
_threads = {}
_threads_lock = threading.Lock()
_WORKER_ENABLED = os.environ.get("WESELL_SUPPORT_EMAIL_WORKER", "1").strip() != "0"
_schema_ready = False
_schema_lock = threading.Lock()


def queue_notification(conn, reference):
    """Insert one durable notification row in the support request transaction."""
    global _schema_ready
    if not _schema_ready:
        with _schema_lock:
            if not _schema_ready:
                conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {TABLE} (
                        reference TEXT PRIMARY KEY REFERENCES wesell_public_messages(id) ON DELETE CASCADE,
                        status TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending','sending','sent','failed')),
                        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
                        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        claimed_at TIMESTAMPTZ,
                        sent_at TIMESTAMPTZ,
                        last_error TEXT
                    )
                """)
                conn.execute(f"""
                    CREATE INDEX IF NOT EXISTS {TABLE}_due
                    ON {TABLE} (next_attempt_at, created_at)
                    WHERE status IN ('pending','sending')
                """)
    conn.execute(f"""
        INSERT INTO {TABLE} (reference, status)
        VALUES (?, 'pending')
        ON CONFLICT (reference) DO NOTHING
    """, (reference,))


def mark_schema_ready():
    """Call only after the transaction that creates the outbox commits."""
    global _schema_ready
    with _schema_lock:
        _schema_ready = True


def _email_address(value):
    if not isinstance(value, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value.strip()):
        raise ValueError("Invalid email address")
    return Address(addr_spec=value.strip())


def _notification_recipient():
    """Use an explicit sink on the Cars staging service; never fall back there."""
    is_staging = (
        os.environ.get("RENDER_SERVICE_ID", "").strip() == STAGING_SERVICE_ID or
        os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/") ==
        "https://wesell-staging.onrender.com"
    )
    if is_staging:
        configured = os.environ.get("WESELL_CARS_SUPPORT_TEST_RECIPIENT", "").strip()
        if not configured:
            raise RuntimeError("Controlled Cars staging support recipient is not configured")
        recipient = _email_address(configured)
        if recipient.addr_spec.casefold() == RECIPIENT.casefold():
            raise RuntimeError("Cars staging support recipient must be a controlled test inbox")
        return recipient
    return _email_address(RECIPIENT)


def _submitted_at(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%B %d, %Y %I:%M %p %Z")


def message_for(row, recipient=None):
    reference = row["reference"]
    if not re.fullmatch(r"S-[0-9A-F]{32}", reference):
        raise ValueError("Invalid support reference")
    topics = dict(TOPICS["support"])
    topic = topics.get(row["topic"], row["topic"])
    sender = row["email"].strip()
    _email_address(sender)

    message = EmailMessage()
    message["To"] = recipient or _notification_recipient()
    message["Reply-To"] = _email_address(sender)
    message["Subject"] = f"WE-SELL Cars support request {reference}"
    # Stable message ID plus a unique outbox row prevents duplicate queueing and
    # concurrent sends. SMTP itself cannot promise exactly-once delivery after
    # a connection drops after the receiving server accepted a message.
    message["Message-ID"] = f"<cars-support-{reference.lower()}@gowesell.com>"
    lines = [
        "A customer submitted a WE-SELL Cars support request.",
        "",
        f"Support reference: {reference}",
        f"Submitted: {_submitted_at(row['created_at'])}",
        f"Name: {row['name'] or '(not provided)'}",
        f"Email: {sender}",
        f"Phone: {row['phone'] or '(not provided)'}",
        f"Account type: {row['account_type'] or '(not provided)'}",
        f"Business: {row['business'] or '(not provided)'}",
        f"Topic: {topic}",
        "",
        "Message:",
        row["message"],
    ]
    message.set_content("\n".join(lines))
    return message


def send_notification(row):
    """Send with the application's existing SMTP variables and mandatory TLS."""
    host = os.environ.get("SMTP_HOST", "").strip() or "smtp.gmail.com"
    username = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", "").strip() or username
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid SMTP port") from exc
    if not (host and username and password and sender and 1 <= port <= 65535):
        raise RuntimeError("SMTP configuration is incomplete")

    message = message_for(row, _notification_recipient())
    message["From"] = _email_address(sender)
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15, context=context) as smtp:
            smtp.login(username, password)
            refused = smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(username, password)
            refused = smtp.send_message(message)
    if refused:
        raise smtplib.SMTPRecipientsRefused(refused)


def process_one(connect, sender=send_notification, logger=None, now=None):
    """Claim and deliver one due job; return False when the queue is idle."""
    logger = logger or logging.getLogger("wesell.support_notifications")
    now = now or datetime.now(timezone.utc)
    lease_before = now - LEASE
    conn = connect()
    try:
        row = conn.execute(f"""
            SELECT n.reference, n.attempts, m.topic, m.name, m.email,
                   m.account_type, m.business, m.phone, m.message, m.created_at
            FROM {TABLE} n
            JOIN wesell_public_messages m ON m.id=n.reference
            WHERE m.kind='support' AND n.attempts < ? AND n.next_attempt_at <= ?
              AND (n.status='pending' OR
                   (n.status='sending' AND n.claimed_at <= ?))
            ORDER BY n.created_at, n.reference
            LIMIT 1
            FOR UPDATE OF n SKIP LOCKED
        """, (MAX_ATTEMPTS, now, lease_before)).fetchone()
        if not row:
            return False
        attempt = int(row["attempts"]) + 1
        conn.execute(f"""
            UPDATE {TABLE}
            SET status='sending', attempts=?, claimed_at=?, last_error=NULL
            WHERE reference=?
        """, (attempt, now, row["reference"]))
        conn.commit()
        claimed = dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    try:
        sender(claimed)
    except Exception as exc:
        error_name = type(exc).__name__[:80]
        final = attempt >= MAX_ATTEMPTS
        retry_at = now + timedelta(seconds=RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)])
        conn = connect()
        try:
            conn.execute(f"""
                UPDATE {TABLE}
                SET status=?, claimed_at=NULL, last_error=?, next_attempt_at=?
                WHERE reference=? AND status='sending'
            """, ("failed" if final else "pending", error_name, retry_at, claimed["reference"]))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        logger.warning("Cars support email failed for reference %s (attempt %s; %s).",
                       claimed["reference"], attempt, error_name)
        return True

    conn = connect()
    try:
        conn.execute(f"""
            UPDATE {TABLE}
            SET status='sent', sent_at=?, claimed_at=NULL, last_error=NULL
            WHERE reference=? AND status='sending'
        """, (now, claimed["reference"]))
        conn.commit()
    except Exception:
        conn.rollback()
        # Stable Message-ID mitigates a retry if SMTP accepted the message but
        # the database acknowledgement failed. Exactly-once SMTP is unavailable.
        raise
    finally:
        conn.close()
    logger.info("Cars support email accepted by SMTP for reference %s.", claimed["reference"])
    return True


def _run_worker(app, connect, stop_event):
    last_error_log = 0.0
    while not stop_event.is_set():
        try:
            worked = process_one(connect, logger=app.logger)
            if not worked:
                stop_event.wait(POLL_SECONDS)
        except Exception as exc:
            # Log only the exception class; never log SMTP responses or message data.
            if time.monotonic() - last_error_log >= 60:
                app.logger.error("Cars support notification worker unavailable (%s).", type(exc).__name__)
                last_error_log = time.monotonic()
            stop_event.wait(POLL_SECONDS)


def start_worker(app, connect):
    """Start one poller per serving process; row locks coordinate Gunicorn workers."""
    if not _WORKER_ENABLED:
        return False
    pid = os.getpid()
    with _threads_lock:
        thread = _threads.get(pid)
        if thread is not None and thread[0].is_alive():
            return False
        stop_event = threading.Event()
        thread = threading.Thread(
            target=_run_worker, args=(app, connect, stop_event),
            name="wesell-cars-support-email", daemon=True,
        )
        _threads[pid] = (thread, stop_event)
        thread.start()
    return True
