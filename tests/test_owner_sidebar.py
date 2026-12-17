"""Navigation regression checks without connecting to the production database."""
import ast
import re
import unittest
from pathlib import Path

from flask import Flask, g, render_template, render_template_string

ROOT = Path(__file__).resolve().parents[1]


def dashboard_template():
    tree = ast.parse((ROOT / "we_sell_admin_portal.py").read_text())
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                    and target.id == "ADMIN_DASHBOARD" for target in node.targets))


class OwnerNavigationTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__, template_folder=str(ROOT / "templates"),
                         static_folder=str(ROOT / "static"))
        self.app.secret_key = "local-test-only"
        endpoints = {
            "dashboard", "logout", "wesell_dealer_file", "wesell_dealer_documents_index",
            "wesell_agreements_index", "wesell_agreements_detail", "wesell_agreement_edit",
            "wesell_owner_dealer_billing", "dealership_inventory_sync", "inventory_sync_status",
            "dealership_policy_acceptance", "rental_agreements", "rental_agreement_edit",
            "compliance_documents", "insurance_policy_review", "screen_document",
            "rental_inventory_sync", "vehicle_rental_history", "rental_status_history",
            "commission_report", "reports", "website_messages", "employee_management", "staff_payment_reviews", "staff_hold_requests",
            "wesell_owner_dealer_account_deletions",
        }
        for endpoint in endpoints:
            self.app.add_url_rule("/" + endpoint, endpoint="owner_portal." + endpoint,
                                  view_func=lambda: "")

    def test_sidebar_selection(self):
        routes = {
            "/dashboard?tab=dealers": "Dealerships",
            "/dashboard?tab=sales": "Sales inventory",
            "/dashboard?tab=leads": "Inquiries &amp; appointments",
            "/wesell_dealer_file": "Dealerships",
            "/wesell_dealer_documents_index": "Dealerships",
            "/wesell_agreements_index": "Dealership Agreements",
            "/wesell_agreements_detail": "Dealership Agreements",
            "/wesell_agreement_edit": "Dealership Agreements",
            "/wesell_owner_dealer_billing": "Dealership Billing",
            "/dealership_inventory_sync": "Dealership Sync",
            "/dealership_policy_acceptance": "Policy Acceptance",
            "/rental_agreement_edit": "Rental Agreements",
            "/vehicle_rental_history": "Rental inventory",
            "/insurance_policy_review": "Company Verification",
            "/rental_inventory_sync": "Rental Sync",
            "/dashboard?tab=customers": "Customers",
            "/website_messages": "Website Messages",
        }
        for route, label in routes.items():
            with self.subTest(route=route), self.app.test_request_context(route):
                travel = route in ("/rental_agreement_edit", "/vehicle_rental_history", "/insurance_policy_review", "/rental_inventory_sync")
                g.ws_admin_division = "travelers" if travel else "cars"
                html = render_template("wesell/_owner_sidebar.html")
                self.assertEqual(html.count('id="ws-owner-sidebar"'), 1)
                self.assertIn(f'aria-current="page">{label}</a>', html)
                for top in ("Overview", "Reports", "Employee Management") + (("Rental Companies",) if travel else ("Dealerships", "Customer Section")):
                    self.assertIn(top, html)
                self.assertNotIn("Dealerships" if travel else "Rental Companies", html)

    def test_dashboard_workspace_content(self):
        for section, title, division in (("", "Department Directory", "cars"), ("dealerships", "Dealerships", "cars"),
                               ("", "Travelers overview", "travelers"), ("rentals", "Rental Companies", "travelers"), ("customers", "Customer Section", "cars")):
            with self.subTest(section=section), self.app.test_request_context("/dashboard?tab=overview&section=" + section):
                g.ws_admin_division = division
                html = render_template_string(dashboard_template(), tab="overview", stats={}, csrf="test")
                self.assertNotIn("Pending dealership approvals" if division == "travelers" else "Pending rental approvals", html)
                self.assertIn(f'id="ws-workspace-title">{title}</h1>', html)
                self.assertEqual(html.count('id="ws-owner-sidebar"'), 0 if division == "cars" and not section else 1)

    def test_cars_home_department_links(self):
        with self.app.test_request_context("/dashboard"):
            g.ws_admin_division = "cars"
            html = render_template_string(dashboard_template(), tab="overview", stats={}, csrf="test")
            for key, title in (("administration", "Administration"), ("sales", "Sales"),
                               ("finance", "Finance"), ("compliance", "Compliance"),
                               ("support", "Customer Support"), ("technology", "Technology")):
                self.assertIn(title, html)
                self.assertIn(f'href="/dashboard?tab=overview&amp;section=department-{key}"', html)
            for label in ("WE-SELL <b>LLC</b>", "Dealerships Admin Portal", "Enter department",
                          "Dealership partnerships, agreements and sales operations.", "Sign out"):
                self.assertIn(label, html)
            for hidden in ("admin@gowesell.com", "dealerships@gowesell.com", "finance@gowesell.com",
                           'class="dept-action"', "Employee management", "Search dealerships", "AUTHORIZED ACCESS",
                           'id="ws-owner-sidebar"'):
                self.assertNotIn(hidden, html)
            self.assertEqual(html.count('class="dept-card"'), 6)

    def test_directory_summary_uses_actual_database_counts(self):
        with self.app.test_request_context("/dashboard"):
            g.ws_admin_division = "cars"
            html = render_template_string(dashboard_template(), tab="overview", csrf="test",
                stats={"dealers": 12, "sales": 1234, "leads": 0},
                dealership_overview={"team": {"current_count": 8}, "finance": {"open_count": 4}})
            self.assertEqual(html.count('class="dept-summary-item"'), 5)
            for label, value in (("Dealerships", "12"), ("Vehicles", "1,234"),
                                 ("Employees", "8"), ("Buyer inquiries", "0"), ("Open invoices", "4")):
                self.assertIn(f'<strong class="dept-summary-value">{value}</strong><span class="dept-summary-label">{label}</span>', html)
            self.assertLess(html.index('class="dept-summary"'), html.index('class="dept-grid"'))
            self.assertEqual(html.count('class="dept-card"'), 6)

    def test_department_workspaces_preserve_options_and_mailboxes(self):
        departments = {
            "administration": ("Administration", "admin@gowesell.com", "/employee_management",
                "/dashboard?tab=dealers", "/dashboard?tab=dealers&amp;status=pending",
                "/wesell_owner_dealer_account_deletions", "/dashboard?tab=overview&amp;section=dealerships",
                "/reports", "https://travelers.gowesell.com/we-sell-admin/"),
            "sales": ("Sales", "dealerships@gowesell.com", "/wesell_agreements_index",
                "/dashboard?tab=sales", "/dashboard?tab=leads", "/reports?key=sales"),
            "finance": ("Finance", "finance@gowesell.com", "/wesell_owner_dealer_billing",
                "/staff_payment_reviews", "/staff_hold_requests", "/reports?key=invoices&amp;status=open",
                "/reports?key=invoices&amp;status=overdue", "/reports?key=invoices&amp;status=paid"),
            "compliance": ("Compliance", None, "/dashboard?tab=dealers&amp;status=pending",
                "/wesell_dealer_documents_index", "/dealership_policy_acceptance"),
            "support": ("Customer Support", None, "/dashboard?tab=customers", "/website_messages", "/dashboard?tab=leads"),
            "technology": ("Technology", None, "/dealership_inventory_sync"),
        }
        for key, (title, email, *links) in departments.items():
            with self.subTest(department=key), self.app.test_request_context(
                "/dashboard?tab=overview&section=department-" + key):
                g.ws_admin_division = "cars"
                html = render_template_string(dashboard_template(), tab="overview", csrf="test",
                    stats={"dealers": 17, "sales": 27, "leads": 31, "customers": 11, "pending_dealers": 2},
                    dealership_overview={"counts": {"approved": 16}, "signed_agreements": 23,
                                         "finance": {"open_count": 3, "overdue_count": 1}})
                self.assertIn(f'id="ws-workspace-title">{title} Department</h1>', html)
                self.assertIn('class="dept-back" href="/dashboard"', html)
                self.assertNotIn('id="ws-owner-sidebar"', html)
                self.assertNotIn('class="dept-card"', html)
                self.assertNotIn('class="dept-summary"', html)
                self.assertEqual(html.count('class="dept-action"'), len(links))
                for link in links:
                    self.assertIn('href="' + link + '"', html)
                for address in ("admin@gowesell.com", "dealerships@gowesell.com", "finance@gowesell.com"):
                    if email == address:
                        self.assertIn(address, html)
                        self.assertIn('href="https://outlook.office.com/mail/"', html)
                    else:
                        self.assertNotIn(address, html)
                if key == "sales":
                    for value in (16, 23, 27, 31):
                        self.assertIn(f"<strong>{value}</strong>", html)
                if key == "administration":
                    self.assertIn("Search dealerships", html)

    def test_populated_cars_overview(self):
        with self.app.test_request_context("/dashboard?tab=overview&section=dealerships"):
            g.ws_admin_division = "cars"
            html = render_template_string(dashboard_template(), tab="overview", csrf="test",
                stats={"dealers": 1000, "pending_dealers": 100, "sales": 5000,
                       "leads": 20, "appointments": 3, "customers": 300},
                dealership_overview={"counts": {"total": 1000, "approved": 800,
                    "pending": 100, "revoked": 50, "rejected": 50},
                    "finance": {"outstanding": 25000, "open_count": 3,
                        "overdue_count": 1, "marked_paid": 20000},
                    "recent": [{"id": 42, "name": "Sample Motors", "city": "San Diego",
                        "created_at": "2026-12-17", "status": "Approved"}]},
                billing_money=lambda cents: f"${cents/100:,.2f}")
            for label in ("1,000", "5,000", "$250.00", "$200.00", "Sample Motors",
                          "2026-12-17", "Search dealerships", "Recent registrations",
                          "status=overdue", "dealer_id=42", "Review applications (100)"):
                self.assertIn(label, html)
            self.assertNotIn("Rental Companies", html)
            self.assertIn('name="tab" value="dealers"', html)

    def test_optional_sidebar_only_on_authenticated_owner_pages(self):
        template = '{% if g.get("ws_owner_sidebar") %}{% include "wesell/_owner_sidebar.html" %}{% endif %}'
        with self.app.test_request_context("/wesell_agreements_index"):
            self.assertEqual(render_template_string(template), "")
            g.ws_owner_sidebar = True
            self.assertIn('id="ws-owner-sidebar"', render_template_string(template))

    def test_all_changed_templates_compile(self):
        with self.app.app_context():
            for name in ("dealer_file", "dealer_agreements", "dealer_documents",
                         "agreement_editor", "agreement_profile", "agreement_email_preview",
                         "rental_agreements", "_owner_sidebar", "employee_management", "_cars_admin_overview",
                         "_cars_admin_departments"):
                self.app.jinja_env.get_template(f"wesell/{name}.html")


if __name__ == "__main__":
    unittest.main()
