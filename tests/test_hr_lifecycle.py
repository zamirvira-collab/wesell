"""Lifecycle case transitions, isolation, review controls and owner-only routes."""
import ast
import os
import secrets
import unittest
from datetime import date
from functools import wraps
from flask import Flask, Blueprint, abort, g, redirect, request, session, url_for
from werkzeug.exceptions import NotFound
from test_hr import HRFixture, HRPostgresFixture, ROOT
from wesell_admin_employees import register_routes, update_roster, list_employees
from wesell_admin_divisions import route_allowed
from wesell_hr import init_schema
from wesell_hr_lifecycle import (TEMPLATES, create_case, update_case, get_case,
                                tasks_for, case_rows, lifecycle_totals)

TODAY=date(2026,12,17)

class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture=HRPostgresFixture(os.environ["WESELL_TEST_PG_SOCKET"]) if os.environ.get("WESELL_TEST_PG_SOCKET") else HRFixture()
        self.addCleanup(self.fixture.conn.close)
        init_schema(self.fixture);init_schema(self.fixture)
        with self.fixture.db() as c:
            for div,name,email in (("cars","Fixture Employee","fixture@example.test"),("cars","Other Employee","other@example.test"),
                                   ("travelers","Travel Employee","travel@example.test")):
                update_roster(c,div,"create",{"name":name,"email":email,"role":"administration"})
            self.one=list_employees(c,"cars",query="fixture@")[0]["id"]
            self.two=list_employees(c,"cars",query="other@")[0]["id"]
            self.travel=list_employees(c,"travelers")[0]["id"]

    def start(self, kind="onboarding", identifier=None, effective="2026-12-18"):
        with self.fixture.db() as c:
            return create_case(c,identifier or self.one,{"kind":kind,"effective_on":effective})

    def update(self, case, action, identifier=None, **fields):
        with self.fixture.db() as c:
            update_case(c,identifier or self.one,case,{"action":action,**fields})

    def case(self,case):
        with self.fixture.db() as c:
            return get_case(c,self.one,case)[1]

    def tasks(self,case):
        with self.fixture.db() as c:
            return tasks_for(c,case)

    def test_onboarding_progress_close_reopen_and_no_side_effects(self):
        case=self.start()
        self.assertEqual(len(self.tasks(case)),len(TEMPLATES["onboarding"]))
        self.assertEqual(self.case(case)["status"],"open")
        for bad in ({"task_key":"employment_profile","status":"completed"},
                    {"task_key":"eligibility","status":"not_applicable","confirm":"yes"},
                    {"task_key":"equipment","status":"not_applicable","confirm":"yes","due_on":"2027-02-30"}):
            with self.assertRaises(ValueError): self.update(case,"task",**bad)
        with self.assertRaises(ValueError): self.update(case,"complete",confirm="yes")
        with self.assertRaises(ValueError): self.start("offboarding")
        self.update(case,"task",task_key="payroll",status="pending",due_on="2026-12-16")
        with self.fixture.db() as c:
            totals=lifecycle_totals(c,TODAY)
            self.assertEqual((totals["onboarding"],totals["offboarding"],totals["overdue"]),(1,0,1))
            self.assertEqual(case_rows(c,TODAY,1,"open")[0]["overdue"],1)
        for task in self.tasks(case):
            self.update(case,"task",task_key=task["task_key"],status="not_applicable" if task["task_key"]=="equipment" else "completed",
                        due_on=str(task["due_on"] or ""),confirm="yes")
        with self.assertRaises(ValueError): self.update(case,"complete")
        self.update(case,"complete",confirm="yes")
        self.assertEqual(self.case(case)["status"],"completed")
        self.assertIsNotNone(self.case(case)["closed_at"])
        with self.assertRaises(ValueError):
            self.update(case,"task",task_key="payroll",status="pending")
        self.update(case,"reopen",confirm="yes")
        self.assertEqual(self.case(case)["status"],"open")
        self.update(case,"task",task_key="payroll",status="pending",due_on="2026-12-16")
        payroll=next(t for t in self.tasks(case) if t["task_key"]=="payroll")
        self.assertIsNone(payroll["resolved_at"])
        with self.fixture.db() as c:
            self.assertEqual(lifecycle_totals(c,TODAY)["overdue"],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM wesell_hr_profiles").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM wesell_staff_accounts").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM wesell_hr_documents").fetchone()[0],0)
            self.assertIsNone(get_case(c,self.one,case)[0]["archived_at"])
            history=c.execute("SELECT action,detail FROM wesell_hr_lifecycle_events WHERE case_id=? ORDER BY id",(case,)).fetchall()
            self.assertIn("reopened",[e["action"] for e in history])
            self.assertTrue(any("No company equipment" in e["detail"] for e in history))

    def test_offboarding_checks_actual_login_and_never_revokes(self):
        case=self.start("offboarding")
        with self.fixture.db() as c:
            c.execute("""INSERT INTO wesell_staff_accounts(employee_id,enabled,password_hash,session_hash,failed_attempts)
                VALUES(?,1,'fixture-password-hash','fixture-session-hash',0)""",(self.one,))
        with self.assertRaises(ValueError):
            self.update(case,"task",task_key="access_revoked",status="completed",confirm="yes")
        with self.fixture.db() as c:
            account=c.execute("SELECT enabled,session_hash FROM wesell_staff_accounts WHERE employee_id=?",(self.one,)).fetchone()
            self.assertEqual((account["enabled"],account["session_hash"]),(1,"fixture-session-hash"))
            c.execute("UPDATE wesell_staff_accounts SET enabled=0,password_hash=NULL,session_hash=NULL,activation_hash='fixture-invitation' WHERE employee_id=?",(self.one,))
        with self.assertRaises(ValueError):
            self.update(case,"task",task_key="access_revoked",status="completed",confirm="yes")
        with self.fixture.db() as c:
            c.execute("UPDATE wesell_staff_accounts SET activation_hash=NULL WHERE employee_id=?",(self.one,))
        for task in self.tasks(case):
            self.update(case,"task",task_key=task["task_key"],status="completed",confirm="yes")
        with self.fixture.db() as c:
            c.execute("UPDATE wesell_staff_accounts SET activation_hash='reissued' WHERE employee_id=?",(self.one,))
        with self.assertRaises(ValueError): self.update(case,"complete",confirm="yes")
        with self.fixture.db() as c:
            c.execute("UPDATE wesell_staff_accounts SET activation_hash=NULL WHERE employee_id=?",(self.one,))
        self.update(case,"complete",confirm="yes")
        with self.fixture.db() as c:
            roster,record=get_case(c,self.one,case)
            self.assertIsNone(roster["archived_at"])
            self.assertEqual(record["status"],"completed")
            self.assertEqual(c.execute("SELECT COUNT(*) FROM wesell_hr_profiles").fetchone()[0],0)

    def test_isolation_cancellation_and_archived_roster(self):
        for fields in ({"kind":"bad"},{"effective":"2026-13-12"}):
            with self.assertRaises(ValueError): self.start(**fields)
        with self.assertRaises(NotFound): self.start(identifier=self.travel)
        case=self.start()
        other=self.start(identifier=self.two)
        for identifier in (self.two,self.travel):
            with self.assertRaises(NotFound): self.update(case,"cancel",identifier=identifier,reason="created_in_error",confirm="yes")
        with self.assertRaises(NotFound): self.update(case,"task",task_key="offboarding_task",status="pending")
        with self.assertRaises(ValueError): self.update(case,"cancel",reason="free text",confirm="yes")
        self.update(case,"cancel",reason="superseded",confirm="yes")
        self.assertEqual(self.case(case)["status"],"cancelled")
        with self.assertRaises(ValueError): self.update(case,"reopen",confirm="yes")
        with self.fixture.db() as c:
            update_roster(c,"cars","archive",{"id":str(self.one)})
        with self.assertRaises(ValueError): self.start()
        departure=self.start("offboarding")
        with self.fixture.db() as c:
            self.assertEqual(len(case_rows(c,TODAY,1,"open")),2)
            self.assertEqual(len(case_rows(c,TODAY,1,"cancelled")),1)
            self.assertEqual([r["id"] for r in case_rows(c,TODAY,1,"open","offboarding")],[departure])
            self.assertEqual(get_case(c,self.two,other)[1]["status"],"open")
        self.update(departure,"change_date",effective_on="2027-01-02")
        self.assertEqual(str(self.case(departure)["effective_on"]),"2027-01-02")

    def test_http_guards_csrf_and_templates(self):
        source=ast.parse((ROOT/"we_sell_admin_portal.py").read_text())
        nodes=[n for n in source.body if isinstance(n,ast.FunctionDef) and n.name in ("owner_required","csrf","verify_csrf")]
        env=dict(wraps=wraps,session=session,rental_db=self.fixture.db,g=g,
                 redirect=redirect,url_for=url_for,request=request,abort=abort,secrets=secrets)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<owner guards>","exec"),env)
        app=Flask(__name__,template_folder=str(ROOT/"templates"),static_folder=str(ROOT/"static"))
        app.config.update(TESTING=True,SECRET_KEY="fixture-only")
        bp=Blueprint("owner_portal",__name__,url_prefix="/we-sell-admin")
        @bp.before_request
        def guard():
            g.ws_admin_division="travelers" if request.host.startswith("travelers.") else "cars"
            if not route_allowed(request.url_rule.rule,g.ws_admin_division,request.args,request.view_args or {}):
                abort(404)
        @bp.get("/login")
        def login(): return "login"
        @bp.get("/")
        def dashboard(): return "dashboard"
        @bp.post("/logout")
        def logout(): return "logout"
        register_routes(bp,self.fixture.db,env["owner_required"],env["csrf"],env["verify_csrf"])
        app.register_blueprint(bp)
        client=app.test_client()
        prefix="/we-sell-admin/employees"
        personal=f"{prefix}/{self.one}/lifecycle"
        queue=f"{prefix}/lifecycle"
        self.assertEqual(client.get(queue).status_code,302)
        self.assertEqual(client.get(personal).status_code,302)
        with client.session_transaction() as s:
            s.update(we_sell_owner=True,owner_session_version=1,owner_csrf="fixture-token")
        self.assertIn(b"Start a lifecycle case",client.get(personal).data)
        payload={"csrf":"wrong","kind":"onboarding","effective_on":"2026-12-18"}
        self.assertEqual(client.post(personal,data=payload).status_code,400)
        response=client.post(personal,data=payload|{"csrf":"fixture-token"})
        self.assertEqual(response.status_code,303)
        case_url=response.location
        self.assertTrue(case_url.startswith(personal+"/"))
        for url,label in ((prefix,"Active lifecycle cases"),(personal,"Case history"),
                          (queue,"Active onboarding"),(case_url,"Confirm employment details"),
                          (f"{prefix}/{self.one}/hr","Onboarding &amp; Offboarding")):
            response=client.get(url)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers["Cache-Control"],"private, no-store")
            self.assertIn(label,response.get_data(as_text=True))
        task={"action":"task","task_key":"employment_profile","confirm":"yes","status":"completed","csrf":"wrong"}
        self.assertEqual(client.post(case_url,data=task).status_code,400)
        self.assertEqual(client.post(case_url,data=task|{"csrf":"fixture-token"}).status_code,303)
        self.assertIn(b"1 / 11",client.get(case_url).data)
        self.assertEqual(client.get(case_url.replace(f"/{self.one}/",f"/{self.two}/")).status_code,404)
        self.assertEqual(client.get(queue,base_url="http://travelers.example.test").status_code,404)
        self.assertEqual(client.get(queue+"?state=bad").status_code,400)
        with client.session_transaction() as s: s["owner_session_version"]=0
        self.assertEqual(client.get(case_url).status_code,302)

if __name__=="__main__":
    unittest.main()
