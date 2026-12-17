"""Roster CRUD, pagination, division isolation, audit, and owner authentication."""
import ast
import secrets
import sqlite3
import unittest
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from flask import Blueprint, Flask, abort, g, redirect, request, session, url_for
from werkzeug.exceptions import NotFound

from wesell_admin_employees import list_employees, register_routes, roster_summary, update_roster, validate_fields
from wesell_admin_divisions import division

ROOT = Path(__file__).resolve().parents[1]


class FixtureDB:
    """SQLite fixture adapts only PostgreSQL locking syntax, never production."""
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.create_function("STRPOS", 2, lambda text, query: text.find(query)+1)
        self.conn.executescript("""
            CREATE TABLE wesell_employee_roster (
                id INTEGER PRIMARY KEY, division TEXT, name TEXT, email TEXT, role TEXT,
                archived_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(division,email));
            CREATE TABLE wesell_employee_roster_history (
                id INTEGER PRIMARY KEY, employee_id INTEGER, division TEXT, action TEXT,
                detail TEXT, actor TEXT DEFAULT 'Corporate administrator',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE wesell_staff_accounts(employee_id INTEGER PRIMARY KEY,enabled INTEGER,password_hash TEXT,
                activation_hash TEXT,activation_expires TEXT,session_hash TEXT,session_expires TEXT,
                failed_attempts INTEGER,locked_until TEXT);
            CREATE TABLE wesell_staff_mfa(employee_id INTEGER PRIMARY KEY);
            CREATE TABLE wesell_admin_security (id INTEGER PRIMARY KEY, session_version INTEGER);
            INSERT INTO wesell_admin_security VALUES (1,1);
        """)

    def execute(self, sql, args=()):
        if "pg_advisory_xact_lock" in sql:
            return self.conn.execute("SELECT 1")
        return self.conn.execute(sql.replace(" FOR UPDATE", ""), args)

    @contextmanager
    def db(self):
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


class EmployeeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = FixtureDB()
        self.add = {"name":"Sample Employee","email":"example@example.test","role":"finance"}

    def tearDown(self):
        self.fixture.conn.close()

    def test_role_validation(self):
        self.assertEqual(validate_fields(self.add), ("Sample Employee","example@example.test","finance"))
        for changes in ({"role":"superadmin"},{"email":"invalid"},{"name":""},{"name":"bad\nname"}):
            with self.assertRaises(ValueError):
                validate_fields({**self.add,**changes})

    def test_division_crud_and_activity(self):
        with self.fixture.db() as conn:
            update_roster(conn,"cars","create",self.add)
            update_roster(conn,"travelers","create",self.add)
        with self.fixture.db() as conn:
            cars=list_employees(conn,"cars")
            travelers=list_employees(conn,"travelers")
            self.assertEqual(len(cars),1)
            self.assertEqual(len(travelers),1)
            self.assertNotEqual(cars[0]["id"],travelers[0]["id"])
            identifier=cars[0]["id"]
        with self.assertRaises(NotFound), self.fixture.db() as conn:
            update_roster(conn,"travelers","archive",{"id":str(identifier)})
        with self.assertRaises(ValueError), self.fixture.db() as conn:
            update_roster(conn,"cars","create",self.add)
        with self.fixture.db() as conn:
            update_roster(conn,"cars","update",{**self.add,"id":str(identifier),"role":"sales"})
            self.assertEqual(roster_summary(conn,"cars")["sales"],1)
            self.assertEqual(roster_summary(conn,"travelers")["finance"],1)
            update_roster(conn,"cars","archive",{"id":str(identifier)})
            self.assertEqual(roster_summary(conn,"cars")["current_count"],0)
            self.assertEqual(len(list_employees(conn,"cars",state="archived")),1)
            update_roster(conn,"cars","restore",{"id":str(identifier)})
            self.assertEqual(roster_summary(conn,"cars")["current_count"],1)
            events=conn.execute("SELECT action FROM wesell_employee_roster_history WHERE division=? ORDER BY id",("cars",)).fetchall()
            self.assertEqual([e["action"] for e in events],["created","updated","archived","restored"])

    def test_search_and_bounded_pages(self):
        with self.fixture.db() as conn:
            for i in range(35):
                update_roster(conn,"cars","create",{"name":f"Employee {i}","email":f"staff{i}@example.test","role":"it"})
            self.assertEqual(len(list_employees(conn,"cars")),31)
            self.assertEqual(len(list_employees(conn,"cars",page=2)),5)
            self.assertEqual(len(list_employees(conn,"cars",query="staff34@")),1)
            self.assertEqual(list_employees(conn,"cars",role="sales"),[])

    def test_role_change_and_archive_revoke_login(self):
        with self.fixture.db() as conn:
            update_roster(conn,"cars","create",self.add)
            identifier=list_employees(conn,"cars")[0]["id"]
            conn.execute("""INSERT INTO wesell_staff_accounts(employee_id,enabled,password_hash,
                activation_hash,session_hash) VALUES(?,1,'pw','invite','session')""",(identifier,))
            update_roster(conn,"cars","update",{**self.add,"role":"sales","id":str(identifier)})
            row=conn.execute("SELECT enabled,password_hash,activation_hash,session_hash FROM wesell_staff_accounts WHERE employee_id=?",(identifier,)).fetchone()
            self.assertEqual(tuple(row),(0,None,None,None))
            conn.execute("UPDATE wesell_staff_accounts SET enabled=1,session_hash='new' WHERE employee_id=?",(identifier,))
            update_roster(conn,"cars","archive",{"id":str(identifier)})
            update_roster(conn,"cars","restore",{"id":str(identifier)})
            row=conn.execute("SELECT enabled,session_hash FROM wesell_staff_accounts WHERE employee_id=?",(identifier,)).fetchone()
            self.assertEqual(tuple(row),(0,None))

    def test_owner_guard_and_csrf_on_mutation(self):
        # Run the unchanged production owner_required and CSRF functions with a
        # fixture database, avoiding a production connection or credentials.
        source=ast.parse((ROOT/"we_sell_admin_portal.py").read_text())
        nodes=[node for node in source.body if isinstance(node,ast.FunctionDef) and node.name in ("owner_required","csrf","verify_csrf")]
        env=dict(wraps=wraps,session=session,rental_db=self.fixture.db,g=g,
                 redirect=redirect,url_for=url_for,request=request,abort=abort,secrets=secrets)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<owner guards>","exec"),env)
        app=Flask(__name__)
        app.secret_key="fixture-only"
        bp=Blueprint("owner_portal",__name__,url_prefix="/we-sell-admin")
        @bp.before_request
        def set_division():
            g.ws_admin_division=division()
        @bp.get("/login")
        def login():
            return "login"
        register_routes(bp,self.fixture.db,env["owner_required"],env["csrf"],env["verify_csrf"])
        app.register_blueprint(bp)
        client=app.test_client()
        endpoint="/we-sell-admin/employees"
        payload={**self.add,"action":"create","csrf":"fixture-token"}
        self.assertEqual(client.post(endpoint,data=payload).status_code,302)
        with client.session_transaction() as sess:
            sess["we_sell_owner"]=True
            sess["owner_session_version"]=1
            sess["owner_csrf"]="fixture-token"
        self.assertEqual(client.post(endpoint,data={**payload,"csrf":"wrong"}).status_code,400)
        self.assertEqual(client.post(endpoint,data=payload).status_code,303)
        with self.fixture.db() as conn:
            self.assertEqual(roster_summary(conn,"cars")["current_count"],1)
            self.assertEqual(roster_summary(conn,"travelers")["current_count"],0)


if __name__=="__main__":
    unittest.main()
