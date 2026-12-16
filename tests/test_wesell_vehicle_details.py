import unittest
from wesell_vehicle_details import comparable_summary, selected_labels, safe_link, specs, init_schema

class DetailsTests(unittest.TestCase):
    def test_comparison_threshold_and_unique_vins(self):
        rows = [{"vin":f"1ABCDEFGHJKL{i:05d}","price":10000+i*1000,"dealer_id":i%2} for i in range(5)]
        self.assertIsNone(comparable_summary(rows[:4],12000))
        result = comparable_summary(rows + rows,10000)
        self.assertEqual(result,{"count":5,"median":12000,"difference":-2000})
        self.assertIsNone(comparable_summary([dict(r,dealer_id=1) for r in rows],10000))
    def test_missing_fields_not_inferred(self):
        result=specs({"make":"Honda","mileage":15000},{"doors":4})
        self.assertEqual(result,{"Overview":[("Make","Honda"),("Mileage","15,000 mi")],"Space":[("Doors",4)]})
    def test_labels(self):
        self.assertEqual(selected_labels(",rear_camera,invalid,",{"rear_camera":"Camera"}),["Camera"])
    def test_urls(self):
        self.assertEqual(safe_link("https://example.org/report"),"https://example.org/report")
        for url in ["javascript:alert(1)","http://example.org","https://a:b@example.org","https://example.org/ a"]:
            self.assertEqual(safe_link(url),"")
    def test_schema_contract(self):
        class Conn:
            def execute(self, sql): self.sql=sql
        conn=Conn()
        init_schema(conn)
        self.assertIn("IS DISTINCT FROM NEW.price",conn.sql)
        self.assertIn("NOT EXISTS",conn.sql)
        self.assertIn("ON DELETE CASCADE",conn.sql)
if __name__=="__main__":
    unittest.main()
