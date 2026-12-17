"""Time & attendance: immutable punches, accurate elapsed intervals and authorized review."""
import ast
import json
import os
import secrets
import unittest
from datetime import date,datetime,timedelta,timezone
from functools import wraps
from unittest.mock import patch
from cryptography.fernet import Fernet
from flask import Flask, Blueprint, abort, g, redirect, request, session, url_for
from werkzeug.exceptions import NotFound
from werkzeug.security import generate_password_hash

from test_hr import ROOT
from test_hr_documents import DocumentFixture
from wesell_admin_employees import list_employees, register_routes, update_roster
from wesell_admin_divisions import route_allowed
from wesell_hr import init_schema
from wesell_staff_portal import digest, mfa_cipher, now as staff_now, stamp
from wesell_hr_time import (punch, latest_punch, shift_record, snapshot, totals, iso, dates_report, parse_local,
    propose, decide, correction_record, review_shift, open_shift, counts, validate_proposal)

UTC=timezone.utc
T0=datetime(2026,12,14,16,tzinfo=UTC)
WEEK=date(2026,12,14)

def corrected(start,end,**extra):
    return {"action":"correction","zone":"utc","start":start.strftime("%Y-%m-%dT%H:%M:%S"),
            "end":end.strftime("%Y-%m-%dT%H:%M:%S"),"reason":"incorrect_punch","confirm":"yes"}|extra

