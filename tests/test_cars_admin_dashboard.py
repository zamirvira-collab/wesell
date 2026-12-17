"""Read-only dashboard analytics with isolated fixtures, no production records."""
import sqlite3
import unittest
from datetime import date

from wesell_admin_dashboard import load_dealership_overview


class CarsAdminDashboardTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE dealers (id INTEGER PRIMARY KEY, name TEXT, city TEXT,
                created_at TEXT, approved INTEGER, rejected_at TEXT, revoked_at TEXT);
            CREATE TABLE wesell_dealer_invoices (amount_cents INTEGER, status TEXT, due_on DATE);
            CREATE TABLE wesell_dealer_documents (status TEXT);
            CREATE TABLE wesell_employee_roster (division TEXT, role TEXT, archived_at TEXT);
        """)

    def tearDown(self):
        self.conn.close()

    def test_empty_dashboard(self):
        data = load_dealership_overview(self.conn, date(2026, 12, 17))
        self.assertEqual(dict(data["counts"]), {"total": 0, "approved": 0,
            "pending": 0, "rejected": 0, "revoked": 0})
        self.assertEqual(data["recent"], [])
        self.assertEqual(data["team"]["current_count"], 0)
        self.assertEqual(data["compliance"]["pending_documents"], 0)
        self.assertEqual(dict(data["finance"]), {"open_count": 0, "overdue_count": 0,
            "outstanding": 0, "marked_paid": 0})

    def test_large_directory_and_invoice_summary(self):
        self.conn.executemany("INSERT INTO dealers VALUES (?, ?, ?, ?, ?, ?, ?)", [
            (i, f"Dealer {i}", "San Diego", "2026-12-17", int(i <= 8000),
             "2026-12-17" if 9000 < i <= 9500 else None,
             "2026-12-17" if i > 9500 else None)
            for i in range(1, 10001)])
        self.conn.executemany("INSERT INTO wesell_dealer_invoices VALUES (?, ?, ?)", [
            (25000, "open", "2026-12-16"), (10000, "open", "2026-12-17"),
            (5000, "open", "2027-01-01"), (20000, "paid", "2026-12-16"),
            (40000, "void", "2026-12-16")])
        self.conn.executemany("INSERT INTO wesell_dealer_documents VALUES (?)", [("pending",),("approved",)])
        self.conn.executemany("INSERT INTO wesell_employee_roster VALUES (?,?,?)", [
            ("cars","sales",None),("cars","finance",None),("travelers","sales",None),("cars","sales","2026-12-16")])
        data = load_dealership_overview(self.conn, date(2026, 12, 17))
        self.assertEqual(data["team"]["current_count"], 2)
        self.assertEqual(data["compliance"]["pending_documents"], 1)
        self.assertEqual(dict(data["counts"]), {"total": 10000, "approved": 8000,
            "pending": 1000, "rejected": 500, "revoked": 500})
        self.assertEqual([d["id"] for d in data["recent"]], list(range(10000, 9994, -1)))
        self.assertEqual(dict(data["finance"]), {"open_count": 3, "overdue_count": 1,
            "outstanding": 40000, "marked_paid": 20000})

if __name__ == "__main__":
    unittest.main()
