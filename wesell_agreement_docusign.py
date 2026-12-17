"""Docusign remote signing and completed agreement archival."""
import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from flask import abort, current_app, request

from wesell_agreement_signatures import signing_tabs, with_signature_page


def enabled():
    return os.environ.get("WESELL_DOCUSIGN_ENABLED") == "1"


def utcnow():
    return datetime.now(timezone.utc)


def setting(name):
    value = os.environ.get("WESELL_DOCUSIGN_" + name, "").strip()
    if not value:
        raise ValueError("Configure WESELL_DOCUSIGN_" + name + ".")
    return value


def init_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wesell_agreement_docusign (
            agreement_id TEXT PRIMARY KEY REFERENCES wesell_dealer_agreements(id),
            envelope_id TEXT UNIQUE,
            first_attempt_at TIMESTAMPTZ NOT NULL
        )
    """)


def manages(conn, agreement_id):
    return conn.execute("""
        SELECT 1 FROM wesell_agreement_docusign WHERE agreement_id=?
    """, (agreement_id,)).fetchone() is not None


class Docusign:
    def __init__(self):
        import jwt
        import requests

        self.session = requests.Session()
        environment = setting("ENVIRONMENT")
        if environment not in {"demo", "production"}:
            raise ValueError("Use demo or production for WESELL_DOCUSIGN_ENVIRONMENT.")
        host = "account-d.docusign.com" if environment == "demo" else "account.docusign.com"
        origin = "https://" + host
        now = utcnow()
        key = Path(setting("PRIVATE_KEY_FILE")).read_bytes()
        assertion = jwt.encode({
            "iss": setting("INTEGRATION_KEY"), "sub": setting("USER_ID"), "aud": host,
            "iat": now, "exp": now + timedelta(minutes=10), "scope": "signature impersonation",
        }, key, algorithm="RS256")
        response = self.session.post(origin + "/oauth/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion,
        }, timeout=12)
        if response.status_code >= 400 and response.json().get("error") == "consent_required":
            raise ValueError("Authorize the WE-SELL integration in Docusign before sending.")
        response.raise_for_status()
        self.session.headers["Authorization"] = "Bearer " + response.json()["access_token"]
        info = self.session.get(origin + "/oauth/userinfo", timeout=12)
        info.raise_for_status()
        self.account_id = setting("ACCOUNT_ID")
        account = next((item for item in info.json()["accounts"] if item["account_id"] == self.account_id), None)
        if not account:
            raise ValueError("The Docusign sending user cannot access the configured account.")
        base = urlsplit(account["base_uri"])
        if base.scheme != "https" or not (base.hostname or "").endswith(".docusign.net"):
            raise ValueError("Unexpected Docusign API address.")
        self.base = account["base_uri"].rstrip("/") + "/restapi/v2.1/accounts/" + self.account_id

    def call(self, method, path, **options):
        result = self.session.request(method, self.base + path, timeout=18, **options)
        result.raise_for_status()
        return result

    def find(self, transaction):
        result = self.call("GET", "/envelopes", params={"transaction_ids": transaction}).json()
        for item in result.get("envelopeTransactionStatuses", []):
            if item.get("transactionId") == transaction and item.get("envelopeId"):
                return item["envelopeId"]
        return next(iter(result.get("envelopes", [])), {}).get("envelopeId")

    def create(self, data):
        return self.call("POST", "/envelopes", json=data).json()["envelopeId"]

    def resend(self, envelope):
        self.call("PUT", f"/envelopes/{envelope}", params={"resend_envelope": "true"}, json={})

    def status(self, envelope):
        return self.call("GET", f"/envelopes/{envelope}").json()["status"]

    def recipients(self, envelope):
        return self.call("GET", f"/envelopes/{envelope}/recipients").json()["signers"]

    def completed(self, envelope):
        document = self.call("GET", f"/envelopes/{envelope}/documents/combined").content
        if not document.startswith(b"%PDF-"):
            raise ValueError("Docusign did not return a completed PDF.")
        return document


def contract_payload(row, dealer_name, dealer_email, reviewer_name, reviewer_email):
    original = bytes(row["pdf"])
    if sha256(original).hexdigest() != row["pdf_sha256"]:
        raise ValueError("The stored agreement failed its integrity check.")
    if dealer_email.casefold() == reviewer_email.casefold():
        raise ValueError("Use separate email addresses for the dealership and WE-SELL signers.")
    document, page_number = with_signature_page(original)
    signers = []
    for index, (name, email) in enumerate(((dealer_name, dealer_email), (reviewer_name, reviewer_email))):
        recipient_id = str(index + 1)
        signers.append({
            "email": email, "name": name, "recipientId": recipient_id, "routingOrder": recipient_id,
            "tabs": signing_tabs(page_number, index),
        })
    payload = {
        "status": "sent", "transactionId": row["id"],
        "emailSubject": "Review and sign your WE-SELL dealership agreement",
        "emailBlurb": "Your dealership agreement is ready. Select Review Document to open and sign it. For help, contact dealerships@gowesell.com.",
        "documents": [{"documentId": "1", "name": "WE-SELL Dealership Agreement",
                       "fileExtension": "pdf", "documentBase64": base64.b64encode(document).decode("ascii")}],
        "recipients": {"signers": signers},
    }
    brand = os.environ.get("WESELL_DOCUSIGN_BRAND_ID", "").strip()
    if brand:
        payload["brandId"] = brand
    return payload


def invite(conn, row, dealer_name, dealer_email, reviewer_email, resend=False):
    setting("CONNECT_SECRET")
    reviewer_name = setting("REVIEWER_NAME")
    payload = contract_payload(row, dealer_name, dealer_email, reviewer_name, reviewer_email)
    identifier = row["id"]
    client = Docusign()
    marker = conn.execute("""
        INSERT INTO wesell_agreement_docusign (agreement_id, first_attempt_at)
        VALUES (?, ?) ON CONFLICT (agreement_id) DO NOTHING RETURNING agreement_id
    """, (identifier, utcnow())).fetchone()
    conn.commit()
    entry = conn.execute("""
        SELECT envelope_id, first_attempt_at FROM wesell_agreement_docusign WHERE agreement_id=?
    """, (identifier,)).fetchone()
    envelope = entry["envelope_id"]
    if envelope:
        if resend:
            client.resend(envelope)
        return
    if not marker:
        started = entry["first_attempt_at"]
        if isinstance(started, str):
            started = datetime.fromisoformat(started)
        if utcnow() - started > timedelta(days=6):
            raise ValueError("Check this agreement in Docusign before sending again.")
        envelope = client.find(identifier)
    if not envelope:
        envelope = client.create(payload)
    conn.execute("UPDATE wesell_agreement_docusign SET envelope_id=? WHERE agreement_id=?", (envelope, identifier))
    conn.commit()


def signature(signer, party):
    return json.dumps({
        "name": signer["name"], "title": "Authorized representative", "party": party,
        "account": signer["email"], "signed_at": signer["signedDateTime"],
        "consent": "Signature recorded by Docusign.",
    }, ensure_ascii=False)


def sync(conn, agreement_id, envelope, event, client=None):
    row = conn.execute("""
        SELECT dealership_name, status FROM wesell_dealer_agreements WHERE id=?
    """, (agreement_id,)).fetchone()
    if row["status"] in {"signed", "withdrawn"}:
        return
    if event in {"envelope-voided", "envelope-declined"}:
        # Allow the owner to see that this signing request cannot continue.
        conn.execute("""
            UPDATE wesell_dealer_agreements SET status='withdrawn', withdrawn_at=?, dealer_signature=NULL
            WHERE id=? AND status IN ('sent','dealer_signed')
        """, (utcnow(), agreement_id))
        conn.commit()
        return
    client = client or Docusign()
    signers = {str(signer["recipientId"]): signer for signer in client.recipients(envelope)}
    dealer, owner = signers["1"], signers["2"]
    if dealer["status"] != "completed":
        if event == "envelope-completed":
            raise ValueError("Docusign signature details are not available yet.")
        return
    dealer_signature = signature(dealer, row["dealership_name"])
    if event != "envelope-completed":
        conn.execute("""
            UPDATE wesell_dealer_agreements SET status='dealer_signed', dealer_signature=?
            WHERE id=? AND status='sent'
        """, (dealer_signature, agreement_id))
        conn.commit()
        return
    if owner["status"] != "completed":
        raise ValueError("Docusign signature details are not available yet.")
    pdf = client.completed(envelope)
    changed = conn.execute("""
        UPDATE wesell_dealer_agreements SET status='signed', dealer_signature=?, owner_signature=?
        WHERE id=? AND status IN ('sent','dealer_signed') RETURNING id
    """, (dealer_signature, signature(owner, "WE-SELL"), agreement_id)).fetchone()
    if changed:
        conn.execute("""
            INSERT INTO wesell_agreement_signed_pdfs (agreement_id, pdf, pdf_sha256)
            VALUES (?, ?, ?)
        """, (agreement_id, pdf, sha256(pdf).hexdigest()))
    conn.commit()


def sync_now(conn, agreement_id):
    entry = conn.execute("""
        SELECT envelope_id FROM wesell_agreement_docusign WHERE agreement_id=?
    """, (agreement_id,)).fetchone()
    if not entry or not entry["envelope_id"]:
        raise ValueError("The Docusign invitation has not been sent yet.")
    client = Docusign()
    envelope = entry["envelope_id"]
    status = client.status(envelope)
    event = f"envelope-{status}" if status in {"completed", "declined", "voided"} else "recipient-completed"
    sync(conn, agreement_id, envelope, event, client=client)


def register(app, db):
    @app.post("/integrations/docusign/agreements", endpoint="wesell_docusign_webhook")
    def webhook():
        secret = os.environ.get("WESELL_DOCUSIGN_CONNECT_SECRET")
        if not secret:
            abort(404)
        if request.content_length is None or request.content_length > 256_000:
            abort(413)
        raw = request.get_data(cache=True)
        submitted = request.headers.get("X-DocuSign-Signature-1", "").encode("utf-8")
        expected = base64.b64encode(hmac.digest(secret.encode("utf-8"), raw, "sha256"))
        if not hmac.compare_digest(expected, submitted):
            abort(401)
        payload = request.get_json()
        event = payload.get("event")
        if event not in {"recipient-completed", "envelope-completed", "envelope-declined", "envelope-voided"}:
            return "", 204
        data = payload.get("data", {})
        envelope = data.get("envelopeId", "")
        if data.get("accountId") != setting("ACCOUNT_ID") or not re.fullmatch(r"[A-Fa-f0-9-]{36}", envelope):
            return "", 204
        conn = db()
        entry = conn.execute("""
            SELECT agreement_id FROM wesell_agreement_docusign WHERE envelope_id=?
        """, (envelope,)).fetchone()
        if not entry:
            rental_receiver = app.extensions.get("wesell_rental_agreement_connect")
            if rental_receiver is not None:
                rental_response = rental_receiver(envelope)
                if rental_response is not None:
                    return rental_response
            return "", 204
        try:
            sync(conn, entry["agreement_id"], envelope, event)
        except Exception as error:
            conn.rollback()
            current_app.logger.warning("Docusign agreement sync failed (%s).", type(error).__name__)
            return "", 503
        return "", 204
