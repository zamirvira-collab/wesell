"""Directory filters, inventory counts, location privacy and navigation."""
import ast
import sqlite3
import unittest
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, abort, render_template, request

from wesell_dealer_directory import directory_context

ROOT = Path(__file__).resolve().parents[1]


class DealerDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.create_function("strpos", 2, lambda value, query: value.find(query) + 1)
        self.conn.executescript("""
            CREATE TABLE dealers(id INTEGER PRIMARY KEY, name TEXT, city TEXT, zip_code TEXT, approved INTEGER,payment_hold_invoice_id INTEGER);
            CREATE TABLE wesell_dealer_settings(dealer_id INTEGER PRIMARY KEY, logo_png BLOB);
            CREATE TABLE vehicles(id INTEGER PRIMARY KEY, dealer_id INTEGER, active INTEGER, price INTEGER);
            INSERT INTO dealers(id,name,city,zip_code,approved) VALUES
                (1,'Pro-Auto Signature','San Diego','92104',1),
                (2,'NS Motors','San Diego','',1),
                (3,'North Motors','Oceanside','92054',1),
                (4,'Private Motors','San Diego','92104',0);
            INSERT INTO wesell_dealer_settings VALUES (1,X'00'),(4,X'00');
            INSERT INTO vehicles VALUES (1,1,1,6950),(2,1,1,0),(3,1,0,100),(4,4,1,500);
        """)
        self.points = {"92104": (32.75,-117.13), "92054": (33.2,-117.37)}
        self.app = Flask(__name__, template_folder=str(ROOT / "templates"))
        self.app.secret_key = "test-only"
        self.app.jinja_env.globals.update(
            is_travelers=lambda: False,
            url_for=lambda endpoint, **params: "/" + endpoint + ("?" + urlencode(params) if params else ""),
        )

    def tearDown(self):
        self.conn.close()

    def context(self, args=None, use_location=False):
        return directory_context(self.conn, args or {}, self.points.get,
                                 lambda a,b: abs(a[0]-b[0])*69,
                                 use_location=use_location)

    def test_directory_excludes_unapproved_preserves_empty_and_positive_minimum(self):
        dealers = self.context()["dealers"]
        self.assertEqual([d["id"] for d in dealers], [3,2,1]) # alphabetical: North, NS, Pro
        pro = dealers[-1]
        self.assertEqual(pro["vehicle_count"], 2)
        self.assertEqual(pro["lowest_price"], 6950)
        self.assertTrue(pro["has_logo"])
        self.assertEqual(dealers[1]["vehicle_count"], 0)
        self.assertIsNone(dealers[1]["lowest_price"])

    def test_payment_hold_hides_dealer_without_changing_approval(self):
        self.conn.execute("UPDATE dealers SET payment_hold_invoice_id=99 WHERE id=1")
        self.assertNotIn(1,[d["id"] for d in self.context()["dealers"]])
        self.conn.execute("UPDATE dealers SET payment_hold_invoice_id=NULL WHERE id=1")
        self.assertIn(1,[d["id"] for d in self.context()["dealers"]])

    def test_city_name_and_literal_matching(self):
        self.assertEqual([d["id"] for d in self.context({"location":" san DIEGO "})["dealers"]], [2,1])
        self.assertEqual([d["id"] for d in self.context({"location":"San Diego","q":"pro-auto"})["dealers"]], [1])
        for q in ("%", "_", "' OR 1=1 --"):
            self.assertEqual(self.context({"q":q})["dealers"], [])

    def test_zip_radius_and_nearest_first(self):
        close = self.context({"location":"92104","radius":"10"})
        self.assertEqual([d["id"] for d in close["dealers"]], [1])
        self.assertEqual(close["missing_location"], 1)
        self.assertEqual(close["dealers"][0]["distance_miles"], 0)
        farther = self.context({"location":"92104","radius":"50"})
        self.assertEqual([d["id"] for d in farther["dealers"]], [1,3])
        self.assertTrue(self.context({"location":"99999"})["search_error"])
        self.assertFalse(self.context({"location":"99999"})["dealers"])
        self.assertEqual(self.context({"radius":"9999"})["radius"], "50")

    def test_device_location_is_optional_validated_and_not_returned(self):
        args = {"latitude":"32.7501","longitude":"-117.13","radius":"10"}
        self.assertFalse(self.context(args)["nearby"])
        result = self.context(args, use_location=True)
        self.assertTrue(result["device_location"])
        self.assertEqual([d["id"] for d in result["dealers"]], [1])
        self.assertNotIn("latitude", result)
        self.assertNotIn("longitude", result)
        for invalid in ("nan","inf","91","invalid"):
            result = self.context({**args,"latitude":invalid}, use_location=True)
            self.assertFalse(result["dealers"])
            self.assertTrue(result["search_error"])

    def test_template_and_navigation(self):
        with self.app.test_request_context("/dealers/all"):
            html = render_template("dealer_directory.html", **self.context({"location":"San Diego"}), csrf="test")
            self.assertLess(html.index(">Shop cars</a>"), html.index(">Search by Dealership</a>"))
            self.assertLess(html.index(">Search by Dealership</a>"), html.index(">Sell your car</a>"))
            self.assertIn("Dealerships in San Diego", html)
            self.assertIn('alt="Pro-Auto Signature logo"', html)
            self.assertIn("Use my location", html)
            self.assertIn('name="location"', html)
            self.assertNotIn("Private Motors", html)
            self.assertIn("6,950", html)
            self.assertIn("dealer_inventory?dealer_id=1", html)
            self.app.jinja_env.globals["is_travelers"] = lambda: True
            travel = render_template("dealer_directory.html", **self.context(), csrf="test")
            self.assertNotIn(">Search by Dealership</a>", travel)

    def test_route_post_location_not_cached_and_travel_isolated(self):
        source = ast.parse((ROOT / "app.py").read_text())
        node = next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=="dealer_directory")
        node.decorator_list = []
        scope = dict(db=lambda:self.conn,request=request,render_template=render_template,
                     zip_coordinates=self.points.get,distance_miles=lambda a,b:0,
                     is_travelers=lambda:False,abort=abort)
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(ROOT / "app.py"),"exec"),scope)
        self.app.add_url_rule("/dealers/all",view_func=scope["dealer_directory"],methods=["GET","POST"])
        with self.app.test_client() as client:
            response = client.post("/dealers/all",data={"latitude":"32.75","longitude":"-117.13"})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers["Cache-Control"],"private, no-store")
            self.assertIn(b"Dealerships near you",response.data)
            self.assertNotIn(b"-117.13",response.data)
            scope["is_travelers"] = lambda: True
            self.assertEqual(client.get("/dealers/all").status_code,404)


if __name__ == "__main__":
    unittest.main()
