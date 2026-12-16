import unittest
from pathlib import Path

from wesell_popular_searches import (
    MIN_SEARCHES, SCHEMA, clean_label, clean_radius, local_trends, record_search,
    result_parameters, search_entries, valid_point, zip_value,
)


class Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class Connection:
    def __init__(self, trends=()):
        self.calls = []
        self.commits = 0
        self.trends = trends

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if "AS make_key" in sql:
            return Cursor([{"make_label": "Toyota", "model_label": "RAV4"}])
        if "SUM(hits)" in sql:
            return Cursor(self.trends)
        if "AS label" in sql:
            return Cursor([{"label": "SUV" if "body_style" in sql else "Toyota"}])
        return Cursor()

    def commit(self):
        self.commits += 1


class LocalSearchTests(unittest.TestCase):
    def test_zip_validation(self):
        self.assertEqual(zip_value(" 02108 "), "02108")
        for value in ("", "921041", "9210", "９２１０４", "abcde", "92104-1234"):
            self.assertEqual(zip_value(value), "")
        self.assertEqual(clean_radius("1000"), "25")
        self.assertEqual(clean_radius("50"), "50")
        self.assertFalse(valid_point((float("nan"), 1)))

    def test_valid_search_filters(self):
        conn = Connection()
        args = {"make":"Toyota", "model":"RAV4", "body_style":"SUV", "max_price":"14000",
                "q":"private@example.com"}
        self.assertEqual(search_entries(conn, args, "used"), [
            ("make", "", "toyota", "Toyota"),
            ("model", "toyota", "rav4", "Toyota RAV4"),
            ("body", "", "suv", "SUV"),
            ("price", "", "15000", "Up to $15,000"),
        ])
        self.assertNotIn("private@example.com", str(conn.calls))
        self.assertEqual(clean_label("private@example.com"), "")
        self.assertEqual(search_entries(Connection(), {"max_price":"999999"}, "used"), [])

    def test_daily_session_dedup_and_privacy(self):
        conn, session = Connection(), {"csrf":"token"}
        args = {"zip":"92104", "make":"Toyota", "max_price":"14000"}
        self.assertTrue(record_search(conn, args, "used", (32.75,-117.13), session, {}))
        self.assertFalse(record_search(conn, args, "used", (32.75,-117.13), session, {}))
        inserts = [c for c in conn.calls if "INSERT INTO" in c[0]]
        self.assertEqual(len(inserts), 2)
        self.assertEqual(conn.commits, 1)
        self.assertNotIn("token", repr(inserts))
        self.assertNotIn("Toyota", repr(session))
        for headers in ({"Sec-GPC":"1"}, {"DNT":"1"}, {"Sec-Fetch-Site":"cross-site"}):
            self.assertFalse(record_search(Connection(), args, "used", (32.75,-117.13), {"csrf":"x"}, headers))
        self.assertFalse(record_search(Connection(), {**args,"page":"2"}, "used", (32.75,-117.13), {"csrf":"x"}, {}))
        self.assertFalse(record_search(Connection(), {**args,"zip":"921041"}, "used", (32.75,-117.13), {"csrf":"x"}, {}))
        self.assertFalse(record_search(Connection(), args, "used", None, {"csrf":"x"}, {}))

    def test_aggregation_query_uses_distance_and_minimum(self):
        row = {"category":"model","condition":"used","make":"toyota","value":"rav4",
               "label":"Toyota RAV4","hits":5}
        conn = Connection([row])
        self.assertEqual(local_trends(conn, (32.75,-117.13), "25", "model"), [row])
        sql, params = conn.calls[-1]
        self.assertIn("ACOS", sql)
        self.assertIn("date - 6", sql)
        self.assertIn("HAVING SUM(hits) >= ?", sql)
        self.assertEqual(params[-3:], [25,"model",MIN_SEARCHES])
        self.assertEqual(result_parameters(row, "92104", "25"), {
            "condition":"used","make":"toyota","model":"rav4","zip":"92104","distance":"25"})
        self.assertIn("PRIMARY KEY", SCHEMA)

    def test_menu_order_and_travel_isolation(self):
        base = Path("templates/base.html").read_text()
        a = base.index('>Sell your car</a>')
        b = base.index('{% include "_ws_popular_searches_nav.html" %}')
        c = base.index('>AI tools</a>')
        self.assertLess(a,b)
        self.assertLess(b,c)
        self.assertIn("{% else %}",base[base.index('>WE-SELL Cars ↗</a>'):a])
        self.assertIn("{% endif %}",base[c:c+100])


if __name__ == "__main__":
    unittest.main()
