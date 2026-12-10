"""Email-verified self-service deletion of a WE-SELL shopper account."""

import hashlib
import hmac
import re
import secrets
import time

from flask import abort, current_app, flash, g, redirect, render_template, request, session, url_for


def init_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_customer_deletion_codes (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            challenge TEXT NOT NULL UNIQUE,
            code_hash TEXT NOT NULL,
            issued_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMPTZ NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0
        )
    """)


def code_hash(challenge, code):
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.new(key, f"delete-account:{challenge}:{code}".encode(), hashlib.sha256).hexdigest()


def issue_code(conn, email, challenge, code):
    user = conn.execute("""
        SELECT id FROM users WHERE email=? AND role='buyer' FOR UPDATE
    """, (email,)).fetchone()
    if not user:
        conn.rollback()
        return False

    issued = conn.execute("""
        INSERT INTO wesell_customer_deletion_codes (user_id, challenge, code_hash, expires_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP + INTERVAL '15 minutes')
        ON CONFLICT (user_id) DO UPDATE SET challenge=EXCLUDED.challenge,
            code_hash=EXCLUDED.code_hash, issued_at=CURRENT_TIMESTAMP,
            expires_at=EXCLUDED.expires_at, attempts=0
        WHERE wesell_customer_deletion_codes.issued_at <= CURRENT_TIMESTAMP - INTERVAL '90 seconds'
        RETURNING user_id
    """, (user["id"], challenge, code_hash(challenge, code))).fetchone()
    conn.commit()
    return bool(issued)


def delete_account(conn, challenge, code):
    user = conn.execute("""
        SELECT u.id FROM users u
        JOIN wesell_customer_deletion_codes c ON c.user_id=u.id
        WHERE c.challenge=? AND u.role='buyer'
        FOR UPDATE OF u
    """, (challenge,)).fetchone()
    if not user:
        conn.rollback()
        return False

    user_id = user["id"]
    verification = conn.execute("""
        SELECT code_hash FROM wesell_customer_deletion_codes
        WHERE user_id=? AND challenge=? AND expires_at > CURRENT_TIMESTAMP AND attempts < 5
    """, (user_id, challenge)).fetchone()
    if not verification:
        conn.rollback()
        return False

    if not hmac.compare_digest(verification["code_hash"], code_hash(challenge, code)):
        conn.execute("""
            UPDATE wesell_customer_deletion_codes SET attempts=attempts+1
            WHERE user_id=? AND challenge=?
        """, (user_id, challenge))
        conn.commit()
        return False

    conn.execute("SELECT id FROM leads WHERE buyer_id=? ORDER BY id FOR UPDATE", (user_id,))
    for table in ("lead_events", "rewards"):
        conn.execute(f"""
            DELETE FROM {table} WHERE lead_id IN (SELECT id FROM leads WHERE buyer_id=?)
        """, (user_id,))
    conn.execute("DELETE FROM leads WHERE buyer_id=?", (user_id,))
    conn.execute("DELETE FROM wesell_customer_access_history WHERE customer_id=?", (user_id,))
    conn.execute("DELETE FROM users WHERE id=? AND role='buyer'", (user_id,))
    conn.commit()
    return True


def register(app, db, send_email):
    @app.route("/customer/delete-account", methods=["GET", "POST"])
    def customer_account_deletion():
        if request.method == "GET":
            email = g.user["email"] if g.user and g.user["role"] == "buyer" else ""
            return render_template(
                "shopper_account_deletion.html",
                email=email,
                code_requested=bool(session.get("customer_deletion_challenge")),
            ), 200, {"Cache-Control": "no-store"}

        target = url_for("customer_account_deletion")
        action = request.form.get("action")
        if action == "restart":
            session.pop("customer_deletion_challenge", None)
            return redirect(target, code=303)

        if action == "send_code":
            email = request.form.get("email", "").strip().lower()
            if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                flash("Enter the email address for your shopper account.", "error")
                return redirect(target, code=303)

            now = int(time.time())
            if now - session.get("customer_deletion_requested_at", 0) < 90:
                flash("Wait 90 seconds before requesting another verification code.", "error")
                return redirect(target, code=303)

            challenge = secrets.token_urlsafe(32)
            code = f"{secrets.randbelow(100_000_000):08d}"
            if issue_code(db(), email, challenge, code):
                send_email(
                    email,
                    "Verify your WE-SELL account deletion",
                    f"Your account deletion verification code is {code}. It expires in 15 minutes.\n\n"
                    "Enter this code on the WE-SELL Delete Shopper Account page. "
                    "If you did not request it, you can ignore this email.",
                )
            session["customer_deletion_requested_at"] = now
            session["customer_deletion_challenge"] = challenge
            return redirect(target, code=303)

        if action == "confirm":
            challenge = session.get("customer_deletion_challenge")
            code = request.form.get("code", "").strip()
            if (
                challenge
                and request.form.get("confirm_delete") == "yes"
                and re.fullmatch(r"[0-9]{8}", code)
                and delete_account(db(), challenge, code)
            ):
                session.clear()
                flash("Your WE-SELL shopper account has been deleted.", "success")
                return redirect(url_for("shopper_account"), code=303)
            flash("The code could not be verified. Check it or request a new code.", "error")
            return redirect(target, code=303)

        abort(400)
