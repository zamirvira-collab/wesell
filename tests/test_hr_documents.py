"""Isolated HR signing security and document lifecycle regression tests."""
import ast
import io
import json
import os
import re
import secrets
import unittest
from datetime import timedelta
from functools import wraps
from hashlib import sha256
from unittest.mock import patch
from zipfile import ZipFile
from flask import Flask, Blueprint, abort, g, redirect, request, session, url_for
from cryptography.fernet import Fernet
from reportlab.pdfgen import canvas
from werkzeug.security import generate_password_hash
from test_hr import HRFixture, ROOT
from wesell_admin_employees import register_routes, update_roster, list_employees
from wesell_admin_divisions import current_route_allowed, division
from wesell_hr import init_schema
from wesell_staff_portal import digest, stamp, now, totp, mfa_cipher
from wesell_hr_documents import validate_pdf

class DocumentFixture(HRFixture):
    def execute(self, sql, args=()):
        return super().execute(sql.replace(" FOR UPDATE OF r,a,m","").replace(" FOR UPDATE OF r,a","").replace(" FOR UPDATE OF a,m",""),args)

def sample_pdf():
    stream=io.BytesIO()
    pdf=canvas.Canvas(stream)
    pdf.drawString(40,700,"Fictional employment document for isolated tests only.")
    pdf.showPage();pdf.save()
    return stream.getvalue()

