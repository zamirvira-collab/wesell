import os
import ssl
import time
import smtplib
import argparse
from email.message import EmailMessage
from dotenv import load_dotenv
from zoneinfo import ZoneInfo

load_dotenv()

from rental_portal import db


def install():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rental_booking_notifications (
                referral_code TEXT PRIMARY KEY
                    REFERENCES rental_referrals(referral_code),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','sent','failed')),
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at TIMESTAMPTZ,
                last_error TEXT
            )
        """)

        conn.execute("""
            CREATE OR REPLACE FUNCTION wesell_queue_booking_notification()
            RETURNS trigger LANGUAGE plpgsql AS $body$
            BEGIN
                INSERT INTO rental_booking_notifications(referral_code)
                VALUES (NEW.referral_code)
                ON CONFLICT DO NOTHING;
                RETURN NEW;
            END;
            $body$
        """)

        conn.execute("""
            DROP TRIGGER IF EXISTS wesell_booking_notification
            ON rental_referrals
        """)

        conn.execute("""
            CREATE TRIGGER wesell_booking_notification
            AFTER INSERT ON rental_referrals
            FOR EACH ROW
            EXECUTE FUNCTION wesell_queue_booking_notification()
        """)

    print("Booking notification database: INSTALLED")
    print("Automatic notification queue: ENABLED")
    print("Duplicate queue protection: ENABLED")
    print("Existing referrals: UNCHANGED")


def send_email(address, subject, body, reference):
    host = os.getenv("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.getenv("SMTP_PORT") or "587")
    user = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    sender = os.getenv("SMTP_FROM") or user

    if not all((user, password, sender)):
        raise RuntimeError("SMTP credentials missing")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = address
    msg["Subject"] = subject
    msg["Message-ID"] = (
        "<booking-" + reference + "@wesell-notifications.local>"
    )
    msg.set_content(body)

    context = ssl.create_default_context()

    if port == 465:
        with smtplib.SMTP_SSL(
            host, port, timeout=20, context=context
        ) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(user, password)
            smtp.send_message(msg)


def process_one():
    with db() as conn:
        row = conn.execute("""
            SELECT n.referral_code, n.attempts,
                   c.company_name, c.email,
                   v.year, v.make, v.model,
                   r.pickup_at, r.dropoff_at
            FROM rental_booking_notifications n
            JOIN rental_referrals r
                ON r.referral_code=n.referral_code
            JOIN rental_companies c ON c.id=r.company_id
            JOIN rental_vehicles v ON v.id=r.vehicle_id
            WHERE n.status IN ('pending','failed')
              AND n.attempts < 5
              AND n.next_attempt_at <= NOW()
            ORDER BY n.created_at
            LIMIT 1
            FOR UPDATE OF n SKIP LOCKED
        """).fetchone()

        if not row:
            return False

        reference = row["referral_code"]
        zone = ZoneInfo("America/Los_Angeles")
        pickup = row["pickup_at"].astimezone(zone)
        dropoff = row["dropoff_at"].astimezone(zone)

        body = (
            f"Hello {row['company_name']},\n\n"
            "WE-SELL has generated a new rental booking referral.\n\n"
            f"Referral: {reference}\n"
            f"Vehicle: {row['year']} {row['make']} {row['model']}\n"
            f"Pickup: {pickup:%B %d, %Y %I:%M %p %Z}\n"
            f"Return: {dropoff:%B %d, %Y %I:%M %p %Z}\n"
            "Referral status: Initiated\n\n"
            "This referral is not a confirmed reservation.\n"
            "The customer completes booking on your website.\n\n"
            "WE-SELL Rental Portal"
        )

        try:
            send_email(
                row["email"],
                "WE-SELL | New Rental Booking Referral",
                body,
                reference
            )
        except Exception as exc:
            conn.execute("""
                UPDATE rental_booking_notifications
                SET status='failed',
                    attempts=attempts+1,
                    last_error=?,
                    next_attempt_at=NOW()+INTERVAL '5 minutes'
                WHERE referral_code=?
            """, (type(exc).__name__, reference))
            print("Notification failed:", reference, flush=True)
        else:
            conn.execute("""
                UPDATE rental_booking_notifications
                SET status='sent',
                    attempts=attempts+1,
                    sent_at=NOW(),
                    last_error=NULL
                WHERE referral_code=?
            """, (reference,))
            print("Notification sent:", reference, flush=True)

    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--test-email")
    args = parser.parse_args()

    if args.install:
        install()

    elif args.test_email:
        import secrets
        send_email(
            args.test_email,
            "WE-SELL | Booking Notification Test",
            "Your WE-SELL booking notification email system is working.\n"
            "This is a test, not an actual reservation.",
            secrets.token_hex(16)
        )
        print("Test email: SENT")

    elif args.status:
        with db() as conn:
            rows = conn.execute("""
                SELECT status, COUNT(*) AS total
                FROM rental_booking_notifications
                GROUP BY status ORDER BY status
            """).fetchall()
            for row in rows:
                print(row["status"], row["total"])
            if not rows:
                print("No notifications queued yet.")

    elif args.worker:
        print("WE-SELL Booking Notification Worker: ACTIVE", flush=True)
        while True:
            try:
                if not process_one():
                    time.sleep(5)
            except Exception as exc:
                print("Worker error:", type(exc).__name__, flush=True)
                time.sleep(10)

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
