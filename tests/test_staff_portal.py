import os
import re
import sqlite3
import unittest
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from datetime import timedelta
from cryptography.fernet import Fernet
from unittest.mock import patch

from flask import Flask, Blueprint, abort, g, session, request
from wesell_staff_portal import register_staff_routes, permission, invoice_fields, totp, now
from wesell_admin_divisions import route_allowed

ROOT=Path(__file__).resolve().parents[1]


class StaffPortalTests(unittest.TestCase):
    def setUp(self):
        self.conn=sqlite3.connect(":memory:")
        self.conn.row_factory=sqlite3.Row
        self.conn.create_function("STRPOS",2,lambda text,query:text.find(query)+1)
        self.conn.executescript("""
            CREATE TABLE wesell_employee_roster(id INTEGER PRIMARY KEY,division TEXT,name TEXT,email TEXT,role TEXT,archived_at TEXT);
            INSERT INTO wesell_employee_roster VALUES(1,'cars','Sales Person','sales@example.test','sales',NULL);
            INSERT INTO wesell_employee_roster VALUES(2,'cars','Finance Person','finance@example.test','finance',NULL);
            INSERT INTO wesell_employee_roster VALUES(3,'travelers','Other Person','other@example.test','sales',NULL);
            CREATE TABLE wesell_staff_accounts(employee_id INTEGER PRIMARY KEY,password_hash TEXT,
                activation_hash TEXT UNIQUE,activation_expires TEXT,session_hash TEXT UNIQUE,session_expires TEXT,
                failed_attempts INTEGER DEFAULT 0,locked_until TEXT,enabled INTEGER DEFAULT 0);
            CREATE TABLE wesell_staff_mfa(employee_id INTEGER PRIMARY KEY,encrypted_secret TEXT,last_counter INTEGER DEFAULT -1,
                enrollment_hash TEXT UNIQUE,enrollment_expires TEXT,enrollment_attempts INTEGER DEFAULT 0);
            CREATE TABLE wesell_staff_dealers(employee_id INTEGER,dealer_id INTEGER,PRIMARY KEY(employee_id,dealer_id));
            CREATE TABLE wesell_staff_activity(id INTEGER PRIMARY KEY,employee_id INTEGER,dealer_id INTEGER,
                action TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE dealers(id INTEGER PRIMARY KEY,name TEXT,city TEXT,approved INTEGER,rejected_at TEXT,revoked_at TEXT,rejection_reason TEXT,payment_hold_invoice_id INTEGER,payment_hold_reason TEXT);
            INSERT INTO dealers VALUES(10,'Assigned Motors','San Diego',1,NULL,NULL,NULL,NULL,NULL);
            INSERT INTO dealers VALUES(20,'Private Motors','San Diego',0,NULL,NULL,NULL,NULL,NULL);
            CREATE TABLE wesell_dealer_invoices(id INTEGER PRIMARY KEY,dealer_id INTEGER,number TEXT,description TEXT,
                amount_cents INTEGER,issued_on TEXT,due_on TEXT,status TEXT DEFAULT 'open',UNIQUE(dealer_id,number));
            CREATE TABLE wesell_staff_hold_requests(id INTEGER PRIMARY KEY,invoice_id INTEGER,employee_id INTEGER,
                reason TEXT,status TEXT DEFAULT 'pending',submitted_at TEXT DEFAULT CURRENT_TIMESTAMP,reviewed_at TEXT,review_note TEXT);
            CREATE UNIQUE INDEX hold_pending ON wesell_staff_hold_requests(invoice_id) WHERE status IN ('pending','approved');
            CREATE TABLE wesell_dealer_agreement_drafts(id TEXT PRIMARY KEY,dealer_id INTEGER,fields_json TEXT,revision INTEGER,updated_at TEXT);
            CREATE TABLE wesell_staff_payment_reviews(id INTEGER PRIMARY KEY,invoice_id INTEGER,employee_id INTEGER,
                amount_cents INTEGER,reference TEXT,status TEXT DEFAULT 'pending',submitted_at TEXT DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT,review_note TEXT);
            CREATE UNIQUE INDEX review_invoice ON wesell_staff_payment_reviews(invoice_id) WHERE status IN ('pending','approved');
            CREATE UNIQUE INDEX review_reference ON wesell_staff_payment_reviews(reference) WHERE status IN ('pending','approved');
            CREATE TABLE wesell_dealer_agreements(dealer_id INTEGER,title TEXT,term_months INTEGER,status TEXT,sent_at TEXT,owner_trashed_at TEXT);
            CREATE TABLE wesell_dealer_documents(dealer_id INTEGER,status TEXT);
        """)
        self.flag=patch.dict(os.environ,{"WESELL_STAFF_PORTAL_ENABLED":"1","WESELL_STAFF_MFA_KEY":Fernet.generate_key().decode()})
        self.flag.start()
        app=Flask(__name__,template_folder=str(ROOT/"templates"),static_folder=str(ROOT/"static"))
        app.secret_key="test-only"
        app.testing=True
        bp=Blueprint("owner_portal",__name__,url_prefix="/we-sell-admin")
        @bp.before_request
        def set_division():
            g.ws_admin_division="travelers" if request.host.startswith("travelers.") else "cars"
        def owner_required(fn):
            @wraps(fn)
            def guard(*args,**kwargs):
                if not session.get("we_sell_owner"):
                    abort(403)
                return fn(*args,**kwargs)
            return guard
        def verify_owner():
            if request.form.get("csrf")!="owner-test":
                abort(400)
        @bp.get("/employees")
        @owner_required
        def employee_management():
            return "owner"
        register_staff_routes(bp,self.db,owner_required,lambda:"owner-test",verify_owner)
        app.register_blueprint(bp)
        self.app=app
        self.client=app.test_client()

    @contextmanager
    def db(self):
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def execute(self,sql,params=()):
        return self.conn.execute(sql.replace(" FOR UPDATE OF h,i","").replace(" FOR UPDATE OF p,i","").replace(" FOR UPDATE OF r,a,m","").replace(" FOR UPDATE OF r,a","").replace(" FOR UPDATE",""),params)

    def tearDown(self):
        self.flag.stop()
        self.conn.close()

    def provision(self,identifier):
        with self.client.session_transaction() as s:
            s["we_sell_owner"]=True
        url=f"/we-sell-admin/staff-access/{identifier}"
        response=self.client.post(url,data={"action":"assign","dealer_id":"10","csrf":"owner-test"})
        self.assertEqual(response.status_code,200)
        response=self.client.post(url,data={"action":"invite","csrf":"owner-test"})
        self.assertEqual(response.status_code,200)
        code=re.search(rb'<div class="code">([^<]+)</div>',response.data).group(1).decode()
        self.assertNotEqual(code,self.conn.execute("SELECT activation_hash FROM wesell_staff_accounts WHERE employee_id=?",(identifier,)).fetchone()[0])
        with self.client.session_transaction() as s:
            s.clear()
            s["ws_staff_csrf"]="staff-test"
        activate="/we-sell-admin/staff/activate"
        password="Test only long password!"
        self.assertEqual(self.client.post(activate,data={"code":code,"password":password,"csrf":"staff-test"}).status_code,303)
        response=self.client.get(activate)
        secret=re.search(rb'<div class="code">([^<]+)</div>',response.data).group(1).decode()
        self.assertNotIn(secret,self.conn.execute("SELECT encrypted_secret FROM wesell_staff_mfa").fetchone()[0])
        self.assertEqual(self.client.get("/we-sell-admin/staff/").status_code,302)
        with self.client.session_transaction() as s:
            s["ws_staff_csrf"]="staff-test"
            self.assertNotIn("ws_staff_session",s)
        current=now()
        counter=int(current.timestamp())//30
        self.assertEqual(self.client.post(activate,data={"otp":totp(secret,counter),"csrf":"staff-test"}).status_code,303)
        with self.client.session_transaction() as s:
            s["ws_staff_csrf"]="staff-test"
        self.assertIn(b"invalid or expired",self.client.post(activate,data={"code":code,"password":password,"csrf":"staff-test"}).data)
        email="sales" if identifier==1 else "finance"
        login="/we-sell-admin/staff/login"
        form={"email":email+"@example.test","password":password,"csrf":"staff-test"}
        self.assertEqual(self.client.post(login,data=form).status_code,200)
        self.assertEqual(self.client.post(login,data={**form,"otp":totp(secret,counter)}).status_code,200)
        with patch("wesell_staff_portal.now",return_value=current+timedelta(seconds=30)):
            self.assertEqual(self.client.post(login,data={**form,"otp":totp(secret,counter+1)}).status_code,303)
        with self.client.session_transaction() as s:
            self.assertNotIn("we_sell_owner",s)
            s["ws_staff_csrf"]="staff-test"

    def test_password_hash_works_without_scrypt(self):
        with patch("hashlib.scrypt", side_effect=AttributeError("scrypt unavailable"), create=True):
            self.provision(1)
        stored=self.conn.execute("SELECT password_hash FROM wesell_staff_accounts WHERE employee_id=1").fetchone()[0]
        self.assertTrue(stored.startswith("pbkdf2:sha256:1000000$"))
        self.assertNotIn("Test only long password!",stored)

    def test_sales_scope_and_read_only(self):
        self.provision(1)
        home=self.client.get("/we-sell-admin/staff/")
        self.assertIn(b"Payment status",home.data)
        self.assertNotIn(b"Administration",home.data)
        self.assertEqual(self.client.get("/we-sell-admin/employees").status_code,403)
        self.assertEqual(self.client.get("/we-sell-admin/staff-access/2").status_code,403)
        for path in ("finance","administration","agreements"):
            self.assertEqual(self.client.get("/we-sell-admin/staff/work/"+path).status_code,403)
        sales="/we-sell-admin/staff/work/sales"
        self.assertEqual(self.client.get(sales+"?dealer_id=20").status_code,404)
        self.assertEqual(self.client.post(sales,data={"dealer_id":"10","action":"note","note":"Follow up","csrf":"wrong"}).status_code,400)
        self.assertEqual(self.client.post(sales,data={"dealer_id":"10","action":"note","note":"Follow up","csrf":"staff-test"}).status_code,303)
        self.assertEqual(self.client.post("/we-sell-admin/staff/work/payments",data={"dealer_id":"10","action":"note","note":"fake","csrf":"staff-test"}).status_code,403)
        self.assertNotIn(b"Private Motors",self.client.get(sales).data)
        draft={"action":"agreement_draft","dealer_id":"10","term_months":"3","monthly_price":"125.00","start_date":"2026-12-17","inventory_limit":"100","renewal":"expires","csrf":"staff-test"}
        with patch("wesell_agreement_profiles.draft_fields",return_value={"term_months":"3"}):
            self.assertEqual(self.client.post(sales,data={**draft,"dealer_id":"20"}).status_code,404)
            self.assertEqual(self.client.post(sales,data=draft).status_code,303)
        self.assertEqual(self.conn.execute("SELECT dealer_id FROM wesell_dealer_agreement_drafts").fetchone()[0],10)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM wesell_staff_activity WHERE action='sales_note'").fetchone()[0],1)

    def test_finance_scope_and_revocation(self):
        self.provision(2)
        home=self.client.get("/we-sell-admin/staff/")
        self.assertIn(b"Finance",home.data)
        self.assertNotIn(b"Administration",home.data)
        path="/we-sell-admin/staff/work/finance"
        form={"action":"invoice","dealer_id":"10","number":"TEST-1","description":"Test invoice",
              "amount":"100.50","issued":"2026-12-17","due":"2027-01-17","csrf":"staff-test"}
        self.assertEqual(self.client.post(path,data={**form,"dealer_id":"20"}).status_code,404)
        self.assertEqual(self.client.post(path,data=form).status_code,303)
        self.assertEqual(self.client.post(path,data=form).status_code,409)
        self.assertEqual(self.client.post(path,data={**form,"action":"paid"}).status_code,403)
        invoice=self.conn.execute("SELECT amount_cents,status FROM wesell_dealer_invoices").fetchone()
        self.assertEqual(tuple(invoice),(10050,"open"))
        self.assertEqual(self.client.get("/we-sell-admin/staff/work/sales").status_code,403)
        self.conn.execute("UPDATE wesell_dealer_invoices SET due_on='2020-01-01'")
        hold={"action":"hold_request","dealer_id":"10","invoice_id":"1","reason":"Due invoice, notice verified","csrf":"staff-test"}
        self.assertEqual(self.client.post(path,data=hold).status_code,303)
        self.assertEqual(self.client.post(path,data=hold).status_code,409)
        hold_url="/we-sell-admin/staff/hold-requests"
        approval={"hold_id":"1","action":"approve","review_note":"Confirmed due and no promotion","csrf":"owner-test"}
        self.assertEqual(self.client.post(hold_url,data={**approval,"verified":"yes"}).status_code,403)
        with self.app.test_client() as owner:
            with owner.session_transaction() as sess:sess["we_sell_owner"]=True
            self.assertEqual(owner.get(hold_url).status_code,200)
            self.assertEqual(owner.post(hold_url,data=approval).status_code,400)
            self.assertEqual(owner.post(hold_url,data={**approval,"verified":"yes"}).status_code,303)
        self.assertEqual(tuple(self.conn.execute("SELECT approved,payment_hold_invoice_id FROM dealers WHERE id=10").fetchone()),(1,1))
        payment={"action":"payment_review","dealer_id":"10","invoice_id":"1","reference":"TX-TEST-123","csrf":"staff-test"}
        self.assertEqual(self.client.post(path,data={**payment,"dealer_id":"20"}).status_code,404)
        self.assertEqual(self.client.post(path,data=payment).status_code,303)
        self.assertEqual(self.client.post(path,data=payment).status_code,409)
        self.assertEqual(self.conn.execute("SELECT status FROM wesell_dealer_invoices").fetchone()[0],"open")
        verify="/we-sell-admin/staff/payment-reviews"
        self.assertEqual(self.client.get(verify).status_code,403)
        form={"review_id":"1","action":"approve","review_note":"Verified external processor","csrf":"owner-test"}
        self.assertEqual(self.client.post(verify,data={**form,"verified":"yes"}).status_code,403)
        with self.app.test_client() as owner:
            with owner.session_transaction() as s:s["we_sell_owner"]=True
            self.assertIn(b"TX-TEST-123",owner.get(verify).data)
            self.assertEqual(owner.post(verify,data=form).status_code,400)
            self.assertEqual(owner.post(verify,data={**form,"verified":"yes"}).status_code,303)
            self.assertEqual(owner.post(verify,data={**form,"verified":"yes"}).status_code,409)
        self.assertEqual(self.conn.execute("SELECT status FROM wesell_dealer_invoices").fetchone()[0],"paid")
        self.assertEqual(tuple(self.conn.execute("SELECT approved,payment_hold_invoice_id FROM dealers WHERE id=10").fetchone()),(1,None))
        with self.app.test_client() as owner:
            with owner.session_transaction() as s:s["we_sell_owner"]=True
            self.assertEqual(owner.post("/we-sell-admin/staff-access/2",data={"action":"revoke","csrf":"owner-test"}).status_code,200)
        self.assertEqual(self.client.get(path).status_code,302)

    def test_feature_flag_and_division(self):
        self.assertEqual(self.client.get("/we-sell-admin/staff/login",base_url="https://travelers.gowesell.com").status_code,404)
        self.assertFalse(route_allowed("/we-sell-admin/staff/", "travelers",{},{}))
        self.assertTrue(route_allowed("/we-sell-admin/staff/", "cars",{},{}))
        with patch.dict(os.environ,{"WESELL_STAFF_PORTAL_ENABLED":"0"}):
            self.assertEqual(self.client.get("/we-sell-admin/staff/login").status_code,404)
        with patch.dict(os.environ,{"WESELL_STAFF_MFA_KEY":""}):
            self.assertEqual(self.client.get("/we-sell-admin/staff/login").status_code,404)
        self.assertIsNone(permission("administration","finance"))

    def test_mfa_revoke_clears_secret_and_login(self):
        self.provision(1)
        with self.app.test_client() as owner:
            with owner.session_transaction() as sess:
                sess["we_sell_owner"]=True
            self.assertEqual(owner.post("/we-sell-admin/staff-access/1",data={"action":"revoke","csrf":"owner-test"}).status_code,200)
        self.assertIsNone(self.conn.execute("SELECT encrypted_secret FROM wesell_staff_mfa WHERE employee_id=1").fetchone())
        self.assertEqual(self.client.get("/we-sell-admin/staff/").status_code,302)

    def test_totp_rfc_vector(self):
        # RFC 6238 SHA-1 test secret, 59 seconds, 6 digit truncation.
        self.assertEqual(totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",1),"287082")

    def test_invalid_invoice(self):
        with self.assertRaises(ValueError):
            invoice_fields({"number":"X","description":"X","amount":"-10","issued":"2026-12-17","due":"2026-12-18"})
