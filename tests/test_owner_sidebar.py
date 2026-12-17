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
        for section, title, division in (("", "WE-SELL Dealerships Admin Portal", "cars"), ("dealerships", "Dealerships", "cars"),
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
            for label in ("admin@gowesell.com", "dealerships@gowesell.com", "finance@gowesell.com",
                          "Administration", "Sales", "Finance", "Compliance",
                          "Customer Support", "Technology", "Business performance", "Reports",
                          "Switch to Travelers Admin", "Search dealerships", "Sign out"):
                self.assertIn(label, html)
            for href in ("/employee_management", "/dashboard?tab=dealers",
                         "/wesell_agreements_index", "/dashboard?tab=sales",
                         "/dashboard?tab=leads", "/wesell_owner_dealer_billing",
                         "/wesell_dealer_documents_index", "/dealership_policy_acceptance",
                         "/dashboard?tab=customers", "/website_messages",
                         "/dealership_inventory_sync", "/wesell_owner_dealer_account_deletions",
                         "/dashboard?tab=overview&amp;section=dealerships", "/reports"):
                self.assertIn('href="' + href, html)
            self.assertNotIn('id="ws-owner-sidebar"', html)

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
