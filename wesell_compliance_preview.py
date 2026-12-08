"""Read-only company compliance assessment; no suspension or email actions."""
from datetime import datetime
from zoneinfo import ZoneInfo


def assess(documents, today):
    issues = []
    for kind in ('license', 'insurance'):
        verified = [d for d in documents if d['kind'] == kind and d['status'] == 'verified']
        if any(d['expires_on'] is not None and d['expires_on'] >= today for d in verified):
            continue
        if any(d['expires_on'] is None for d in verified):
            issues.append(kind + ': expiry/applicability requires manual review')
        elif verified:
            issues.append(kind + ': expired')
        else:
            issues.append(kind + ': no verified document')
    return issues


def main():
    from dotenv import load_dotenv
    load_dotenv()
    from rental_portal import db
    today = datetime.now(ZoneInfo('America/Los_Angeles')).date()
    with db() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        companies = conn.execute('SELECT id, company_name, approved FROM rental_companies ORDER BY id').fetchall()
        docs = conn.execute('SELECT company_id, kind, status, expires_on FROM rental_compliance_documents WHERE replaced_at IS NULL AND kind IN (?,?)', ('license','insurance')).fetchall()
    for c in companies:
        issues = assess([d for d in docs if d['company_id'] == c['id']], today)
        state = 'ADMIN NOT APPROVED' if not c['approved'] else ('REVIEW REQUIRED' if issues else 'LICENSE/INSURANCE CHECK PASSED')
        print(f"{c['company_name']}: {state}")
        for issue in issues:
            print('  - ' + issue)
    print('Preview only. No accounts, listings or reservations changed. No emails sent.')

if __name__ == '__main__':
    main()
