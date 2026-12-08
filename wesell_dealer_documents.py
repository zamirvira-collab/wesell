"""Private dealership document intake and review in the WE-SELL Owner Portal."""

from datetime import date, datetime
from io import BytesIO
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort, flash, make_response, redirect, render_template, request, send_file, url_for
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from werkzeug.utils import secure_filename


DOCUMENT_TYPES = {
    "dealer_license": "Dealer License",
    "seller_permit": "Seller’s Permit",
    "surety_bond": "Dealer Surety Bond",
    "business_registration": "Business Registration / DBA",
    "insurance": "Proof of Insurance",
    "other": "Other Supporting Document",
}
STATUSES = {"pending": "Pending review", "approved": "Approved", "rejected": "Rejected"}
ACTIONS = {
    "approve": ("pending", "approved"),
    "reject": ("pending", "rejected"),
    "reopen": (("approved", "rejected"), "pending"),
}
MAX_PDF = 5 * 1024 * 1024


def init_schema(connect):
    conn = connect()
    try:
        conn.execute("SELECT pg_advisory_xact_lock(1837419027)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS wesell_dealer_documents (
                id TEXT PRIMARY KEY,
                dealer_id INTEGER NOT NULL REFERENCES dealers(id),
                kind TEXT NOT NULL,
                filename TEXT NOT NULL,
                pdf BYTEA NOT NULL,
                expires_on DATE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','approved','rejected')),
                revision INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS wesell_dealer_documents_by_dealer
                ON wesell_dealer_documents (dealer_id, created_at DESC)
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS wesell_dealer_document_reviews (
                document_id TEXT NOT NULL REFERENCES wesell_dealer_documents(id),
                revision INTEGER NOT NULL,
                status TEXT NOT NULL,
                note TEXT NOT NULL,
                reviewed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (document_id, revision)
            )
        """)
        conn.commit()
    finally:
        conn.close()


def local_today():
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


def private(response):
    response = make_response(response)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def document_records(conn, dealer_id):
    reviews = {}
    documents = conn.execute("""
        SELECT id, kind, filename, expires_on, created_at, status, revision
        FROM wesell_dealer_documents WHERE dealer_id=?
        ORDER BY created_at DESC, id
    """, (dealer_id,)).fetchall()
    for review in conn.execute("""
        SELECT r.document_id, r.status, r.note, r.reviewed_at
        FROM wesell_dealer_document_reviews r
        JOIN wesell_dealer_documents d ON d.id=r.document_id
        WHERE d.dealer_id=? ORDER BY r.revision DESC
    """, (dealer_id,)).fetchall():
        reviews.setdefault(review["document_id"], []).append(review)
    return documents, reviews


def register_routes(owner_portal, db, owner_required, owner_csrf, verify_owner_csrf):
    def selected_dealer(conn, dealer_id):
        if not dealer_id or not 1 <= dealer_id <= 2_147_483_647:
            abort(404)
        row = conn.execute("SELECT id, name FROM dealers WHERE id=?", (dealer_id,)).fetchone()
        if row is None:
            abort(404)
        return row

    @owner_portal.get("/dealership-documents")
    @owner_required
    def wesell_dealer_documents_index():
        conn = db()
        dealer_id = request.args.get("dealer", type=int)
        q = request.args.get("q", "").strip()[:100]
        dealers = conn.execute("""
            SELECT d.id, d.name, COUNT(x.id) AS total,
                   COUNT(CASE WHEN x.status='pending' THEN 1 END) AS pending
            FROM dealers d LEFT JOIN wesell_dealer_documents x ON x.dealer_id=d.id
            WHERE LOWER(d.name) LIKE ?
            GROUP BY d.id, d.name ORDER BY LOWER(d.name), d.id
        """, (f"%{q.lower()}%",)).fetchall()
        selected = None
        documents = ()
        signed_agreements = ()
        reviews = {}
        if dealer_id is not None:
            selected = selected_dealer(conn, dealer_id)
            signed_agreements = conn.execute("""
                SELECT a.id, a.title
                FROM wesell_dealer_agreements a
                JOIN wesell_agreement_signed_pdfs s ON s.agreement_id=a.id
                WHERE a.dealer_id=? AND a.status='signed'
                ORDER BY a.sent_at DESC, a.id
            """, (dealer_id,)).fetchall()
            documents, reviews = document_records(conn, dealer_id)
        return private(render_template(
            "wesell/dealer_documents.html", dealers=dealers, selected=selected, documents=documents,
            types=DOCUMENT_TYPES, statuses=STATUSES, reviews=reviews, token=owner_csrf(), q=q,
            today=local_today(), signed_agreements=signed_agreements,
        ))

    @owner_portal.post("/dealership-documents/<int:dealer_id>/upload")
    @owner_required
    def wesell_dealer_documents_upload(dealer_id):
        if request.content_length is not None and request.content_length > MAX_PDF + 64 * 1024:
            abort(413, description="Choose a PDF that is 5 MB or smaller.")
        verify_owner_csrf()
        conn = db()
        selected_dealer(conn, dealer_id)
        back = url_for("owner_portal.wesell_dealer_documents_index", dealer=dealer_id)
        if request.form.get("return_to_dealer_file") == "1":
            back = url_for("owner_portal.wesell_dealer_file", dealer_id=dealer_id, _anchor="documents")
        kind = request.form.get("kind", "")
        expiry = request.form.get("expires_on", "")
        upload = request.files.get("pdf")
        try:
            expires_on = date.fromisoformat(expiry) if expiry else None
        except ValueError:
            flash("Enter a valid expiration date.")
            return redirect(back, code=303)
        if kind not in DOCUMENT_TYPES or not upload or not upload.filename.lower().endswith(".pdf"):
            flash("Select a document type and choose a PDF.")
            return redirect(back, code=303)
        data = upload.stream.read(MAX_PDF + 1)
        if len(data) > MAX_PDF:
            abort(413, description="Choose a PDF that is 5 MB or smaller.")
        try:
            if not data.startswith(b"%PDF-"):
                raise ValueError("PDF header missing")
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted or not reader.pages:
                raise ValueError("PDF must be readable and contain at least one page")
        except (PyPdfError, ValueError, OSError, RecursionError):
            flash("Choose a readable PDF without password protection.")
            return redirect(back, code=303)
        filename = (secure_filename(upload.filename[:-4])[:146] or "document") + ".pdf"
        conn.execute("""
            INSERT INTO wesell_dealer_documents (id, dealer_id, kind, filename, pdf, expires_on)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (uuid4().hex, dealer_id, kind, filename, data, expires_on))
        conn.commit()
        flash("Document uploaded for review.")
        return redirect(back, code=303)

    @owner_portal.get("/dealership-documents/<int:dealer_id>/<document_id>/pdf")
    @owner_required
    def wesell_dealer_documents_pdf(dealer_id, document_id):
        if not re.fullmatch(r"[a-f0-9]{32}", document_id):
            abort(404)
        row = db().execute("""
            SELECT filename, pdf FROM wesell_dealer_documents WHERE dealer_id=? AND id=?
        """, (dealer_id, document_id)).fetchone()
        if row is None:
            abort(404)
        return private(send_file(BytesIO(bytes(row["pdf"])), mimetype="application/pdf",
                                 download_name=row["filename"], as_attachment=True, max_age=0))

    @owner_portal.post("/dealership-documents/<int:dealer_id>/<document_id>/review")
    @owner_required
    def wesell_dealer_documents_review(dealer_id, document_id):
        verify_owner_csrf()
        if not re.fullmatch(r"[a-f0-9]{32}", document_id):
            abort(404)
        action = request.form.get("action")
        revision = request.form.get("revision", type=int)
        note = request.form.get("note", "").strip()
        if action not in ACTIONS or revision is None or not 0 <= revision < 2_147_483_647:
            abort(400)
        conn = db()
        row = conn.execute("""
            SELECT status, expires_on FROM wesell_dealer_documents WHERE dealer_id=? AND id=?
        """, (dealer_id, document_id)).fetchone()
        if row is None:
            abort(404)
        back = url_for("owner_portal.wesell_dealer_documents_index", dealer=dealer_id)
        if request.form.get("return_to_dealer_file") == "1":
            back = url_for("owner_portal.wesell_dealer_file", dealer_id=dealer_id, _anchor="documents")
        if len(note) > 500 or (action != "approve" and not note):
            flash("Enter a review reason of up to 500 characters.")
            return redirect(back, code=303)
        previous, next_status = ACTIONS[action]
        allowed = previous if isinstance(previous, tuple) else (previous,)
        if row["status"] not in allowed:
            flash("This document’s review status changed. Review the current status and try again.")
            return redirect(back, code=303)
        if action == "approve" and row["expires_on"] and row["expires_on"] < local_today():
            flash("Upload a current copy before approving an expired document.")
            return redirect(back, code=303)
        changed = conn.execute("""
            UPDATE wesell_dealer_documents SET status=?, revision=revision+1
            WHERE id=? AND dealer_id=? AND status=? AND revision=? RETURNING revision
        """, (next_status, document_id, dealer_id, row["status"], revision)).fetchone()
        if changed is None:
            flash("Another review was saved. Reload the document before trying again.")
            return redirect(back, code=303)
        conn.execute("""
            INSERT INTO wesell_dealer_document_reviews (document_id, revision, status, note)
            VALUES (?, ?, ?, ?)
        """, (document_id, changed["revision"], next_status, note))
        conn.commit()
        flash(f"Document marked {STATUSES[next_status].lower()}.")
        return redirect(back, code=303)
