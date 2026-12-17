"""Read-only Cars Admin dashboard data; no billing or approval mutations."""


def load_dealership_overview(conn, today):
    status = """CASE WHEN approved=1 THEN 'Approved'
                     WHEN rejected_at IS NOT NULL THEN 'Rejected'
                     WHEN revoked_at IS NOT NULL THEN 'Revoked'
                     ELSE 'Pending' END"""
    counts = conn.execute(f"""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE state='Approved') AS approved,
               COUNT(*) FILTER (WHERE state='Pending') AS pending,
               COUNT(*) FILTER (WHERE state='Rejected') AS rejected,
               COUNT(*) FILTER (WHERE state='Revoked') AS revoked
        FROM (SELECT {status} AS state FROM dealers) states
    """).fetchone()
    recent = conn.execute(f"""
        SELECT id, name, city, created_at, {status} AS status
        FROM dealers ORDER BY id DESC LIMIT 6
    """).fetchall()
    finance = conn.execute("""
        SELECT COUNT(*) FILTER (WHERE status='open') AS open_count,
               COUNT(*) FILTER (WHERE status='open' AND due_on < ?) AS overdue_count,
               COALESCE(SUM(amount_cents) FILTER (WHERE status='open'), 0) AS outstanding,
               COALESCE(SUM(amount_cents) FILTER (WHERE status='paid'), 0) AS marked_paid
        FROM wesell_dealer_invoices
    """, (today,)).fetchone()
    return {"counts": counts, "recent": recent, "finance": finance}
