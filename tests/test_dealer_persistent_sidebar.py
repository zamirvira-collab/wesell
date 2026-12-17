"""Dealership navigation tests; no live database or deployment required."""
import ast
import unittest
from pathlib import Path
from urllib.parse import urlencode
from flask import Flask, g, request, render_template, render_template_string

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ast.parse((ROOT / "app.py").read_text())


def assignment(name):
    return next(ast.literal_eval(n.value) for n in SOURCE.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))


class FakeConnection:
    def execute(self, query, params):
        assert "SELECT approved FROM dealers" in query and params == (42,)
        return self

    def fetchone(self):
        return {"approved": 1}


def nav_context():
    node = next(n for n in SOURCE.body if isinstance(n, ast.FunctionDef)
                and n.name == "_wesell_dealer_navigation_context")
    node.decorator_list = []
    scope = {"g": g, "request": request, "db": FakeConnection}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<nav-context>", "exec"), scope)
    return scope[node.name]()


class DealerSidebarTests(unittest.TestCase):
    PAGES = {
        "dealer_pricing": ("wesell_dealer_pricing", "Pricing &amp; Fees"),
        "settings": ("dealer_profile", "Dealership Settings"),
        "leads": ("lead_detail", "Buyer leads"),
        "invoice": ("wesell_dealer_invoice", "Billing"),
        "agreements": ("wesell_dealer_agreements", "Agreements"),
        "agreement_detail": ("wesell_dealer_agreement", "Agreements"),
        "agreement_profile": ("wesell_dealer_agreement_profile", "Agreements"),
        "policies": ("wesell_dealer_policies", "Dealership Policies"),
        "privacy": ("wesell_dealers_privacy", "WE-SELL Dealers Privacy Policy"),
        "deletion": ("wesell_dealer_delete_account", "Account deletion"),
        "add_vehicle": ("add_vehicle", "Inventory"),
        "shopper_details": ("wesell_shopper_details", "Inventory"),
    }

    def setUp(self):
        self.app = Flask(__name__, template_folder=str(ROOT / "templates"))
        self.app.secret_key = "test-only"
        for endpoint, _ in self.PAGES.values():
            self.app.add_url_rule("/" + endpoint, endpoint=endpoint, view_func=lambda: "")
        self.app.add_url_rule("/dealer", endpoint="dealer_dashboard", view_func=lambda: "")
        self.app.add_url_rule("/public/<int:dealer_id>", endpoint="dealer_inventory", view_func=lambda: "")
        # Test the actual markup without creating every unrelated public-site route.
        self.app.jinja_env.globals.update(
            is_travelers=lambda: False,
            url_for=lambda endpoint, **params: "/" + endpoint + ("?" + urlencode(params) if params else ""),
        )

    def test_all_private_menu_options_and_selection(self):
        for endpoint, label in self.PAGES.values():
            with self.subTest(endpoint=endpoint), self.app.test_request_context("/" + endpoint):
                g.user = {"role": "dealer", "dealer_id": 42}
                html = render_template("_ws_dealer_standalone_sidebar.html", **nav_context())
                self.assertEqual(html.count('aria-label="Dealership navigation"'), 1)
                self.assertIn(f'aria-current="page">{label}</a>', html)
                for menu in ("Overview", "Inventory", "View Public Inventory", "Pricing &amp; Fees",
                             "Buyer leads", "Reports", "Dealer Studio", "Dealership Settings",
                             "Team Access", "Billing", "Agreements", "More dealer tools",
                             "Dealership Policies", "Privacy Policy", "Dealership Support", "Account deletion"):
                    self.assertIn(menu, html)
                self.assertIn('target="_blank"', html)

    def test_staff_and_public_navigation_unchanged(self):
        with self.app.test_request_context("/lead_detail"):
            g.user = {"role": "dealer", "dealer_id": 42}
            g.wesell_staff = True
            html = render_template("_ws_dealer_standalone_sidebar.html", **nav_context())
            for owner_only in ("Pricing &amp; Fees", "Team Access", "Dealership Settings", "Agreements"):
                self.assertNotIn(owner_only, html)
            self.assertIn("Buyer leads", html)
        with self.app.test_request_context("/public/42"):
            g.user = {"role": "dealer", "dealer_id": 42}
            self.assertFalse(nav_context()["wesell_dealer_sidebar_page"])
        with self.app.test_request_context("/wesell_dealers_privacy"):
            g.user = {"role": "buyer", "dealer_id": None}
            self.assertEqual(nav_context(), {})

    def test_base_back_link_removed_sidebar_once(self):
        with self.app.test_request_context("/wesell_dealer_pricing"):
            g.user = {"role": "dealer", "dealer_id": 42}
            html = render_template("base.html", **nav_context())
            self.assertEqual(html.count('aria-label="Dealership navigation"'), 1)
            self.assertNotIn("Back to Dealership overview", html)
        with self.app.test_request_context("/dealer?view=manage"):
            g.user = {"role": "dealer", "dealer_id": 42}
            html = render_template("base.html", **nav_context())
            self.assertNotIn('aria-label="Dealership navigation"', html)

    def test_showroom_return_button_only_for_dealer_preview(self):
        with self.app.test_request_context("/public/42"):
            g.user = {"role": "dealer", "dealer_id": 42}
            html = render_template("base.html", **nav_context())
            self.assertIn('class="ws-dealer-compact-return ws-dealer-showroom-return"', html)
            self.assertIn('href="/dealer_dashboard?view=inventory"', html)
            self.assertIn("Back to Dealer Inventory", html)
            g.user = {"role": "buyer", "dealer_id": None}
            public_html = render_template("base.html", **nav_context())
            self.assertNotIn('class="ws-dealer-compact-return ws-dealer-showroom-return"', public_html)

    def test_standalone_forms_and_workspace_compile(self):
        with self.app.app_context():
            for name in ("dealer.html", "dealer_pricing.html", "dealer_profile.html",
                         "wesell/dealer_agreements.html", "wesell/agreement_profile.html",
                         "_ws_dealer_standalone_sidebar.html"):
                self.app.jinja_env.get_template(name)
            for name in ("WESELL_DEALER_WORKSPACE_HTML", "_WESELL_DELETION_HTML"):
                self.app.jinja_env.from_string(assignment(name))
            workspace = assignment("WESELL_DEALER_WORKSPACE_HTML")
            self.assertNotIn("Back to overview", workspace)
            self.assertIn("Back to inventory", workspace)

    def test_agreements_page_has_dealer_not_owner_sidebar(self):
        with self.app.test_request_context("/wesell_dealer_agreements"):
            g.user = {"role": "dealer", "dealer_id": 42}
            html = render_template("wesell/dealer_agreements.html", mode="dealer_list",
                                   selected={"name": "Example dealer"}, records=[], **nav_context())
            self.assertEqual(html.count('aria-label="Dealership navigation"'), 1)
            self.assertNotIn('id="ws-owner-sidebar"', html)
            self.assertNotIn("Back to overview", html)

    def test_deletion_page_has_sidebar(self):
        with self.app.test_request_context("/wesell_dealer_delete_account"):
            g.user = {"role": "dealer", "dealer_id": 42}
            html = render_template_string(assignment("_WESELL_DELETION_HTML"), choices=[], **nav_context())
            self.assertEqual(html.count('aria-label="Dealership navigation"'), 1)
            self.assertNotIn("Back to overview", html)


if __name__ == "__main__":
    unittest.main()
