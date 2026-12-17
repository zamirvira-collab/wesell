import unittest
from wesell_transparent_pricing import money, quote, validate, save_pricing, quotes_for, effective_quote, automatic_quote, smog_applicability, save_auto_policy, set_exclusions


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
                         dict(filing_cents="37.01"),dict(confirmed=""),
                         dict(other_cents="5"),dict(doc_cents="NaN"),dict(doc_cents=""),
                         dict(filing_cents="-1")]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate(self.settings(**override))

    def test_zero_fees_for_exempt_vehicle(self):
        _, _, fees, _ = validate(self.settings(smog_cents="0",certificate_cents="0"))
        self.assertEqual(fees["smog_cents"] + fees["certificate_cents"],0)

    def test_optional_smog_and_simplified_fee_schedule(self):
        for blank in ("", None):
            form = self.settings(smog_cents=blank, certificate_cents="0",
                                 filing_cents="37", other_cents="0", other_label="")
            if blank is None:
                del form["smog_cents"]
            _, _, fees, label = validate(form)
            self.assertEqual(fees["smog_cents"], 0)
            self.assertEqual(fees["certificate_cents"], 0)
            self.assertEqual(fees["other_cents"], 0)
            self.assertEqual(sum(fees.values()), 12200)
            self.assertEqual(label, "")
        _, _, fees, _ = validate(self.settings(smog_cents="25"))
        self.assertEqual(fees["smog_cents"], 2500)
        for value in ("-1", "50.01", "NaN"):
            with self.assertRaises(ValueError):
                validate(self.settings(smog_cents=value))

    def test_legacy_charges_remain_in_existing_quotes(self):
        row = self.auto_row()
        policy = self.auto_policy(other_cents=1000, other_label="Previously confirmed charge")
        result = effective_quote(row, policy=policy)
        self.assertEqual(result["fee_cents"]["certificate_cents"], 825)
        self.assertEqual(result["fee_cents"]["other_cents"], 1000)
        self.assertEqual(result["total_cents"], row["price"] * 100 + 15325)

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
                self.query = query
                return self
            def fetchall(self):
                return [record] if "FROM wesell_vehicle_pricing" in self.query else []
        rows = [dict(id=20, dealer_id=2, price=9950, vin="VIN")]
        self.assertEqual(quotes_for(Conn(),rows)[20]["total_cents"],1009325)

    def auto_row(self, **overrides):
        return dict(dict(id=20, dealer_id=2, price=9950, vin="VIN", year=2010,
                         condition="used", fuel_type="Gasoline"), **overrides)

    def auto_policy(self, **overrides):
        return dict(self.record(), **dict({"enabled": True}, **overrides))

    def test_auto_on_new_import_and_reprice(self):
        policy = self.auto_policy()
        for row in [self.auto_row(), self.auto_row(id=999, vin="NEW", price=8000)]:
            result = effective_quote(row, policy=policy)
            self.assertTrue(result["verified"])
            self.assertEqual(result["total_cents"], row["price"]*100+14325)
            self.assertEqual(result["pricing_source"], "automatic")

    def test_auto_excluded_and_disabled(self):
        row = self.auto_row()
        for result in [effective_quote(row, policy=self.auto_policy(enabled=False)),
                       effective_quote(row, policy=self.auto_policy(), excluded=True),
                       effective_quote(row, record=self.record(), policy=self.auto_policy(), excluded=True)]:
            self.assertFalse(result["verified"])
            self.assertEqual(result["total_cents"], 995000)

    def test_manual_overrides_and_no_duplicate(self):
        row = self.auto_row()
        manual = self.record(doc_cents=0, smog_cents=0, certificate_cents=0)
        self.assertEqual(effective_quote(row, manual, self.auto_policy())["total_cents"],995000)
        self.assertEqual(effective_quote(row, policy=self.auto_policy(mode="included"))["total_cents"],995000)
        self.assertFalse(effective_quote(self.auto_row(price=9000), manual, self.auto_policy())["verified"])

    def test_smog_exemption_uncertainty(self):
        policy = self.auto_policy()
        for row in [self.auto_row(fuel_type="Electric"),self.auto_row(year=1975)]:
            result=automatic_quote(row,policy)
            self.assertTrue(result["verified"])
            self.assertEqual(result["total_cents"],1003500)
        result=automatic_quote(self.auto_row(fuel_type=""),policy)
        self.assertFalse(result["verified"])
        self.assertTrue(result["partial"])
        self.assertEqual(result["total_cents"],1003500)
        self.assertIsNone(smog_applicability(self.auto_row(fuel_type="Diesel"),2026))
        self.assertIsNone(smog_applicability(self.auto_row(year=2022),2026))
        self.assertFalse(smog_applicability(self.auto_row(year=2024),2026))

    def test_policy_settings_validation_and_off(self):
        class Conn:
            def __init__(self): self.calls=[]
            def execute(self, sql, args): self.calls.append((sql,args)); return self
        conn=Conn()
        save_auto_policy(conn,2,7,self.settings(enabled="1",confirmed=""))
        self.assertEqual(conn.calls[0][0].count("?"),len(conn.calls[0][1]))
        save_auto_policy(conn,2,7,{"enabled":"0"})
        self.assertIn("enabled=FALSE",conn.calls[-2][0])
        with self.assertRaises(ValueError):
            save_auto_policy(conn,2,7,self.settings(enabled="1",doc_cents="86"))

    def test_exclusions_are_dealer_scoped(self):
        class Conn:
            def __init__(self, rows): self.rows=rows; self.calls=[]
            def execute(self,sql,args): self.calls.append((sql,args)); return self
            def fetchall(self): return self.rows
        conn=Conn([dict(id=20,vin="VIN")])
        set_exclusions(conn,2,7,["20:9950"],True)
        self.assertEqual(conn.calls[1][1],(20,2,"VIN",7))
        set_exclusions(conn,2,7,["20:9950"],False)
        self.assertIn("dealer_id=?",conn.calls[-2][0])
        with self.assertRaises(ValueError): set_exclusions(Conn([]),3,7,["20:9950"],True)


    def test_fee_columns_actual_amounts(self):
        result=effective_quote(self.auto_row(), policy=self.auto_policy(filing_cents=1200))
        fees=result["fee_cents"]
        self.assertEqual(fees["doc_cents"],8500)
        self.assertEqual(fees["smog_cents"]+fees["certificate_cents"],5825)
        self.assertEqual(fees["filing_cents"],1200)
        self.assertEqual(result["total_cents"],995000+sum(fees.values()))
        included=effective_quote(self.auto_row(),policy=self.auto_policy(mode="included"))
        self.assertEqual(included["mode"],"included")
        self.assertEqual(included["total_cents"],995000)
        self.assertEqual(included["fee_cents"]["doc_cents"],8500)

    def test_fee_columns_unknown_exempt_and_off(self):
        unknown=effective_quote(self.auto_row(fuel_type=""),policy=self.auto_policy())
        self.assertIsNone(unknown["fee_cents"]["smog_cents"])
        self.assertIsNone(unknown["fee_cents"]["certificate_cents"])
        self.assertEqual(unknown["fee_cents"]["doc_cents"],8500)
        ev=effective_quote(self.auto_row(fuel_type="Electric"),policy=self.auto_policy())
        self.assertEqual(ev["fee_cents"]["smog_cents"],0)
        self.assertEqual(ev["fee_cents"]["certificate_cents"],0)
        off=effective_quote(self.auto_row(),policy=self.auto_policy(),excluded=True)
        self.assertTrue(all(value is None for value in off["fee_cents"].values()))

    def test_2026_combined_filing_limit(self):
        _, _, fees, _ = validate(self.settings(filing_cents="37"))
        self.assertEqual(fees["filing_cents"],3700)
        with self.assertRaisesRegex(ValueError,"Electronic filing exceeds the permitted limit of"):
            validate(self.settings(filing_cents="37.01"))
        with self.assertRaisesRegex(ValueError,"eligible DMV BPA"):
            validate(self.settings(bpa="0",doc_cents="70",filing_cents="37"))
        with self.assertRaisesRegex(ValueError,"Document processing exceeds"):
            validate(self.settings(doc_cents="85.01"))
        result=effective_quote(self.auto_row(),policy=self.auto_policy(filing_cents=3700,smog_cents=0,certificate_cents=0))
        self.assertEqual(result["total_cents"],1007200)

    def test_schema_migrates_both_filing_constraints(self):
        from wesell_transparent_pricing import init_schema
        class Conn:
            def __init__(self): self.calls=[]
            def execute(self, sql): self.calls.append(sql)
        conn=Conn()
        init_schema(conn)
        sql=" ".join(conn.calls)
        self.assertIn("DROP CONSTRAINT IF EXISTS wesell_vehicle_pricing_filing_cents_check",sql)
        self.assertIn("DROP CONSTRAINT IF EXISTS wesell_dealer_auto_pricing_filing_cents_check",sql)
        self.assertIn("ADD CONSTRAINT ws_vehicle_filing_max_3700",sql)
        self.assertIn("ADD CONSTRAINT ws_auto_filing_max_3700",sql)
        self.assertNotIn("BETWEEN 0 AND 3300",sql)


if __name__ == "__main__":
    unittest.main()
