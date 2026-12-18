"""Owner workspaces are selected by the existing public site hostname.

This is division routing, not employee authorization. The existing corporate
owner account can authenticate on either host; no new permissions are granted.
"""
from flask import request
from wesell_sites import is_travelers

CARS = "cars"
TRAVELERS = "travelers"
TABS = {
    CARS: frozenset(("overview", "dealers", "sales", "leads", "customers", "dealership_billing")),
    TRAVELERS: frozenset(("overview", "rentals", "fleet", "payments", "billing")),
}
DEPARTMENT_SECTIONS = frozenset(("department-administration", "department-sales", "department-finance",
                                 "department-compliance", "department-support", "department-technology",
                                 "department-marketing", "department-dealerships"))
SECTIONS = {CARS: frozenset(("", "dealerships", "customers")) | DEPARTMENT_SECTIONS,
            TRAVELERS: frozenset(("", "rentals"))}
REPORT_KEYS = {
    CARS: frozenset(("dealerships", "agreements", "sales", "inquiries", "invoices", "customers")),
    TRAVELERS: frozenset(("rentals", "fleet", "compliance", "commissions", "payments")),
}
CAR_ROUTES = frozenset(("agreements", "dealerships", "dealership-documents",
                        "dealership-billing", "dealer-account-deletions",
                        "dealership-policy-acceptance", "customers", "website-messages", "marketing"))
TRAVEL_ROUTES = frozenset(("rental-agreements", "rental-companies", "rental-vehicles",
                           "rental-records", "commission-payments", "commission-report", "documents"))
SHARED_ROUTES = frozenset(("login", "logout", "forgot-password", "reset-password"))


def division():
    return TRAVELERS if is_travelers() else CARS


def route_allowed(rule, active, args, view_args):
    """Classify registered routes (not a user-supplied redirect or URL prefix)."""
    prefix = "/we-sell-admin"
    if not rule.startswith(prefix + "/"):
        return False
    parts = rule[len(prefix):].strip("/").split("/")
    first = parts[0]
    if not first:
        tab = args.get("tab", "overview")
        section = args.get("section", "")
        return tab in TABS[active] and section in SECTIONS[active] and (not section or tab == "overview")
    if first == "employees" and len(parts) == 1:
        return True  # division-scoped roster, existing corporate owner authentication required
    if first == "employees" and parts[1:] in (["<int:identifier>", "hr"], ["record-requests"],
            ["time-attendance"], ["<int:identifier>", "time"], ["<int:identifier>", "time", "<int:sid>"],
            ["<int:identifier>", "time", "requests", "<int:rid>"],
            ["lifecycle"], ["<int:identifier>", "lifecycle"], ["<int:identifier>", "lifecycle", "<int:case_id>"],
            ["<int:identifier>", "documents"], ["<int:identifier>", "documents", "<doc_id>", "action"],
            ["<int:identifier>", "documents", "<doc_id>", "download"], ["<int:identifier>", "documents", "<doc_id>", "history"]):
        return active == CARS
    if first in ("staff", "staff-access"):
        return active == CARS  # individual staff routes enforce separate authorization
    if first in SHARED_ROUTES:
        return True
    if first == "reports":
        key = view_args.get("key")
        return key is None or key in REPORT_KEYS[active]
    if first == "inventory-sync":
        if len(parts) == 1 or parts[1] in ("dealership", "dealercenter"):
            return active == CARS
        return len(parts) == 2 and parts[1] == "rentals" and active == TRAVELERS
    return first in (CAR_ROUTES if active == CARS else TRAVEL_ROUTES)


def current_route_allowed():
    return route_allowed(request.url_rule.rule if request.url_rule else "",
                         division(), request.args, request.view_args or {})
