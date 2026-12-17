"""Private Owner Portal file for a dealership and its marketplace records."""

import re

from flask import abort, flash, redirect, render_template, request, url_for

from wesell_agreement_editor import list_drafts
from wesell_dealer_agreements import STATES, timestamp
from wesell_dealer_documents import DOCUMENT_TYPES, STATUSES, document_records, local_today, private


REVIEW_LABELS = {
    "approve": "Approved",
    "reject": "Rejected",
    "revoke": "Approval revoked",
    "reapprove": "Reapproved",
}
PAGE_SIZE = 25


def register_routes(owner_portal, db, owner_required, owner_csrf):

    @owner_portal.post("/dealerships/<int:dealer_id>/file/drafts/<draft_id>/delete")
    @owner_required
    def wesell_delete_dealer_agreement_draft(dealer_id, draft_id):
        from we_sell_admin_portal import verify_csrf

        verify_csrf()
        if not 1 <= dealer_id <= 2_147_483_647 or not re.fullmatch(r"[a-f0-9]{32}", draft_id):
            abort(404)
        back = url_for("owner_portal.wesell_dealer_file", dealer_id=dealer_id, _anchor="agreements")
        conn = db()
        try:
            draft = conn.execute("""
                SELECT id FROM wesell_dealer_agreement_drafts
                WHERE id=? AND dealer_id=? AND agreement_id IS NULL
                FOR UPDATE
            """, (draft_id, dealer_id)).fetchone()
            if draft is None:
                conn.rollback()
                flash("This draft is no longer available for deletion.")
                return redirect(back, code=303)
            conn.execute("DELETE FROM wesell_agreement_word_pdf WHERE draft_id=?", (draft_id,))
            conn.execute("""
                DELETE FROM wesell_dealer_agreement_drafts
                WHERE id=? AND dealer_id=? AND agreement_id IS NULL
            """, (draft_id, dealer_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        flash("Agreement draft deleted.")
        return redirect(back, code=303)

    @owner_portal.get("/dealerships/<int:dealer_id>/file")
    @owner_required
    def wesell_dealer_file(dealer_id):
        if not 1 <= dealer_id <= 2_147_483_647:
            abort(404)
        conn = db()
        dealer = conn.execute("""
            SELECT d.id, d.wesell_inventory_feed_id, d.name, d.city, d.email, d.sales_phone, d.created_at, d.rejection_reason,
                   (SELECT u.name FROM users u WHERE u.dealer_id=d.id AND u.role='dealer'
                    ORDER BY u.id LIMIT 1) AS contact_name,
                   CASE WHEN d.approved=1 THEN 'Approved'
                        WHEN d.rejected_at IS NOT NULL THEN 'Rejected'
                        WHEN d.revoked_at IS NOT NULL THEN 'Revoked'
                        ELSE 'Pending' END AS status
            FROM dealers d WHERE d.id=?
        """, (dealer_id,)).fetchone()
        if dealer is None:
            abort(404)

        agreements = conn.execute("""
            SELECT id, title, term_months, sent_at, status
            FROM wesell_dealer_agreements
            WHERE dealer_id=? AND (owner_trashed_at IS NULL OR status IN ('signed', 'dealer_signed'))
            ORDER BY sent_at DESC, id
        """, (dealer_id,)).fetchall()
        documents, reviews = document_records(conn, dealer_id)
        history = conn.execute("""
            SELECT action, reason, created_at FROM wesell_dealer_review_history
            WHERE dealer_id=? ORDER BY id DESC
        """, (dealer_id,)).fetchall()
        inventory_page = request.args.get("inventory_page", 1, type=int)
        inquiry_page = request.args.get("inquiry_page", 1, type=int)
        if any(not 1 <= page <= 2_147_483_647 for page in (inventory_page, inquiry_page)):
            abort(404)
        inventory = conn.execute("""
            SELECT v.id, v.year, v.make, v.model, v.price,
                   CASE WHEN v.active=1 AND d.approved=1 AND d.payment_hold_invoice_id IS NULL THEN 'Active' ELSE 'Hidden' END AS status
            FROM vehicles v JOIN dealers d ON d.id=v.dealer_id
            WHERE v.dealer_id=? ORDER BY v.id DESC LIMIT ? OFFSET ?
        """, (dealer_id, PAGE_SIZE + 1, (inventory_page - 1) * PAGE_SIZE)).fetchall()
        inquiries = conn.execute("""
            SELECT l.id, u.name AS buyer, l.status, l.appointment_time, l.created_at
            FROM leads l LEFT JOIN users u ON u.id=l.buyer_id
            WHERE l.dealer_id=? ORDER BY l.id DESC LIMIT ? OFFSET ?
        """, (dealer_id, PAGE_SIZE + 1, (inquiry_page - 1) * PAGE_SIZE)).fetchall()
        return private(render_template(
            "wesell/dealer_file.html", selected=dealer, token=owner_csrf(),
            signed=[row for row in agreements if row["status"] == "signed"],
            open_agreements=[row for row in agreements if row["status"] != "signed"],
            drafts=list_drafts(conn, dealer_id), states=STATES, timestamp=timestamp,
            documents=documents, reviews=reviews, types=DOCUMENT_TYPES, statuses=STATUSES,
            today=local_today(), from_dealer_file=True, history=history, review_labels=REVIEW_LABELS,
            inventory=inventory[:PAGE_SIZE], inventory_page=inventory_page,
            more_inventory=len(inventory) > PAGE_SIZE,
            inquiries=inquiries[:PAGE_SIZE], inquiry_page=inquiry_page,
            more_inquiries=len(inquiries) > PAGE_SIZE,
        ))
