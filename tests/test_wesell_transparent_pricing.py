import unittest
from wesell_transparent_pricing import money, quote, validate, save_pricing, quotes_for


class PricingTests(unittest.TestCase):
    def settings(self, **overrides):
        return dict({"mode": "add", "doc_cents": "85", "smog_cents": "50",
                     "certificate_cents": "8.25", "filing_cents": "0",
                     "other_cents": "0", "confirmed": "1", "bpa": "1"}, **overrides)

    def record(self, **overrides):
        return dict({"vehicle_id": 20, "source_price": 9950, "source_vin": "VIN",
                     "dealer_id": 2, "mode": "add", "doc_cents": 8500, "smog_cents": 5000,
                     "certificate_cents": 825, "filing_cents": 0, "other_cents": 0,
                     "other_label": ""}, **overrides)

    def test_exact_cents(self):
        result = quote(9950, self.record(), 2, "VIN")
        self.assertTrue(result["verified"])
        self.assertEqual(result["total_cents"], 1009325)
        self.assertEqual(money(result["total_cents"]), "$10,093.25")

    def test_included_not_added_twice(self):
        result = quote(9950, self.record(mode="included"), 2, "VIN")
        self.assertEqual(result["total_cents"], 995000)
        self.assertEqual(result["base_cents"], 980675)

    def test_none_stale_wrong_owner_wrong_vin(self):
        for args in [(9950,None,2,"VIN"),(9900,self.record(),2,"VIN"),
                     (9950,self.record(),3,"VIN"),(9950,self.record(),2,"OTHER")]:
            result = quote(*args)
            self.assertFalse(result["verified"])
            self.assertEqual(result["total_cents"], args[0]*100)

    def test_invalid_source(self):
        self.assertIsNone(quote(0)["total_cents"])
        self.assertFalse(quote(9950,self.record(mode="included",other_cents=995000),2,"VIN")["verified"])

    def test_fee_caps_and_confirmation(self):
        for override in [dict(doc_cents="85.01"),dict(bpa="0"),
                         dict(smog_cents="50.01"),dict(certificate_cents="1"),
                         dict(filing_cents="33.01"),dict(confirmed=""),
                         dict(other_cents="5"),dict(doc_cents="NaN"),dict(doc_cents=""),
                         dict(filing_cents="-1")]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate(self.settings(**override))

    def test_zero_fees_for_exempt_vehicle(self):
        _, _, fees, _ = validate(self.settings(smog_cents="0",certificate_cents="0"))
        self.assertEqual(fees["smog_cents"] + fees["certificate_cents"],0)

    def test_bulk_write_and_stale_selection(self):
        class Conn:
            def __init__(self):
                self.calls = []
            def execute(self, sql, args=()):
                self.calls.append((sql,args))
                return self
            def fetchall(self):
                return [dict(id=20, dealer_id=2, price=9950, vin="VIN")]
        c = Conn()
        save_pricing(c,2,7,["20:9950"],self.settings())
        self.assertEqual(len(c.calls),3)
        self.assertIn("INSERT INTO wesell_vehicle_pricing",c.calls[1][0])
        self.assertEqual(len(c.calls[1][1]),13)
        self.assertEqual(c.calls[1][0].count("?"),13)
        self.assertIn("audit",c.calls[2][0])
        c = Conn()
        with self.assertRaises(ValueError):
            save_pricing(c,2,7,["20:9900"],self.settings())
        self.assertEqual(len(c.calls),1)

    def test_batch_quotes(self):
        record = self.record()
        class Conn:
            def execute(self, query, args):
                assert args == ([20],)
                return self
            def fetchall(self):
                return [record]
        rows = [dict(id=20, dealer_id=2, price=9950, vin="VIN")]
        self.assertEqual(quotes_for(Conn(),rows)[20]["total_cents"],1009325)


if __name__ == "__main__":
    unittest.main()
