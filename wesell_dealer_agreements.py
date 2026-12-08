"""Private dealership agreement delivery, signatures and archive."""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
from secrets import compare_digest, token_urlsafe
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from flask import abort, flash, g, make_response, redirect, render_template, request, send_file, session, url_for

# WESELL_AGREEMENT_EDITOR_V1
# WESELL_AGREEMENT_DELIVERY_V1
from wesell_agreement_delivery import (
    AGREEMENT_STATUS, STAGES, agreement_deliveries, archive_signed_pdf, completed_pdf,
    deliver_after_commit, init_delivery, queue_delivery, retry_route,
)
from wesell_agreement_editor import init_draft_schema, list_drafts, register_editor
# WESELL_AGREEMENT_BROWSER_V1
from wesell_agreement_browser import install_browser_routes
import wesell_agreement_docusign as docusign

PLANS = {3: 1, 6: 1, 12: 2}
STATES = {
    "sent": "Awaiting dealership signature",
    "dealer_signed": "Awaiting WE-SELL signature",
    "signed": "Fully signed",
    "withdrawn": "Withdrawn",
}
CONSENT = (
    "I have reviewed this agreement, agree to sign electronically, and confirm "
    "that I am authorized to sign for the party named above."
)
MAX_PDF = 5 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS wesell_dealer_agreements (
    id TEXT PRIMARY KEY,
    dealer_id INTEGER NOT NULL REFERENCES dealers(id) ON DELETE RESTRICT,
    dealership_name TEXT NOT NULL,
    title TEXT NOT NULL,
    term_months INTEGER NOT NULL CHECK (term_months IN (3,6,12)),
    pdf BYTEA NOT NULL,
    pdf_sha256 TEXT NOT NULL CHECK (LENGTH(pdf_sha256) = 64),
    status TEXT NOT NULL CHECK (status IN ('sent','dealer_signed','signed','withdrawn')),
    sent_at TIMESTAMPTZ NOT NULL,
    dealer_signature TEXT,
    owner_signature TEXT,
    withdrawn_at TIMESTAMPTZ,
    CHECK ((status IN ('dealer_signed','signed')) = (dealer_signature IS NOT NULL)),
    CHECK ((status = 'signed') = (owner_signature IS NOT NULL)),
    CHECK ((status = 'withdrawn') = (withdrawn_at IS NOT NULL))
)
"""

SUMMARY = """
    id, dealer_id, dealership_name, title, term_months, pdf_sha256, status,
    sent_at, dealer_signature, owner_signature, withdrawn_at
"""

import wesell_agreement_expiration as expiration_notice

def init_schema(connect):
    conn = connect()
    try:
        conn.execute("SELECT pg_advisory_xact_lock(1179463205)")
        conn.execute(SCHEMA)
        # WESELL_DEALER_AGREEMENT_LIST_DELETE
        conn.execute("""
            ALTER TABLE wesell_dealer_agreements
            ADD COLUMN IF NOT EXISTS dealer_list_deleted_at TIMESTAMPTZ
        """)
        conn.execute("ALTER TABLE wesell_dealer_agreements ADD COLUMN IF NOT EXISTS owner_trashed_at TIMESTAMPTZ")
        init_draft_schema(conn)
        init_delivery(conn)
        expiration_notice.init_schema(conn)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS wesell_dealer_agreements_by_dealer
            ON wesell_dealer_agreements (dealer_id, sent_at DESC)
        """)
        conn.commit()
    finally:
        conn.close()


def now():
    return datetime.now(timezone.utc)