class TimeTests(unittest.TestCase):
    def setUp(self):
        self.flags=patch.dict(os.environ,{"WESELL_HR_SIGNING_ENABLED":"1","WESELL_HR_DOCUMENT_KEY":Fernet.generate_key().decode(),
            "WESELL_HR_MFA_KEY":Fernet.generate_key().decode(),"WESELL_STAFF_PORTAL_ENABLED":"0","WESELL_STAFF_MFA_KEY":""})
        self.flags.start();self.addCleanup(self.flags.stop)
        self.fixture=DocumentFixture();self.addCleanup(self.fixture.conn.close)
        init_schema(self.fixture);init_schema(self.fixture)
        for col in ("encrypted_secret TEXT","last_counter INTEGER DEFAULT -1","enrollment_hash TEXT"):
            self.fixture.execute("ALTER TABLE wesell_staff_mfa ADD COLUMN "+col)
        with self.fixture.db() as c:
            for div,name,email in (("cars","Fixture Employee","one@example.test"),("cars","Other Employee","two@example.test"),("travelers","Travel Employee","travel@example.test")):
                update_roster(c,div,"create",{"name":name,"email":email,"role":"administration"})
            self.one=list_employees(c,"cars",query="one@")[0]["id"]
            self.two=list_employees(c,"cars",query="two@")[0]["id"]
            self.travel=list_employees(c,"travelers")[0]["id"]
            self.tokens={}
            for identifier in (self.one,self.two):
                token=secrets.token_hex(32);self.tokens[identifier]=token
                c.execute("""INSERT INTO wesell_staff_accounts(employee_id,enabled,password_hash,session_hash,session_expires,failed_attempts)
                 VALUES(?,1,?,?,?,0)""",(identifier,generate_password_hash("Fixture long password!",method="pbkdf2:sha256:1000"),
                    digest(token),stamp(staff_now()+timedelta(hours=1))))
                c.execute("INSERT INTO wesell_staff_mfa(employee_id,encrypted_secret,last_counter) VALUES(?,?,?)",
                    (identifier,mfa_cipher().encrypt(b"JBSWY3DPEHPK3PXP").decode(),int(staff_now().timestamp())//30-1))

    def clock(self, action, offset, identifier=None, expected=None,base=T0):
        identifier=identifier or self.one
        with self.fixture.db() as c:
            last=latest_punch(c,identifier)
            punch(c,identifier,{"action":action,"expected":str(last["id"] if last else 0) if expected is None else expected},
                  stamp=base+timedelta(minutes=offset))

    def current(self,identifier=None):
        return open_shift(self.fixture,identifier or self.one)

    def record(self,sid,identifier=None):
        return shift_record(self.fixture,identifier or self.one,sid)

    def propose(self,sid,form,actor="employee",identifier=None):
        with self.fixture.db() as c:
            if sid and "expected_revision" not in form:
                form=form|{"expected_revision":str(shift_record(c,identifier or self.one,sid)["revision"])}
            return propose(c,identifier or self.one,sid,actor,form,stamp=T0+timedelta(days=6))

    def decision(self,rid,action,identifier=None,**more):
        with self.fixture.db() as c:
            return decide(c,identifier or self.one,rid,{"action":action,"confirm":"yes",**more})

    def test_clock_and_actual_breaks_no_automatic_deductions(self):
        self.clock("in",0)
        sid=self.current()["id"]
        with self.assertRaises(ValueError): self.clock("in",1)
        with self.assertRaises(ValueError): self.clock("rest_start",1,expected="0")
        self.clock("rest_start",120); self.clock("rest_end",130)
        self.clock("meal_start",240)
        with self.assertRaises(ValueError): self.clock("out",255)
        self.clock("meal_end_duty_free",270)
        self.clock("meal_start",360); self.clock("meal_end_worked",380)
        self.clock("meal_start",420); self.clock("meal_end_duty_free",435)
        self.clock("out",540)
        row=self.record(sid);result=totals(snapshot(row))
        self.assertEqual(result,{"elapsed":32400,"meal":1800,"rest":600,"recorded":30600})
        self.assertIsNone(self.current())
        self.assertEqual(self.fixture.execute("SELECT COUNT(*) FROM wesell_hr_time_punches WHERE shift_id=?",(sid,)).fetchone()[0],10)
        shifts,days,total=dates_report(self.fixture,self.one,WEEK)
        self.assertEqual(days[0]["recorded"],30600)
        self.assertEqual(total["recorded"],30600)
        self.assertTrue(shifts[0]["meal_review"])
        self.assertEqual(counts(self.fixture)["unreviewed"],1)

    def test_review_and_correction_preserve_original(self):
        self.clock("in",0);sid=self.current()["id"];self.clock("out",480)
        with self.fixture.db() as c:
            review_shift(c,self.one,sid,{"action":"review","confirm":"yes","expected_revision":str(self.record(sid)["revision"])})
        self.assertIsNotNone(self.record(sid)["reviewed_at"])
        with self.fixture.db() as c:
            with self.assertRaises(ValueError): review_shift(c,self.one,sid,{"action":"reopen","confirm":"yes","expected_revision":"-1"})
        raw_before=[tuple(r) for r in self.fixture.execute("SELECT * FROM wesell_hr_time_punches WHERE shift_id=? ORDER BY id",(sid,)).fetchall()]
        with self.assertRaises(ValueError): self.propose(sid,corrected(T0-timedelta(minutes=10),T0+timedelta(hours=8),expected_revision="-1"))
        rid=self.propose(sid,corrected(T0-timedelta(minutes=10),T0+timedelta(hours=8)))
        with self.assertRaises(ValueError): self.propose(sid,corrected(T0,T0+timedelta(hours=9)))
        with self.assertRaises(NotFound): self.decision(rid,"approve",identifier=self.two)
        self.assertEqual(self.decision(rid,"approve"),sid)
        self.assertIsNone(self.record(sid)["reviewed_at"])
        self.assertEqual(snapshot(self.record(sid))["start"],iso(T0-timedelta(minutes=10)))
        r=correction_record(self.fixture,self.one,rid)
        self.assertEqual(r["status"],"approved")
        self.assertEqual(json.loads(r["previous_json"])["start"],iso(T0))
        self.assertEqual(raw_before,[tuple(x) for x in self.fixture.execute("SELECT * FROM wesell_hr_time_punches WHERE shift_id=? ORDER BY id",(sid,)).fetchall()])
        with self.assertRaises(ValueError): self.decision(rid,"approve")
        with self.fixture.db() as c:
            review_shift(c,self.one,sid,{"action":"review","confirm":"yes","expected_revision":str(self.record(sid)["revision"])})
            review_shift(c,self.one,sid,{"action":"reopen","confirm":"yes","expected_revision":str(self.record(sid)["revision"])})
        actions=[r[0] for r in self.fixture.execute("SELECT action FROM wesell_hr_time_audit WHERE shift_id=? ORDER BY id",(sid,)).fetchall()]
        self.assertEqual(actions,["reviewed","review_reset","correction_applied","reviewed","review_reopened"])

    def test_missed_shift_overlap_and_stale_open_record(self):
        self.clock("in",0);sid=self.current()["id"]
        rid=self.propose(sid,corrected(T0,T0+timedelta(hours=2)))
        self.clock("rest_start",30);self.clock("rest_end",40)
        with self.assertRaises(ValueError):self.decision(rid,"approve")
        self.decision(rid,"deny",decision_reason="clarification")
        self.assertEqual(correction_record(self.fixture,self.one,rid)["status"],"denied")
        rid=self.propose(sid,corrected(T0,T0+timedelta(hours=2),
            bk_0="rest",bs_0=(T0+timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S"),
            be_0=(T0+timedelta(minutes=40)).strftime("%Y-%m-%dT%H:%M:%S")))
        self.decision(rid,"approve")
        self.assertIsNone(self.current())
        self.assertEqual(self.fixture.execute("SELECT COUNT(*) FROM wesell_hr_time_punches WHERE shift_id=? AND kind='out'",(sid,)).fetchone()[0],0)
        overlap=self.propose(None,corrected(T0,T0+timedelta(hours=1),reason="missing_shift"))
        with self.assertRaises(ValueError):self.decision(overlap,"approve")
        self.decision(overlap,"deny",decision_reason="overlap")
        new=self.propose(None,corrected(T0+timedelta(hours=3),T0+timedelta(hours=4),reason="missing_shift"),actor="owner")
        second=self.decision(new,"approve")
        self.assertEqual(self.record(second)["source"],"correction")
        self.assertEqual(self.fixture.execute("SELECT COUNT(*) FROM wesell_hr_time_punches WHERE shift_id=?",(second,)).fetchone()[0],0)

    def test_dst_and_cross_midnight_reporting(self):
        for value in ("2026-03-08T02:30","2026-11-01T01:30"):
            with self.assertRaises(ValueError):parse_local(value,"pacific")
        self.assertEqual(parse_local("2026-11-01T09:30","utc"),datetime(2026,11,1,9,30,tzinfo=UTC))
        start=datetime(2026,12,15,7,30,tzinfo=UTC)
        self.clock("in",0,base=start)
        self.clock("out",120,base=start)
        _,days,total=dates_report(self.fixture,self.one,WEEK)
        self.assertEqual((days[0]["recorded"],days[1]["recorded"],total["recorded"]),(1800,5400,7200))
        with self.assertRaises(ValueError):validate_proposal(corrected(T0,T0+timedelta(hours=3)),T0)
        with self.assertRaises(ValueError):validate_proposal(corrected(T0,T0+timedelta(hours=1),bk_0="rest",
            bs_0="2026-12-14T16:20",be_0="2026-12-14T17:20"),T0+timedelta(hours=2))

    def test_http_security_templates_and_csv(self):
        source=ast.parse((ROOT/"we_sell_admin_portal.py").read_text())
        nodes=[n for n in source.body if isinstance(n,ast.FunctionDef) and n.name in ("owner_required","csrf","verify_csrf")]
        env=dict(wraps=wraps,session=session,rental_db=self.fixture.db,g=g,redirect=redirect,url_for=url_for,request=request,abort=abort,secrets=secrets)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<owner guards>","exec"),env)
        app=Flask(__name__,template_folder=str(ROOT/"templates"),static_folder=str(ROOT/"static"))
        app.config.update(TESTING=True,SECRET_KEY="fixture-only")
        bp=Blueprint("owner_portal",__name__,url_prefix="/we-sell-admin")
        @bp.before_request
        def guard():
            g.ws_admin_division="travelers" if request.host.startswith("travelers.") else "cars"
            if not route_allowed(request.url_rule.rule,g.ws_admin_division,request.args,request.view_args or {}): abort(404)
        @bp.get("/login")
        def login(): return "login"
        @bp.get("/")
        def dashboard(): return "dashboard"
        @bp.post("/logout")
        def logout(): return "logout"
        register_routes(bp,self.fixture.db,env["owner_required"],env["csrf"],env["verify_csrf"]);app.register_blueprint(bp)
        owner,staff,other,anon=[app.test_client() for _ in range(4)]
        with owner.session_transaction() as s:s.update(we_sell_owner=True,owner_session_version=1,owner_csrf="owner-token")
        for client,ident in ((staff,self.one),(other,self.two)):
            with client.session_transaction() as s:s.update(ws_staff_session=self.tokens[ident],ws_staff_csrf="staff-token")
        base="/we-sell-admin";home=f"{base}/staff/time";queue=f"{base}/employees/time-attendance"
        personal=f"{base}/employees/{self.one}/time"
        self.assertEqual(anon.get(queue).status_code,302)
        self.assertEqual(anon.get(home).status_code,302)
        self.assertEqual(staff.get(queue).status_code,302)
        self.assertEqual(owner.get(home).status_code,302)
        self.assertEqual(owner.get(queue,base_url="http://travelers.example.test").status_code,404)
        self.assertIn(b"Time &amp; Attendance",staff.get(f"{base}/staff/").data)
        self.assertEqual(staff.get(home+"?week=2026-12-15").status_code,400)
        with patch("wesell_hr_time.now",return_value=T0):
            self.assertEqual(staff.post(home,data={"action":"in","expected":"0","csrf":"bad"}).status_code,400)
            self.assertEqual(staff.post(home,data={"action":"in","expected":"0","csrf":"staff-token"}).status_code,303)
        sid=self.current()["id"];last=latest_punch(self.fixture,self.one)["id"]
        with patch("wesell_hr_time.now",return_value=T0+timedelta(hours=8)):
            self.assertEqual(staff.post(home,data={"action":"out","expected":str(last),"csrf":"staff-token"}).status_code,303)
        staff_shift=f"{home}/{sid}"
        owner_shift=f"{personal}/{sid}"
        self.assertEqual(other.get(staff_shift).status_code,404)
        self.assertEqual(owner.get(f"{base}/employees/{self.two}/time/{sid}").status_code,404)
        self.assertEqual(staff.post(staff_shift,data={"csrf":"staff-token","action":"review","confirm":"yes"}).status_code,400)
        for client,url,label in [(owner,queue,"Time &amp; Attendance"),(owner,personal+"?week=2026-12-14","Weekly time report"),
             (owner,owner_shift,"Original clock punches"),(staff,home+"?week=2026-12-14","Your weekly time report"),
             (staff,staff_shift,"Request a correction")]:
            response=client.get(url)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers["Cache-Control"],"private, no-store")
            self.assertIn(label,response.get_data(as_text=True))
        with patch("wesell_hr_time.now",return_value=T0+timedelta(hours=12)):
            response=staff.post(staff_shift,data=corrected(T0,T0+timedelta(hours=8,minutes=15),csrf="staff-token",expected_revision=str(self.record(sid)["revision"])))
        self.assertEqual(response.status_code,303)
        staff_request=response.location
        self.assertEqual(staff.get(staff_request).status_code,200)
        self.assertEqual(other.get(staff_request).status_code,404)
        rid=int(staff_request.rsplit("/",1)[-1])
        owner_request=f"{personal}/requests/{rid}"
        self.assertEqual(owner.get(owner_request).status_code,200)
        self.assertEqual(staff.get(owner_request).status_code,302)
        self.assertEqual(owner.post(owner_request,data={"action":"approve","confirm":"yes","csrf":"wrong"}).status_code,400)
        self.assertEqual(owner.post(owner_request,data={"action":"approve","confirm":"yes","csrf":"owner-token"}).status_code,303)
        self.assertIn(b"Accepted",staff.get(staff_request).data)
        self.assertEqual(owner.post(owner_shift,data={"action":"review","confirm":"yes","csrf":"owner-token","expected_revision":str(self.record(sid)["revision"])}).status_code,303)
        self.assertIn(b"Reviewed",staff.get(staff_shift).data)
        for client,url in [(staff,home),(owner,personal)]:
            res=client.get(url+"?week=2026-12-14&download=csv")
            self.assertEqual(res.status_code,200)
            self.assertIn("attachment",res.headers["Content-Disposition"])
            self.assertIn(b"29700",res.data)
            self.assertEqual(res.headers["Cache-Control"],"private, no-store")
        with self.fixture.db() as c:update_roster(c,"cars","archive",{"id":str(self.one)})
        self.assertEqual(staff.get(home).status_code,302)

if __name__=="__main__":
    unittest.main()
