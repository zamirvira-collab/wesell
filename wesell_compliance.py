import os
from datetime import datetime
from zoneinfo import ZoneInfo
from wesell_compliance_preview import assess


def enforcement_enabled():
    return os.getenv(
        "WESELL_COMPLIANCE_ENFORCEMENT", "0"
    ) == "1"


def compliance_issues(conn, company_id):
    today = datetime.now(
        ZoneInfo("America/Los_Angeles")
    ).date()

    documents = conn.execute(
        """SELECT kind, status, expires_on
           FROM rental_compliance_documents
           WHERE company_id = ? AND replaced_at IS NULL""",
        (company_id,)
    ).fetchall()

    return assess(documents, today)


def service_allowed(conn, company_id):
    company = conn.execute(
        "SELECT approved FROM rental_companies WHERE id = ? AND closed_at IS NULL",
        (company_id,)
    ).fetchone()

    if not company or not company["approved"]:
        return False

    if not policies_accepted(conn, company_id):
        return False

    if not enforcement_enabled():
        return True

    return not compliance_issues(conn, company_id)


def policies_accepted(conn, company_id):
    company = conn.execute(
        """SELECT terms_accepted,
                  compliance_accepted,
                  terms_accepted_at,
                  terms_version
           FROM rental_companies
           WHERE id = ? AND closed_at IS NULL""",
        (company_id,)
    ).fetchone()

    return bool(
        company
        and company["terms_accepted"]
        and company["compliance_accepted"]
        and company["terms_accepted_at"]
        and company["terms_version"] == "2.5"
    )
