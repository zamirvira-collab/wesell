"""Host separation for all owner route types, including mutation and PDF endpoints."""
import unittest
from flask import Flask
from wesell_admin_divisions import CARS, TRAVELERS, DEPARTMENT_SECTIONS, division, route_allowed


class AdminDivisionTests(unittest.TestCase):
    def test_host_selection(self):
        app = Flask(__name__)
        for host, expected in (
            ("gowesell.com", CARS), ("www.gowesell.com", CARS),
            ("travelers.gowesell.com", TRAVELERS),
            ("www.travelers.gowesell.com", TRAVELERS),
            ("localhost:5001", CARS),
            ("travelers.gowesell.com.example.org", CARS),
        ):
            with app.test_request_context(base_url="https://" + host):
                self.assertEqual(division(), expected)

    def test_route_isolation(self):
        cases = [
            (CARS, "agreements/<agreement_id>", {}, {}),
            (CARS, "dealerships/<int:dealer_id>/status", {}, {}),
            (CARS, "dealership-documents/<int:dealer_id>/upload", {}, {}),
            (CARS, "dealership-billing", {}, {}),
            (CARS, "dealer-account-deletions", {}, {}),
            (CARS, "customers/<int:customer_id>/access", {}, {}),
            (CARS, "website-messages/<reference>/review", {}, {}),
            (CARS, "inventory-sync/dealercenter/<feed_id>", {}, {}),
            (CARS, "", {"tab": "sales"}, {}),
            (CARS, "", {"section": "dealerships"}, {}),
            (CARS, "reports/<key>", {"format": "pdf"}, {"key": "invoices"}),
            (TRAVELERS, "rental-agreements/<identifier>/pdf", {}, {}),
            (TRAVELERS, "rental-companies/<int:company_id>/status", {}, {}),
            (TRAVELERS, "rental-vehicles/<int:vehicle_id>/history", {}, {}),
            (TRAVELERS, "rental-records/<int:trip_id>/print", {}, {}),
            (TRAVELERS, "commission-payments/<int:company_id>/record", {}, {}),
            (TRAVELERS, "commission-report", {}, {}),
            (TRAVELERS, "documents/<int:doc_id>/download", {}, {}),
            (TRAVELERS, "inventory-sync/rentals", {}, {}),
            (TRAVELERS, "", {"tab": "payments"}, {}),
            (TRAVELERS, "", {"section": "rentals"}, {}),
            (TRAVELERS, "reports/<key>", {"format": "pdf"}, {"key": "commissions"}),
        ]
        for active, route, args, view_args in cases:
            with self.subTest(route=route, args=args):
                rule = "/we-sell-admin/" + route
                self.assertTrue(route_allowed(rule, active, args, view_args))
                other = TRAVELERS if active == CARS else CARS
                self.assertFalse(route_allowed(rule, other, args, view_args))

    def test_department_sections_cars_only(self):
        self.assertIn("department-marketing", DEPARTMENT_SECTIONS)
        self.assertIn("department-dealerships", DEPARTMENT_SECTIONS)
        for section in DEPARTMENT_SECTIONS:
            with self.subTest(section=section):
                self.assertTrue(route_allowed("/we-sell-admin/", CARS, {"section": section}, {}))
                self.assertFalse(route_allowed("/we-sell-admin/", TRAVELERS, {"section": section}, {}))
                self.assertFalse(route_allowed("/we-sell-admin/", CARS, {"tab": "sales", "section": section}, {}))
        self.assertFalse(route_allowed("/we-sell-admin/", CARS, {"section": "department-unknown"}, {}))

    def test_shared_and_unknown_routes(self):
        for active in (CARS, TRAVELERS):
            for route in ("", "login", "logout", "forgot-password", "reset-password/<token>", "reports", "employees"):
                self.assertTrue(route_allowed("/we-sell-admin/" + route, active, {}, {}))
            self.assertFalse(route_allowed("/we-sell-admin/unknown", active, {}, {}))
            self.assertFalse(route_allowed("/we-sell-admin/", active, {"tab": "unknown"}, {}))
            self.assertFalse(route_allowed("/we-sell-admin/reports/<key>", active, {}, {"key": "unknown"}))


if __name__ == "__main__":
    unittest.main()
