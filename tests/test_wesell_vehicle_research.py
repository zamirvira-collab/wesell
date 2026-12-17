import unittest
from unittest.mock import patch
from wesell_vehicle_research import research, _rating, _positive
V = dict(year=2018,make="Volkswagen",model="Tiguan")

class ResearchTests(unittest.TestCase):
    def test_distinct_model_recalls(self):
        with patch("wesell_vehicle_research._fetch", return_value={"results":[{"NHTSACampaignNumber":"A"},{"NHTSACampaignNumber":"A"},{"NHTSACampaignNumber":"B"}]}):
            self.assertEqual(research(V,"recalls"),{"count":2})
    def test_safety_variant_explicit(self):
        with patch("wesell_vehicle_research._fetch", side_effect=[{"Results":[{"VehicleId":123,"VehicleDescription":"2018 VW Tiguan 4WD"}]},{"Results":[{"VehicleId":123,"OverallRating":"Not Rated","OverallSideCrashRating":"5"}]}]):
            self.assertEqual(research(V,"safety","123")["overall"],None)
    def test_arbitrary_id_not_accepted(self):
        with patch("wesell_vehicle_research._fetch", return_value={"Results":[{"VehicleId":123,"VehicleDescription":"AWD"}]}) as f:
            with self.assertRaises(ValueError):
                research(V,"safety","999")
            self.assertEqual(f.call_count,1)
    def test_fuel_variants(self):
        with patch("wesell_vehicle_research._fetch",side_effect=[{"menuItem":{"value":"123","text":"AWD automatic"}},{"id":123,"year":2018,"fuelType1":"Regular Gasoline","city08":22,"highway08":27,"comb08":24}]):
            data = research(V,"fuel","123")
            self.assertEqual((data["combined"],data["unit"]),(24,"MPG"))
    def test_missing_data_not_zero(self):
        self.assertIsNone(_rating("Not Rated"))
        self.assertIsNone(_positive(None))
        with patch("wesell_vehicle_research._fetch",return_value={}):
            with self.assertRaises(ValueError):
                research(V,"recalls")
    def test_empty_recall_response(self):
        with patch("wesell_vehicle_research._fetch",return_value={"results":[]}):
            self.assertEqual(research(V,"recalls"),{"count":0})

if __name__ == "__main__":
    unittest.main()
