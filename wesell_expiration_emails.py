"""Run from WE-SELL project root. Preview by default; --send for delivery."""
import argparse
import os
import ssl
import smtplib
from email.message import EmailMessage
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

DAYS = (30, 14, 7, 3, 1)

def stage(days):
    return min((n for n in DAYS if days <= n), default=None) if days > 0 else None

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--test-email', help='Send a sample only to this address; no database changes')
    args = parser.parse_args()
    load_dotenv()
    host = os.getenv('SMTP_HOST') or 'smtp.gmail.com'
    user = os.getenv('SMTP_USER', '')
    password = os.getenv('SMTP_PASSWORD', '')
    sender = os.getenv('SMTP_FROM') or user
    port = int(os.getenv('SMTP_PORT', '587'))
    base = os.getenv('WESELL_PUBLIC_URL', '').rstrip('/')
    def send(to, company, kind, expiry, days):
        if not all((user, password, sender)):
            raise RuntimeError('SMTP_USER / SMTP_PASSWORD not configured')
        msg = EmailMessage()
        msg['From'], msg['To'] = sender, to
        msg['Subject'] = f'WE-SELL: document renewal due in {days} day(s)'
        msg.set_content(f'Hello {company},\n\nYour {kind} document expires on {expiry}. Please submit a renewed document for review.\n\n' + (f'{base}/rental-company/documents\n' if base else 'Sign in to WE-SELL and open Business Documents & Verification.\n') + '\nWE-SELL Compliance')
        context = ssl.create_default_context()
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as smtp:
                smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                smtp.ehlo(); smtp.starttls(context=context); smtp.ehlo()
                smtp.login(user, password); smtp.send_message(msg)
    if args.test_email:
        send(args.test_email, 'TEST COMPANY', 'TEST business license', 'TEST DATE', 30)
        print('Sample email sent. No company records changed.')
        return
    from rental_portal import db
    today = datetime.now(ZoneInfo('America/Los_Angeles')).date()
    with db() as conn:
        if args.send:
            conn.execute('''CREATE TABLE IF NOT EXISTS rental_expiration_email_log (
                document_id BIGINT NOT NULL REFERENCES rental_compliance_documents(id),
                expiry DATE NOT NULL, stage INTEGER NOT NULL,
                sent_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY(document_id, expiry, stage))''')
        rows = conn.execute('''SELECT DISTINCT ON (d.company_id,d.kind) d.id,d.kind,d.expires_on,c.company_name,c.email
            FROM rental_compliance_documents d JOIN rental_companies c ON c.id=d.company_id
            WHERE d.status='verified' AND d.replaced_at IS NULL AND c.approved=1
            ORDER BY d.company_id,d.kind,d.expires_on DESC NULLS FIRST,d.id DESC''').fetchall()
    count = 0
    for row in rows:
        expiry = row['expires_on']
        if expiry is None: continue
        days = (expiry-today).days
        n = stage(days)
        if n is None: continue
        if not args.send:
            print(f"Preview: {row['company_name']} / {row['kind']} / {days} days / stage {n}")
            count += 1; continue
        with db() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(?)', (int(row['id']),))
            current = conn.execute('''SELECT id,expires_on FROM rental_compliance_documents WHERE company_id=(SELECT company_id FROM rental_compliance_documents WHERE id=?) AND kind=? AND status='verified' AND replaced_at IS NULL ORDER BY expires_on DESC NULLS FIRST,id DESC LIMIT 1 FOR UPDATE''',(row['id'],row['kind'])).fetchone()
            if not current or current['id'] != row['id'] or current['expires_on'] != expiry: continue
            if conn.execute('SELECT 1 FROM rental_expiration_email_log WHERE document_id=? AND expiry=? AND stage<=?',(row['id'],expiry,n)).fetchone(): continue
            send(row['email'],row['company_name'],row['kind'].replace('_',' '),expiry,days)
            conn.execute('INSERT INTO rental_expiration_email_log(document_id,expiry,stage) VALUES (?,?,?)',(row['id'],expiry,n))
            count += 1
    print(f'{count} reminder(s) '+('sent' if args.send else 'eligible in preview (delivery history not checked)'))

if __name__ == '__main__':
    main()