def timestamp(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    return value


def private(response):
    response = make_response(response)
    response.headers.update({
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })
    return response


def valid_text(field, maximum):
    value = " ".join(request.form.get(field, "").split())
    if not value or len(value) > maximum or any(ord(char) < 32 for char in value):
        abort(400, description=f"Provide a valid {field.replace('_', ' ')} (up to {maximum} characters).")
    return value


def signature(account, party):
    if request.form.get("consent") != "yes":
        abort(400, description="Confirm electronic signature and signing authority.")
    return json.dumps({
        "name": valid_text("signer_name", 120),
        "title": valid_text("signer_title", 100),
        "party": party,
        "account": account,
        "signed_at": timestamp(now()),
        "consent": CONSENT,
    }, ensure_ascii=False)


def decode_signatures(row):
    details = dict(row)
    for name in ("dealer_signature", "owner_signature"):
        if details[name]:
            details[name] = json.loads(details[name])
    return details


def packet(row, pdf):
    record = decode_signatures(row)
    text = [
        "WE-SELL electronic signature record",
        f"Agreement: {record['title']}",
        f"Agreement ID: {record['id']}",
        f"Dealership: {record['dealership_name']} (WE-SELL dealership #{record['dealer_id']})",
        f"Initial term: {record['term_months']} months with {PLANS[record['term_months']]} free months",
        f"Original PDF SHA-256: {record['pdf_sha256']}",
        f"Sent: {timestamp(record['sent_at'])}",
    ]
    for key in ("dealer_signature", "owner_signature"):
        entry = record[key]
        text.extend(["", f"Party: {entry['party']}", f"Signed by: {entry['name']}",
                     f"Title: {entry['title']}", f"Account: {entry['account']}",
                     f"Signed at: {entry['signed_at']}", f"Consent: {entry['consent']}"])
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("Agreement.pdf", pdf)
        archive.writestr("Signature-record.txt", "\n".join(text) + "\n")
    output.seek(0)
    return output


def register_routes(app, owner_portal, db, dealer_required, current_dealership,
                    owner_required, owner_csrf, verify_owner_csrf):
    # WESELL_AGREEMENT_AUTOFILL_V1
    register_editor(app, owner_portal, db, dealer_required, current_dealership,
                    owner_required, owner_csrf, verify_owner_csrf, private)

    retry_route(owner_portal, db, owner_required, verify_owner_csrf)
    expiration_notice.register(app, owner_portal, db, owner_required, verify_owner_csrf, private)
    install_browser_routes(app, owner_portal, db, private)
    docusign.register(app, db)

    def page(mode, **context):
        return private(render_template(
            "wesell/dealer_agreements.html", mode=mode, plans=PLANS, states=STATES,
            consent_text=CONSENT, timestamp=timestamp, **context,
        ))

    def read_agreement(agreement_id, dealer_id=None, include_pdf=False):
        if not re.fullmatch(r"[a-f0-9]{32}", agreement_id):
            abort(404)
        fields = SUMMARY + (", pdf" if include_pdf else "")
        scope = " AND dealer_id=? AND status<>'withdrawn'" if dealer_id is not None else ""
        params = (agreement_id,) if dealer_id is None else (agreement_id, dealer_id)
        row = db().execute(f"SELECT {fields} FROM wesell_dealer_agreements WHERE id=?{scope}", params).fetchone()
        if row is None:
            abort(404)
        return row

    def file_response(agreement_id, copy, dealer_id=None):
        row = read_agreement(agreement_id, dealer_id, include_pdf=True)
        pdf = bytes(row["pdf"])
        if sha256(pdf).hexdigest() != row["pdf_sha256"]:
            abort(500, description="The stored agreement failed its integrity check.")
        prefix = f"WE-SELL-Agreement-{agreement_id[:12]}"
        if copy == "pdf":
            return private(send_file(BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                                     download_name=f"{prefix}.pdf", max_age=0))
        if row["status"] != "signed":
            abort(404)
        if copy == "signed-pdf":
            try:
                complete = completed_pdf(db(), row)
            except Exception:
                abort(422, description="This agreement could not be converted. The signed archive is available.")
            return private(send_file(BytesIO(complete), mimetype="application/pdf", as_attachment=True,
                                     download_name=f"{prefix}-Signed.pdf", max_age=0))
        if copy != "signed":
            abort(404)
        return private(send_file(packet(row, pdf), mimetype="application/zip", as_attachment=True,
                                 download_name=f"{prefix}-Signed.zip", max_age=0))


    @owner_portal.get("/agreements/email-preview")
    @owner_required
    def wesell_agreements_email_preview():
        dealer_id = request.args.get("dealer", type=int)
        dealer_name = "Pro-Auto Signature"
        if dealer_id is not None:
            if not 1 <= dealer_id <= 2_147_483_647:
                abort(404)
            row = db().execute("SELECT name FROM dealers WHERE id=?", (dealer_id,)).fetchone()
            if row is None:
                abort(404)
            dealer_name = row["name"]
        return private(render_template("wesell/agreement_email_preview.html",
                                       preview_dealer_name=dealer_name, preview_dealer_id=dealer_id))

    @owner_portal.get("/agreements")
    @owner_required
    def wesell_agreements_index():
        search = request.args.get("q", "").strip()[:100]
        selected = request.args.get("dealer", type=int)
        trash = request.args.get("view") == "trash"
        dealers = db().execute("""
            SELECT d.id, d.name, COUNT(a.id) AS total,
                   SUM(CASE WHEN a.status='signed' THEN 1 ELSE 0 END) AS signed
            FROM dealers d LEFT JOIN wesell_dealer_agreements a ON a.dealer_id=d.id
                AND (a.owner_trashed_at IS NULL OR a.status IN ('signed', 'dealer_signed'))
            WHERE LOWER(d.name) LIKE ?
            GROUP BY d.id, d.name ORDER BY LOWER(d.name), d.id
        """, (f"%{search.lower()}%",)).fetchall()
        dealer = None
        records = ()
        if selected is not None:
            if not 1 <= selected <= 2_147_483_647:
                abort(404)
            dealer = db().execute("SELECT id, name FROM dealers WHERE id=?", (selected,)).fetchone()
            if not dealer:
                abort(404)
            records = db().execute(f"""
                SELECT {SUMMARY} FROM wesell_dealer_agreements
                WHERE dealer_id=?
                  AND (owner_trashed_at IS NOT NULL AND status IN ('sent', 'withdrawn'))=?
                ORDER BY sent_at DESC, id
            """, (selected, trash)).fetchall()
        drafts = list_drafts(db(), selected) if dealer is not None else ()
        return page("owner_list", dealers=dealers, selected=dealer, records=records,
                    search=search, token=owner_csrf(), drafts=drafts, trash=trash)


    # WESELL_AGREEMENT_TRASH_V1
    @owner_portal.post("/agreements/trash")
    @owner_required
    def wesell_agreements_trash():
        verify_owner_csrf()
        dealer_id = request.form.get("dealer", type=int)
        action = request.form.get("action")
        if not dealer_id or not 1 <= dealer_id <= 2_147_483_647:
            abort(400)
        if action not in {"trash", "restore"}:
            abort(400)

        identifiers = list(dict.fromkeys(request.form.getlist("agreement_id")))
        if any(not re.fullmatch(r"[a-f0-9]{32}", identifier) for identifier in identifiers):
            abort(400)

        conn = db()
        if not conn.execute("SELECT id FROM dealers WHERE id=?", (dealer_id,)).fetchone():
            abort(404)
        location = url_for("owner_portal.wesell_agreements_index", dealer=dealer_id,
                           q=request.form.get("q", "")[:100],
                           view="trash" if action == "restore" else None)
        if not identifiers:
            flash("Select at least one agreement.")
            return redirect(location, code=303)

        changed = conn.execute("""
            UPDATE wesell_dealer_agreements
            SET owner_trashed_at=?
            WHERE dealer_id=? AND id IN (""" + ", ".join("?" for _ in identifiers) + """)
              AND status IN ('sent', 'withdrawn')
              AND (owner_trashed_at IS NULL)=?
            RETURNING id
        """, (now() if action == "trash" else None, dealer_id, *identifiers,
              action == "trash")).fetchall()
        conn.commit()
        if changed:
            verb = "moved to Trash" if action == "trash" else "restored"
            flash(f"{len(changed)} agreement(s) {verb}.")
        if len(changed) != len(identifiers):
            flash("Some selected agreements were already moved or are no longer eligible.")
        return redirect(location, code=303)

    @owner_portal.post("/agreements")
    @owner_required
    def wesell_agreements_send():
        if request.content_length is not None and request.content_length > MAX_PDF + 64 * 1024:
            abort(413, description="Choose a PDF that is 5 MB or smaller.")
        verify_owner_csrf()
        dealer_id = request.form.get("dealer", type=int)
        plan = request.form.get("term_months", type=int)
        if not dealer_id or not 1 <= dealer_id <= 2_147_483_647 or plan not in PLANS:
            abort(400, description="Select a dealership and contract term.")
        if request.form.get("reviewed") != "yes":
            abort(400, description="Confirm that the completed PDF is for this dealership and plan.")
        upload = request.files.get("agreement")
        pdf = upload.stream.read(MAX_PDF + 1) if upload else b""
        if len(pdf) > MAX_PDF:
            abort(413, description="Choose a PDF that is 5 MB or smaller.")
        if not re.match(rb"%PDF-[12]\.\d", pdf) or not pdf.rstrip(b"\x00\t\r\n ").endswith(b"%%EOF"):
            abort(400, description="Export the completed agreement as a PDF and upload that file.")
        title = valid_text("title", 140)
        agreement_id = uuid4().hex
        conn = db()
        result = conn.execute("""
            INSERT INTO wesell_dealer_agreements
                (id, dealer_id, dealership_name, title, term_months, pdf, pdf_sha256, status, sent_at)
            SELECT ?, id, name, ?, ?, ?, ?, 'sent', ? FROM dealers WHERE id=?
            RETURNING id
        """, (agreement_id, title, plan, pdf, sha256(pdf).hexdigest(), now(), dealer_id)).fetchone()
        if not result:
            abort(404)
        queue_delivery(conn, agreement_id, "invite")
        conn.commit()
        deliver_after_commit(conn, agreement_id, "invite")
        flash("Agreement saved. Check the signing invitation status below.", "success")
        return redirect(url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id), code=303)

    @owner_portal.route("/agreements/<agreement_id>", methods=["GET", "POST"])
    @owner_required
    def wesell_agreements_detail(agreement_id):
        row = read_agreement(agreement_id)
        docusign_managed = docusign.manages(db(), agreement_id)
        if request.method == "POST":
            verify_owner_csrf()
            action = request.form.get("action")
            if docusign_managed:
                if action != "sync-docusign":
                    abort(409, description="Manage this signature request in Docusign.")
                conn = db()
                try:
                    docusign.sync_now(conn, agreement_id)
                    flash("Docusign status checked.", "success")
                except Exception as error:
                    conn.rollback()
                    message = str(error) if isinstance(error, ValueError) else "Docusign is unavailable. Try again shortly."
                    flash(message, "error")
                return redirect(url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id), code=303)
            conn = db()
            if action == "sign" and row["status"] == "dealer_signed":
                stamp = signature("WE-SELL Owner Portal", "WE-SELL contracting entity")
                query = """
                    UPDATE wesell_dealer_agreements SET status='signed', owner_signature=?
                    WHERE id=? AND status='dealer_signed' AND pdf_sha256=? RETURNING id
                """
                value = stamp
            elif action == "withdraw" and row["status"] == "sent":
                query = """
                    UPDATE wesell_dealer_agreements SET status='withdrawn', withdrawn_at=?
                    WHERE id=? AND status='sent' AND pdf_sha256=? RETURNING id
                """
                value = now()
            else:
                abort(409, description="This agreement’s status changed. Reopen it to continue.")
            result = conn.execute(query, (value, agreement_id, request.form.get("pdf_sha256", ""))).fetchone()
            if not result:
                abort(409, description="This agreement changed. Reopen it to continue.")
            if action == "sign":
                try:
                    archive_signed_pdf(conn, read_agreement(agreement_id, include_pdf=True))
                except Exception:
                    conn.rollback()
                    abort(422, description="The signed PDF could not be saved. Reopen the agreement and try again.")
                queue_delivery(conn, agreement_id, "complete")
            conn.commit()
            if action == "sign":
                deliver_after_commit(conn, agreement_id, "complete")
            message = "Both signatures are saved. See signed-copy email status below."
            if action == "withdraw":
                message = "Agreement withdrawn."
            flash(message, "success")
            return redirect(url_for("owner_portal.wesell_agreements_detail", agreement_id=agreement_id), code=303)
        schedule = expiration_notice.get_schedule(db(), agreement_id) if row['status'] == 'signed' else None
        return page("owner_detail", agreement=decode_signatures(row), token=owner_csrf(),
                    expiration=schedule, expiration_today=expiration_notice.local_today(),
                    expiration_lead=expiration_notice.LEAD_DAYS[row['term_months']],
                    deliveries=agreement_deliveries(db(), agreement_id), stages=STAGES, stage_states=AGREEMENT_STATUS,
                    docusign_managed=docusign_managed)

    @owner_portal.get("/agreements/<agreement_id>/<copy>")
    @owner_required
    def wesell_agreements_file(agreement_id, copy):
        return file_response(agreement_id, copy)

    @app.get("/dealer/agreements")
    @dealer_required
    def wesell_dealer_agreements():
        dealer = current_dealership()
        records = db().execute(f"""
            SELECT {SUMMARY} FROM wesell_dealer_agreements
            WHERE dealer_id=? AND status<>'withdrawn'
              AND (status<>'sent' OR dealer_list_deleted_at IS NULL)
            ORDER BY sent_at DESC, id
        """, (dealer["id"],)).fetchall()
        if not session.get("csrf"):
            session["csrf"] = token_urlsafe(32)
        return page("dealer_list", records=records, selected=dealer, token=session["csrf"])

    @app.post("/dealer/agreements/<agreement_id>/delete-from-list")
    @dealer_required
    def wesell_dealer_agreement_delete_from_list(agreement_id):
        if not re.fullmatch(r"[a-f0-9]{32}", agreement_id):
            abort(404)
        expected = session.get("csrf", "")
        submitted = request.form.get("csrf", "")
        if not expected or not compare_digest(expected.encode("utf-8"), submitted.encode("utf-8")):
            abort(400, description="Invalid form token. Refresh the page to try again.")

        dealer = current_dealership()
        conn = db()
        removed = conn.execute("""
            UPDATE wesell_dealer_agreements
            SET dealer_list_deleted_at=CURRENT_TIMESTAMP
            WHERE id=? AND dealer_id=? AND status='sent'
              AND dealer_list_deleted_at IS NULL
            RETURNING id
        """, (agreement_id, dealer["id"])).fetchone()
        conn.commit()

        if removed:
            flash("Agreement removed from this list.", "success")
        else:
            flash("This agreement is no longer available to delete from the list.", "error")
        return private(redirect(url_for("wesell_dealer_agreements"), code=303))


    @app.route("/dealer/agreements/<agreement_id>", methods=["GET", "POST"])
    @dealer_required
    def wesell_dealer_agreement(agreement_id):
        dealer = current_dealership()
        row = read_agreement(agreement_id, dealer["id"])
        docusign_managed = docusign.manages(db(), agreement_id)
        if request.method == "POST":
            if docusign_managed:
                abort(409, description="Open the Docusign email to sign.")
            expected = session.get("csrf", "")
            submitted = request.form.get("csrf", "")
            if not expected or not compare_digest(expected.encode("utf-8"), submitted.encode("utf-8")):
                abort(400, description="Invalid form token. Refresh the page to try again.")
            if row["status"] != "sent":
                abort(409, description="This agreement’s status changed. Reopen it to continue.")
            user = g.user
            stamp = signature(f"{user['email']} (WE-SELL user #{user['id']})", row["dealership_name"])
            conn = db()
            result = conn.execute("""
                UPDATE wesell_dealer_agreements SET status='dealer_signed', dealer_signature=?
                WHERE id=? AND dealer_id=? AND status='sent' AND pdf_sha256=? RETURNING id
            """, (stamp, agreement_id, dealer["id"], request.form.get("pdf_sha256", ""))).fetchone()
            if not result:
                abort(409, description="This agreement changed. Reopen it to continue.")
            queue_delivery(conn, agreement_id, "review")
            conn.commit()
            deliver_after_commit(conn, agreement_id, "review")
            flash("Your signature is saved. The agreement is awaiting WE-SELL’s signature.", "success")
            return redirect(url_for("wesell_dealer_agreement", agreement_id=agreement_id), code=303)
        if not session.get("csrf"):
            session["csrf"] = token_urlsafe(32)
        return page("dealer_detail", agreement=decode_signatures(row), token=session["csrf"],
                    docusign_managed=docusign_managed)
    
    @app.get("/dealer/agreements/<agreement_id>/<copy>")
    @dealer_required
    def wesell_dealer_agreement_file(agreement_id, copy):
        return file_response(agreement_id, copy, current_dealership()["id"])
