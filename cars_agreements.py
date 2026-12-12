"""Versioned acceptance for Cars website forms. The caller owns the transaction."""
from hashlib import sha256
from pathlib import Path

from flask import abort, request
from wesell_sites import is_travelers

TEMPLATES = Path(__file__).resolve().parent / "templates"
VERSION = "2026-12-12-" + sha256(b'\0'.join(
    (TEMPLATES / name).read_bytes()
    for name in ("cars_site_policy.html", "cars_accept.html")
)).hexdigest()[:16]


def initialize(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cars_agreement_receipts (
            action TEXT NOT NULL, reference_id TEXT NOT NULL,
            version TEXT NOT NULL,
            accepted_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (action, reference_id, version)
        )
    """)


def require_acceptance():
    if not is_travelers() and request.form.getlist("cars_agreement") != [VERSION]:
        abort(400, description="Please return to the form, refresh it and review the current WE-SELL Cars terms before submitting.")


def record(conn, action, reference):
    if is_travelers():
        return
    require_acceptance()
    conn.execute("""
        INSERT INTO cars_agreement_receipts(action,reference_id,version)
        VALUES(?,?,?)
    """, (action, str(reference), VERSION))


def social_receipt(conn, user_id, version):
    if version != VERSION:
        abort(400)
    conn.execute("""
        INSERT INTO cars_agreement_receipts(action,reference_id,version)
        VALUES('social',?,?) ON CONFLICT DO NOTHING
    """, (str(user_id), VERSION))
