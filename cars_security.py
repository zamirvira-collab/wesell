"""Shared password login limits and dealer deletion safeguards."""
import hashlib
import hmac
import time

from flask import current_app, request


def initialize(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cars_login_windows (
            bucket TEXT PRIMARY KEY, expires BIGINT NOT NULL, attempts INTEGER NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS cars_login_expiry ON cars_login_windows(expires)")


def login_limit(conn):
    # Both login URLs accept buyers. Share counters across endpoints and workers.
    # Use the server-provided address, never a raw forwarded header.
    now = int(time.time())
    ip = request.remote_addr or "unknown"
    email = request.form.get("email", "").strip().lower()
    if len(email) > 254 or "\x00" in email:
        return "Invalid sign-in email.", 400, {"Cache-Control": "no-store"}
    conn.execute("DELETE FROM cars_login_windows WHERE expires <= ?", (now,))
    retry = 0
    for key, maximum in ((ip, 120), (ip + "|" + email, 10)):
        digest = hmac.new(current_app.secret_key.encode(), key.encode(), hashlib.sha256).hexdigest()
        row = conn.execute("""
            INSERT INTO cars_login_windows(bucket, expires, attempts) VALUES (?, ?, 1)
            ON CONFLICT(bucket) DO UPDATE SET attempts = cars_login_windows.attempts + 1
            RETURNING attempts, expires
        """, (digest, now + 300)).fetchone()
        if row["attempts"] > maximum:
            retry = max(1, row["expires"] - now)
            break
    conn.commit()
    if retry:
        return ("Too many sign-in attempts. Please try again later.", 429,
                {"Retry-After": str(retry), "Cache-Control": "no-store"})


def still_active(conn, row):
    if row["kind"] == "personal":
        return conn.execute("SELECT 1 FROM users WHERE id=?", (row["user_id"],)).fetchone() is not None
    return conn.execute("SELECT 1 FROM dealers WHERE id=? AND approved=1",
                        (row["dealer_id"],)).fetchone() is not None