class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.flags=patch.dict(os.environ,{"WESELL_HR_SIGNING_ENABLED":"1","WESELL_HR_DOCUMENT_KEY":Fernet.generate_key().decode(),
            "WESELL_HR_MFA_KEY":Fernet.generate_key().decode(),"WESELL_STAFF_PORTAL_ENABLED":"0","WESELL_STAFF_MFA_KEY":""})
        self.flags.start()
        self.addCleanup(self.flags.stop)
        self.fixture=DocumentFixture()
        self.addCleanup(self.fixture.conn.close)
        init_schema(self.fixture);init_schema(self.fixture)
        for col in ("encrypted_secret TEXT","last_counter INTEGER DEFAULT -1","enrollment_hash TEXT", "enrollment_expires TEXT", "enrollment_attempts INTEGER DEFAULT 0"):
            self.fixture.execute("ALTER TABLE wesell_staff_mfa ADD COLUMN "+col)
        self.fixture.execute("CREATE TRIGGER fixture_staff_defaults AFTER INSERT ON wesell_staff_accounts BEGIN UPDATE wesell_staff_accounts SET failed_attempts=COALESCE(failed_attempts,0),enabled=COALESCE(enabled,0) WHERE employee_id=NEW.employee_id; END;")
        self.fixture.execute("CREATE TABLE wesell_staff_dealers(employee_id INTEGER,dealer_id INTEGER)")
        self.fixture.execute("CREATE TABLE wesell_staff_activity(id INTEGER PRIMARY KEY,employee_id INTEGER,dealer_id INTEGER,action TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        self.fixture.execute("CREATE TABLE dealers(id INTEGER PRIMARY KEY,name TEXT,city TEXT)")
        with self.fixture.db() as c:
            for div,name,email in (("cars","Test Employee","one@example.test"),("cars","Different Person","two@example.test"),("travelers","Travel Person","travel@example.test")):
                update_roster(c,div,"create",{"name":name,"email":email,"role":"administration"})
            self.one=list_employees(c,"cars",query="one@")[0]["id"]
            self.two=list_employees(c,"cars",query="two@")[0]["id"]
            self.travel=list_employees(c,"travelers")[0]["id"]
        source=ast.parse((ROOT/"we_sell_admin_portal.py").read_text())
        nodes=[n for n in source.body if isinstance(n,ast.FunctionDef) and n.name in ("owner_required","csrf","verify_csrf")]
        env=dict(wraps=wraps,session=session,rental_db=self.fixture.db,g=g,redirect=redirect,url_for=url_for,
                 request=request,abort=abort,secrets=secrets)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<owner guards>","exec"),env)
        app=Flask(__name__,template_folder=str(ROOT/"templates"),static_folder=str(ROOT/"static"))
        app.config.update(TESTING=True,SECRET_KEY="fixture-only")
        bp=Blueprint("owner_portal",__name__,url_prefix="/we-sell-admin")
        @bp.before_request
        def guard():
            g.ws_admin_division=division()
            if not current_route_allowed(): abort(404)
        @bp.get("/login")
        def login(): return "login"
        @bp.get("/")
        def dashboard(): return "dashboard"
        @bp.post("/logout")
        def logout(): return "logout"
        register_routes(bp,self.fixture.db,env["owner_required"],env["csrf"],env["verify_csrf"])
        app.register_blueprint(bp)
        self.app=app
        self.owner=app.test_client()
        with self.owner.session_transaction() as s:
            s.update(we_sell_owner=True,owner_session_version=1,owner_csrf="owner-token")
        self.staff=app.test_client()
        self.prefix="/we-sell-admin"
        self.doc_url=f"{self.prefix}/employees/{self.one}/documents"
        self.password="Unique test password!"
        self.pdf=sample_pdf()
        self.token=secrets.token_hex(32)
        self.secret="JBSWY3DPEHPK3PXP"
        with self.fixture.db() as c:
            c.execute("""INSERT INTO wesell_staff_accounts(employee_id,enabled,password_hash,session_hash,session_expires,failed_attempts)
            VALUES(?,1,?,?,?,0)""",(self.one,generate_password_hash(self.password,method="pbkdf2:sha256:1000"),
                digest(self.token),stamp(now()+timedelta(hours=1))))
            c.execute("INSERT INTO wesell_staff_mfa(employee_id,encrypted_secret,last_counter) VALUES(?,?,?)",
                (self.one,mfa_cipher().encrypt(self.secret.encode()).decode(),int(now().timestamp())//30-1))
        with self.staff.session_transaction() as s:
            s.update(ws_staff_session=self.token,ws_staff_csrf="employee-token")

    def upload(self,purpose="signature"):
        result=self.owner.post(self.doc_url,data={"csrf":"owner-token","kind":"employment","title":"Sample employment agreement",
            "purpose":purpose,"pdf":(io.BytesIO(self.pdf),"sample.pdf")})
        self.assertEqual(result.status_code,303)
        row=self.fixture.execute("SELECT * FROM wesell_hr_documents ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row)
        self.assertNotEqual(bytes(row["pdf_encrypted"]),self.pdf)
        return row["id"]

    def action(self,doc,action):
        return self.owner.post(f"{self.doc_url}/{doc}/action",data={"csrf":"owner-token","action":action})

    def row(self,doc):
        return self.fixture.execute("SELECT * FROM wesell_hr_documents WHERE id=?",(doc,)).fetchone()

    def sign(self,doc,**extra):
        fields={"csrf":"employee-token","action":"sign","typed_name":"Test Employee","consent":"yes",
                "pdf_sha256":sha256(self.pdf).hexdigest(),"password":self.password,
                "otp":totp(self.secret,int(now().timestamp())//30)}
        return self.staff.post(f"{self.prefix}/staff/documents/{doc}",data=fields|extra)

    def test_document_lifecycle_and_signature(self):
        doc=self.upload()
        self.assertEqual(self.owner.get(self.doc_url).status_code,200)
        self.assertEqual(self.owner.get(f"{self.prefix}/employees/{self.one}/hr").status_code,200)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{doc}").status_code,404)
        self.assertEqual(self.action(doc,"publish").status_code,303)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/").status_code,200)
        self.assertIn(b"Employment Documents",self.staff.get(f"{self.prefix}/staff/").data)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/work/sales").status_code,404)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{doc}").status_code,200)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{doc}/download").data,self.pdf)
        for invalid in ({"consent":""},{"pdf_sha256":"123"},{"typed_name":"Different Person"}):
            self.assertEqual(self.sign(doc,**invalid).status_code,303)
            self.assertEqual(self.row(doc)["status"],"pending")
        self.assertEqual(self.sign(doc,csrf="bad").status_code,400)
        response=self.sign(doc)
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.row(doc)["status"],"signed")
        response=self.staff.get(f"{self.prefix}/staff/documents/{doc}/download?package=1")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers["Cache-Control"],"private, no-store")
        with ZipFile(io.BytesIO(response.data)) as zip:
            self.assertEqual(zip.read("original-sample.pdf"),self.pdf)
            receipt=json.loads(zip.read("signature-record.json"))
            self.assertEqual(receipt["pdf_sha256"],sha256(self.pdf).hexdigest())
            self.assertEqual(receipt["typed_signature"],"Test Employee")
            self.assertTrue(receipt["consent_version"])
        self.assertEqual(self.action(doc,"cancel").status_code,409)
        self.assertEqual(self.sign(doc).status_code,409)
        self.assertEqual(self.owner.get(f"{self.doc_url}/{doc}/history").status_code,200)
        replay=self.upload();self.action(replay,"publish");self.sign(replay,otp=totp(self.secret,self.fixture.execute("SELECT last_counter FROM wesell_staff_mfa WHERE employee_id=?",(self.one,)).fetchone()[0]))
        self.assertEqual(self.row(replay)["status"],"pending")

    def test_isolation_owner_guards_private_files_decline(self):
        private=self.upload("file")
        self.assertEqual(self.action(private,"publish").status_code,409)
        doc=self.upload();self.action(doc,"publish")
        self.assertEqual(self.staff.get(self.doc_url).status_code,302)
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{private}").status_code,404)
        self.assertEqual(self.owner.get(f"{self.prefix}/employees/{self.two}/documents/{doc}/download").status_code,404)
        self.assertEqual(self.owner.get(f"{self.prefix}/employees/{self.travel}/documents").status_code,404)
        anon=self.app.test_client()
        self.assertEqual(anon.get(f"{self.prefix}/staff/documents/{doc}/download").status_code,302)
        self.assertEqual(anon.get(f"{self.doc_url}/{doc}/download").status_code,302)
        self.sign(doc,action="decline")
        self.assertEqual(self.row(doc)["status"],"declined")
        self.assertIsNone(self.row(doc)["signature_encrypted"])
        invalid=self.upload();self.action(invalid,"cancel")
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{invalid}").status_code,404)

    def test_identity_failure_lock_and_archive(self):
        doc=self.upload();self.action(doc,"publish")
        for _ in range(5):
            self.sign(doc,password="wrong")
        self.assertEqual(self.row(doc)["status"],"pending")
        self.assertIsNotNone(self.fixture.execute("SELECT locked_until FROM wesell_staff_accounts WHERE employee_id=?",(self.one,)).fetchone()[0])
        self.sign(doc)
        self.assertEqual(self.row(doc)["status"],"pending")
        with self.fixture.db() as c:
            update_roster(c,"cars","archive",{"id":str(self.one)})
        self.assertEqual(self.staff.get(f"{self.prefix}/staff/documents/{doc}").status_code,302)

    def test_signing_only_employee_activation(self):
        url=f"{self.prefix}/staff-access/{self.two}"
        self.assertEqual(self.owner.get(url).status_code,200)
        self.assertEqual(self.owner.post(url,data={"csrf":"owner-token","action":"assign","dealer_id":"10"}).status_code,403)
        response=self.owner.post(url,data={"csrf":"owner-token","action":"invite"})
        self.assertEqual(response.status_code,200)
        activation=re.search(rb'<div class="code">([^<]+)</div>',response.data).group(1).decode()
        client=self.app.test_client()
        activate=f"{self.prefix}/staff/activate"
        with client.session_transaction() as s: s["ws_staff_csrf"]="employee-token"
        self.assertEqual(client.post(activate,data={"csrf":"employee-token","code":activation,"password":self.password}).status_code,303)
        response=client.get(activate)
        secret=re.search(rb'<div class="code">([^<]+)</div>',response.data).group(1).decode()
        with client.session_transaction() as s: s["ws_staff_csrf"]="employee-token"
        counter=int(now().timestamp())//30
        self.assertEqual(client.post(activate,data={"csrf":"employee-token","otp":totp(secret,counter-1)}).status_code,303)
        with client.session_transaction() as s: s["ws_staff_csrf"]="employee-token"
        login=f"{self.prefix}/staff/login"
        self.assertEqual(client.post(login,data={"csrf":"employee-token","email":"two@example.test","password":self.password,"otp":totp(secret,counter)}).status_code,303)
        self.assertEqual(client.get(f"{self.prefix}/staff/documents").status_code,200)
        doc=self.upload();self.action(doc,"publish")
        self.assertEqual(client.get(f"{self.prefix}/staff/documents/{doc}").status_code,404)
        self.assertEqual(client.get(f"{self.prefix}/staff/work/sales").status_code,404)

    def test_pdf_validation_and_upload_csrf(self):
        validate_pdf(self.pdf)
        for data in (b"not a PDF",b"%PDF-bad"):
            with self.assertRaises(ValueError): validate_pdf(data)
        result=self.owner.post(self.doc_url,data={"csrf":"bad","kind":"employment","title":"Unauthorized","purpose":"file","pdf":(io.BytesIO(self.pdf),"sample.pdf")})
        self.assertEqual(result.status_code,400)
        self.assertEqual(self.fixture.execute("SELECT COUNT(*) FROM wesell_hr_documents").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
