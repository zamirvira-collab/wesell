"""Public contact and dealership logo regression tests without production data."""
import ast
import io
import re
import unittest
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, abort, flash, g, redirect, render_template, request, url_for
from PIL import Image
from werkzeug.datastructures import FileStorage

from wesell_showroom_contacts import normalize_website, public_email, public_showroom_contacts, safe_website

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ast.parse((ROOT / "app.py").read_text())
DEALER = {
    "id": 42, "name": "Example Motors", "city": "San Diego",
    "address": "123 Example Street", "zip_code": "92101", "approved": 1,
    "email": "contact@example.com", "sales_email": "sales@example.com",
    "sales_phone": "(619) 555-0100", "service_email": "service@example.com",
    "service_phone": "+1 (619) 555-0101",
}
SHOWROOM = {"website": "https://example.com", "has_logo": True,
            "description": "", "hours": "", "lead_email": "private@example.com"}


def load_function(name, scope):
    node = next(n for n in SOURCE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<app-function>", "exec"), scope)
    return scope[name]


class FakeConnection:
    def __init__(self):
        self.dealer = dict(DEALER)
        self.updated = None
        self.committed = False

    def execute(self, sql, params):
        if "SELECT * FROM dealers" in sql:
            assert params == (42,)
        elif "UPDATE dealers" in sql:
            self.updated = (sql, params)
        else:
            raise AssertionError(sql)
        return self

    def fetchone(self):
        return self.dealer

    def commit(self):
        self.committed = True


class ShowroomContactTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__, template_folder=str(ROOT / "templates"))
        self.app.secret_key = "test-only"
        self.app.add_url_rule("/dealer/profile", endpoint="dealer_profile", view_func=lambda: "")
        self.app.jinja_env.globals.update(
            is_travelers=lambda: False,
            url_for=lambda endpoint, **params: "/" + endpoint + ("?" + urlencode(params) if params else ""),
        )

    def test_contacts_separate_and_clickable(self):
        data = public_showroom_contacts(DEALER, SHOWROOM)
        self.assertEqual([d["label"] for d in data["departments"]], ["Sales", "Service"])
        self.assertEqual(data["departments"][0]["phone"]["href"], "tel:6195550100")
        self.assertEqual(data["departments"][1]["phone"]["href"], "tel:+16195550101")
        self.assertEqual(data["departments"][0]["email"]["href"], "mailto:sales@example.com")
        self.assertEqual(data["website"], SHOWROOM["website"])
        self.assertNotIn("private@example.com", str(data))

    def test_optional_and_legacy_fields(self):
        self.assertEqual(public_showroom_contacts({}, {}), {"departments": [], "general": None, "website": ""})
        details = public_showroom_contacts({"email": "contact@example.com"}, {})
        self.assertEqual(details["general"]["text"], "contact@example.com")
        details = public_showroom_contacts({"email": "sales@example.com", "sales_email": "sales@example.com"}, {})
        self.assertIsNone(details["general"])

    def test_link_safety(self):
        for value in ("javascript:alert(1)", "https://user:pass@example.com", "https://example.com/a b", "https://example.com\\bad"):
            self.assertEqual(safe_website(value), "", value)
        for value in ("not email", "a@b", "a\nb@example.com", "a" * 255 + "@example.com"):
            with self.assertRaises(ValueError):
                public_email(value)
        details = public_showroom_contacts({"sales_email": "sales?tag@example.com", "sales_phone": "+++++++"})
        self.assertEqual(details["departments"][0]["email"]["href"], "mailto:sales%3Ftag@example.com")
        self.assertIsNone(details["departments"][0]["phone"])

    def test_website_accepts_domain_and_full_http_links(self):
        for entered, expected in (
            ("www.proautosignature.com", "https://www.proautosignature.com"),
            ("proautosignature.com", "https://proautosignature.com"),
            (" https://example.com/inventory ", "https://example.com/inventory"),
            ("http://example.com", "http://example.com"),
            ("example.com:8443/inventory", "https://example.com:8443/inventory"),
            ("", ""),
        ):
            with self.subTest(entered=entered):
                self.assertEqual(normalize_website(entered), expected)
                self.assertEqual(safe_website(expected), expected)
        for value in ("javascript:alert(1)", "javascript://example.com",
                      "ftp://example.com", "//example.com", "example.com@evil.com",
                      "https://user:pass@example.com", "example.com\\foo", "example .com",
                      "https://", "hello", "example..com", "https://%65xample.com",
                      "a"*500+".com"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_website(value)

    def test_website_setting_accepts_bare_domain(self):
        scope = {"request": request}
        load_function("_wesell_setting_text", scope)
        website = load_function("_wesell_showroom_website", scope)
        with self.app.test_request_context("/dealer/profile/showroom", method="POST",
                                           data={"website": "www.proautosignature.com"}):
            self.assertEqual(website(), "https://www.proautosignature.com")
        source = (ROOT / "app.py").read_text()
        self.assertIn('name="website" type="text" inputmode="url"', source)
        self.assertIn('placeholder="www.your-dealership.com"', source)

    def test_public_hero_render(self):
        with self.app.test_request_context("/dealers/42/inventory"):
            for has_logo in (True, False):
                showroom = dict(SHOWROOM, has_logo=has_logo, hours="Mon–Fri: 9 AM–6 PM", description="Locally owned.")
                html = render_template("dealer_inventory.html", dealer=DEALER, showroom=showroom,
                                       showroom_contacts=public_showroom_contacts(DEALER, showroom),
                                       makes=[], vehicles=[], total=0, me=None,
                                       min_price=None, max_price=None, max_mileage=None,
                                       wesell_dealership_rating_summary=lambda _: {"total":0})
                hero = html.split('<section class="showroom-hero">', 1)[1].split("</section>", 1)[0]
                details = html.split('<section class="showroom-details"', 1)[1].split("<!-- INVENTORY CONTENT -->", 1)[0]
                self.assertIn("mailto:sales@example.com", details)
                self.assertIn("mailto:service@example.com", details)
                self.assertIn('href="tel:6195550100"', details)
                self.assertIn('href="https://example.com"', hero)
                self.assertIn('class="dealer-website-link"', hero)
                self.assertIn("<span>example.com</span>", hero)
                self.assertIn('aria-label="Visit dealership website: https://example.com"', hero)
                self.assertIn('rel="nofollow noopener noreferrer"', hero)
                self.assertNotIn('href="https://example.com"', details)
                self.assertIn("Business hours", details)
                self.assertIn("Mon–Fri: 9 AM–6 PM", details)
                self.assertIn("Locally owned.", details)
                self.assertNotIn("mailto:", hero)
                self.assertNotIn("contact@example.com", html)
                self.assertNotIn("private@example.com", html)
                self.assertNotIn("No verified purchase reviews yet", html)
                self.assertIn('href="/wesell_public_dealer_reviews?dealer_id=42">View reviews</a>', hero)
                self.assertEqual('alt="Example Motors logo"' in hero, has_logo)

    def test_empty_public_details_hidden_and_real_reviews_preserved(self):
        with self.app.test_request_context("/dealers/42/inventory"):
            dealer = dict(DEALER, sales_email="", sales_phone="", service_email="", service_phone="")
            html = render_template("dealer_inventory.html", dealer=dealer, showroom={},
                                   showroom_contacts=public_showroom_contacts(dealer, {}),
                                   makes=[], vehicles=[], total=0, me=None,
                                   min_price=None, max_price=None, max_mileage=None,
                                   wesell_dealership_rating_summary=lambda _: {"total":2,"average":4.5})
            self.assertNotIn('<section class="showroom-details"', html)
            self.assertNotIn('class="dealer-website-link"', html)
            self.assertNotIn("contact@example.com", html)
            self.assertIn("4.5 out of 5", html)
            self.assertIn("verified purchase reviews", html)

    def test_profile_persists_department_emails_and_preserves_older_clients(self):
        for mode in ("new", "older", "invalid"):
            with self.subTest(mode=mode):
                conn = FakeConnection()
                profile = load_function("dealer_profile", {
                    "g": g, "request": request, "db": lambda: conn, "re": re,
                    "abort": abort, "flash": flash, "redirect": redirect, "url_for": url_for,
                    "_wesell_settings_page": lambda dealer: "settings",
                })
                data = {k: DEALER[k] for k in ("name", "city", "address", "zip_code", "email", "sales_phone", "service_phone")}
                if mode == "new":
                    data.update(sales_email="NEW@example.com", service_email="")
                if mode == "invalid":
                    data["service_email"] = "invalid"
                with self.app.test_request_context("/dealer/profile", method="POST", data=data):
                    g.user = {"dealer_id": 42}
                    profile()
                self.assertEqual(conn.committed, mode != "invalid")
                if mode == "invalid":
                    self.assertIsNone(conn.updated)
                else:
                    sql, params = conn.updated
                    self.assertIn("sales_email=?", sql)
                    self.assertIn("service_email=?", sql)
                    self.assertEqual(params[-3:], ("new@example.com", "", 42) if mode == "new" else
                                     ("sales@example.com", "service@example.com", 42))

    def test_existing_logo_upload_is_sanitized_and_resized(self):
        normalize = load_function("_wesell_normalize_logo", {})
        source = io.BytesIO()
        Image.new("RGB", (800, 400), "navy").save(source, format="JPEG")
        source.seek(0)
        output = normalize(FileStorage(stream=source, filename="logo.jpg"))
        with Image.open(io.BytesIO(output)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (400, 200))
        with self.assertRaises(ValueError):
            normalize(FileStorage(stream=io.BytesIO(b"not an image"), filename="logo.png"))


if __name__ == "__main__":
    unittest.main()
