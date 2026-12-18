"""Navigation regression checks without connecting to the production database."""
import ast
import re
import unittest
from pathlib import Path

from flask import Flask, g, render_template, render_template_string, session
from markupsafe import Markup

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
            "wesell_owner_dealer_account_deletions", "marketing_workspace",
        }
        for endpoint in endpoints:
            self.app.add_url_rule("/" + endpoint, endpoint="owner_portal." + endpoint,
                                  view_func=lambda: "")

    def test_sidebar_replaced_with_department_trail(self):
        routes = {
            "/dashboard?tab=dealers": ("dealerships", "Dealerships"),
            "/dashboard?tab=sales": ("dealerships", "Vehicle inventory"),
            "/dashboard?tab=leads": ("sales", "Inquiries &amp; appointments"),
            "/wesell_dealer_file": ("dealerships", "Dealership file"),
            "/wesell_dealer_documents_index": ("compliance", "Dealership documents"),
            "/wesell_agreements_index": ("dealerships", "Dealership agreements"),
            "/wesell_agreements_detail": ("dealerships", "Dealership agreements"),
            "/wesell_agreement_edit": ("dealerships", "Dealership agreements"),
            "/wesell_owner_dealer_billing": ("finance", "Dealership billing"),
            "/dealership_inventory_sync": ("technology", "Dealership sync"),
            "/dealership_policy_acceptance": ("compliance", "Policy acceptance"),
            "/dashboard?tab=customers": ("support", "Customers"),
            "/website_messages": ("support", "Website messages"),
            "/reports?key=invoices": ("finance", "Reports"),
            "/reports?key=sales": ("dealerships", "Reports"),
            "/reports?key=agreements": ("dealerships", "Reports"),
            "/reports?key=inquiries": ("sales", "Reports"),
            "/staff_payment_reviews": ("finance", "Payment verification"),
            "/staff_hold_requests": ("finance", "Payment holds"),
            "/wesell_owner_dealer_account_deletions": ("dealerships", "Account deletion requests"),
            "/marketing_workspace": ("marketing", "Marketing budget"),
            "/marketing_workspace?view=campaigns": ("marketing", "WE-SELL campaigns"),
            "/marketing_workspace?view=advertisers": ("marketing", "Advertising partners"),
        }
        for route, (department, label) in routes.items():
            with self.subTest(route=route), self.app.test_request_context(route):
                g.ws_admin_division = "cars"
                session["owner_csrf"] = "fixture-owner-csrf"
                html = render_template("wesell/_owner_sidebar.html")
                self.assertNotIn('id="ws-owner-sidebar"', html)
                self.assertEqual(html.count('id="ws-cars-admin-shell"'), 1)
                self.assertIn(f'aria-current="page">{label}</span>', html)
                self.assertIn(f'href="/dashboard?tab=overview&amp;section=department-{department}"', html)
                self.assertIn('href="/dashboard">Department Directory</a>', html)
                self.assertIn('method="post" action="/logout"', html)
                self.assertIn('name="csrf" value="fixture-owner-csrf"', html)
                self.assertNotIn("Rental Companies", html)

    def test_travelers_retains_sidebar_selection(self):
        for route, label in {
            "/rental_agreement_edit": "Rental Agreements",
            "/vehicle_rental_history": "Rental inventory",
            "/insurance_policy_review": "Company Verification",
            "/rental_inventory_sync": "Rental Sync",
        }.items():
            with self.subTest(route=route), self.app.test_request_context(route):
                g.ws_admin_division = "travelers"
                html = render_template("wesell/_owner_sidebar.html")
                self.assertEqual(html.count('id="ws-owner-sidebar"'), 1)
                self.assertIn(f'aria-current="page">{label}</a>', html)
                for top in ("Overview", "Reports", "Employee Management", "Rental Companies"):
                    self.assertIn(top, html)
                self.assertNotIn("Dealerships", html)

    def render_billing_fixture(self):
        tree = ast.parse((ROOT / "app.py").read_text())
        invoice_template = next(ast.literal_eval(node.value) for node in tree.body
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name)
                and t.id == "_WESELL_OWNER_BILLING_HTML" for t in node.targets))
        money = lambda cents: f"${cents/100:,.2f}"
        session["owner_csrf"] = "fixture-owner-csrf"
        g.ws_admin_division = "cars"
        invoice_content = Markup(render_template_string(invoice_template,
            dealers=[{"id": 1, "name": "Sample dealership"}], dealer_id=1,
            invoices=[{"id": 3, "number": "INV-001", "amount_cents": 123400,
                       "status": "open", "description": "Sample invoice", "due_on": "2026-12-31"}],
            page=1, more=False, owner_csrf="fixture-owner-csrf", today="2026-12-17", money=money))
        return render_template_string(dashboard_template(), tab="dealership_billing",
            billing={"open_invoices": 1, "invoice_balance": 123400}, billing_money=money,
            invoice_content=invoice_content, csrf="fixture-owner-csrf")

    def test_billing_page_preserves_invoice_controls(self):
        with self.app.test_request_context("/wesell_owner_dealer_billing"):
            html = self.render_billing_fixture()
            self.assertNotIn('id="ws-owner-sidebar"', html)
            self.assertNotIn("WE-SELL Cars Admin", html)
            self.assertEqual(html.count('id="ws-cars-admin-shell"'), 1)
            self.assertIn('href="/reports?key=invoices">Invoice report</a>', html)
            self.assertIn("$1,234.00", html)
            for label in ("Open invoices", "Finance email", "Add invoice record", "INV-001",
                          "View invoices", "Mark paid", "Void invoice record"):
                self.assertIn(label, html)
            for action in ("create", "paid", "void"):
                self.assertIn(f'name="action" value="{action}"', html)
            self.assertGreaterEqual(html.count('name="csrf" value="fixture-owner-csrf"'), 3)

    def test_finance_owner_pages_use_corporate_header(self):
        for template, route in (("staff_payment_reviews", "/staff_payment_reviews"),
                                ("staff_hold_requests", "/staff_hold_requests")):
            with self.app.test_request_context(route):
                g.ws_admin_division = "cars"
                g.ws_owner_sidebar = True
                html = render_template("wesell/" + template + ".html",
                    reviews=[], ready=True, status="pending", view="pending", page=1, more=False, csrf="test")
                self.assertEqual(html.count('id="ws-cars-admin-shell"'), 1)
                self.assertNotIn("Employee Portal</strong>", html)
                self.assertIn('section=department-finance', html)
                self.assertIn("Pending", html)

    def test_dashboard_workspace_content(self):
        for section, title, division in (("", "Department Directory", "cars"), ("dealerships", "Dealerships", "cars"),
                               ("", "Travelers overview", "travelers"), ("rentals", "Rental Companies", "travelers"), ("customers", "Customer Section", "cars")):
            with self.subTest(section=section), self.app.test_request_context("/dashboard?tab=overview&section=" + section):
                g.ws_admin_division = division
                html = render_template_string(dashboard_template(), tab="overview", stats={}, csrf="test")
                self.assertNotIn("Pending dealership approvals" if division == "travelers" else "Pending rental approvals", html)
                self.assertIn(f'id="ws-workspace-title">{title}</h1>', html)
                self.assertEqual(html.count('id="ws-owner-sidebar"'), 0 if division == "cars" else 1)
                self.assertEqual(html.count('id="ws-cars-admin-shell"'), 1 if division == "cars" and section else 0)

    def test_cars_home_department_links(self):
        with self.app.test_request_context("/dashboard"):
            g.ws_admin_division = "cars"
            html = render_template_string(dashboard_template(), tab="overview", stats={}, csrf="test")
            for key, title in (("administration", "Administration"), ("sales", "Sales"),
                               ("finance", "Finance"), ("compliance", "Compliance"),
                               ("support", "Customer Support"), ("technology", "Technology"),
                               ("marketing", "Marketing"), ("dealerships", "Dealerships")):
                self.assertIn(title, html)
                self.assertIn(f'href="/dashboard?tab=overview&amp;section=department-{key}"', html)
            for label in ("WE-SELL <b>LLC</b>", "Dealerships Admin Portal", "Enter department",
                          "Buyer inquiries, appointments and sales activity.", "Sign out"):
                self.assertIn(label, html)
            for hidden in ("admin@gowesell.com", "dealerships@gowesell.com", "finance@gowesell.com",
                           'class="dept-action"', "Employee management", "Search dealerships", "AUTHORIZED ACCESS",
                           'id="ws-owner-sidebar"'):
                self.assertNotIn(hidden, html)
            self.assertEqual(html.count('class="dept-card"'), 8)
            order = ["administration", "dealerships", "sales", "finance", "compliance",
                     "marketing", "support", "technology"]
            positions = [html.index(f'section=department-{key}') for key in order]
            self.assertEqual(positions, sorted(positions))

    def test_report_directory_grouped_by_department(self):
        tree = ast.parse((ROOT / "wesell_owner_reports.py").read_text())
        groups = next(ast.literal_eval(node.value) for node in tree.body
                      if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name)
                         and t.id == "GROUPS" for t in node.targets))
        self.assertEqual(dict(groups), {
            "Dealerships": ("dealerships", "agreements", "sales"),
            "Sales": ("inquiries",),
            "Finance": ("invoices",),
            "Customer Support": ("customers",),
            "Rental Companies": ("rentals", "fleet", "compliance", "commissions", "payments"),
        })
        keys = [key for _, grouped in groups for key in grouped]
        self.assertEqual(len(keys), len(set(keys)))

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
            self.assertEqual(html.count('class="dept-card"'), 8)

    def test_department_workspaces_preserve_options_and_mailboxes(self):
        departments = {
            "administration": ("Administration", "admin@gowesell.com", "/employee_management",
                "/reports", "https://travelers.gowesell.com/we-sell-admin/"),
            "sales": ("Sales", "dealerships@gowesell.com", "/dashboard?tab=leads", "/reports?key=inquiries"),
            "finance": ("Finance", "finance@gowesell.com", "/wesell_owner_dealer_billing",
                "/staff_payment_reviews", "/staff_hold_requests", "/reports?key=invoices&amp;status=open",
                "/reports?key=invoices&amp;status=overdue", "/reports?key=invoices&amp;status=paid"),
            "compliance": ("Compliance", None, "/wesell_dealer_documents_index", "/dealership_policy_acceptance"),
            "support": ("Customer Support", None, "/dashboard?tab=customers", "/website_messages", "/reports?key=customers"),
            "technology": ("Technology", None, "/dealership_inventory_sync"),
            "marketing": ("Marketing", None, "/", "/dealerships/results", "/dealers/all",
                "/marketing_workspace?view=budget", "/marketing_workspace?view=campaigns", "/marketing_workspace?view=advertisers",
                "/dashboard?tab=overview&amp;section=department-finance", "/dashboard?tab=overview&amp;section=department-sales"),
            "dealerships": ("Dealerships", "dealerships@gowesell.com", "/dashboard?tab=dealers",
                "/dashboard?tab=dealers&amp;status=pending", "/dashboard?tab=overview&amp;section=dealerships",
                "/wesell_agreements_index", "/dashboard?tab=sales", "/wesell_owner_dealer_account_deletions",
                "/reports?key=dealerships", "/reports?key=agreements", "/reports?key=sales",
                "/dashboard?tab=overview&amp;section=department-finance",
                "/dashboard?tab=overview&amp;section=department-compliance",
                "/dashboard?tab=overview&amp;section=department-technology",
                "/dashboard?tab=overview&amp;section=department-sales"),
        }
        for key, (title, email, *links) in departments.items():
            with self.subTest(department=key), self.app.test_request_context(
                "/dashboard?tab=overview&section=department-" + key):
                g.ws_admin_division = "cars"
                html = render_template_string(dashboard_template(), tab="overview", csrf="test",
                    stats={"dealers": 17, "sales": 27, "leads": 31, "appointments": 5, "customers": 11, "pending_dealers": 2},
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
                    for value in (31, 5):
                        self.assertIn(f"<strong>{value}</strong>", html)
                if key == "dealerships":
                    self.assertIn("Search dealerships", html)
                    self.assertIn("Related departments", html)
                else:
                    self.assertNotIn("Search dealerships", html)
                if key == "marketing":
                    for value in (11, 31, 16):
                        self.assertIn(f"<strong>{value}</strong>", html)
                if key == "dealerships":
                    for value in (17, 16, 2, 27, 23):
                        self.assertIn(f"<strong>{value}</strong>", html)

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
                          "section=department-finance", "dealer_id=42", "Review applications (100)"):
                self.assertIn(label, html)
            self.assertNotIn("Rental Companies", html)
            self.assertIn('name="tab" value="dealers"', html)

    def test_optional_sidebar_only_on_authenticated_owner_pages(self):
        template = '{% if g.get("ws_owner_sidebar") %}{% include "wesell/_owner_sidebar.html" %}{% endif %}'
        with self.app.test_request_context("/wesell_agreements_index"):
            self.assertEqual(render_template_string(template), "")
            g.ws_owner_sidebar = True
            g.ws_admin_division = "cars"
            self.assertIn('id="ws-cars-admin-shell"', render_template_string(template))
            g.ws_admin_division = "travelers"
            self.assertIn('id="ws-owner-sidebar"', render_template_string(template))

    def test_all_changed_templates_compile(self):
        with self.app.app_context():
            for name in ("dealer_file", "dealer_agreements", "dealer_documents",
                         "agreement_editor", "agreement_profile", "agreement_email_preview",
                         "rental_agreements", "_owner_sidebar", "employee_management", "_cars_admin_overview",
                         "_cars_admin_departments", "_cars_admin_shell", "_travel_admin_sidebar", "staff_base", "marketing_workspace"):
                self.app.jinja_env.get_template(f"wesell/{name}.html")


if __name__ == "__main__":
    unittest.main()
