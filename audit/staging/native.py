"""Exercise only the Cars and dealer schema on a private temporary cluster."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from werkzeug.security import generate_password_hash
from pathlib import Path
from unittest.mock import patch

import psycopg2

if not __debug__:
    raise RuntimeError("Assertions must be enabled")
os.chdir(Path(__file__).resolve().parents[2])
sys.path.insert(0, os.getcwd())
# This import stubs all startup connections, dotenv loading and configuration.
from test_cars_workflows import app, API, Workflows
import scenarios


def exercise(root):
    def connect(schema="public", database="postgres"):
        raw = psycopg2.connect(host=str(root), dbname=database, port=55439, connect_timeout=3)
        with raw.cursor() as cursor:
            cursor.execute("SELECT current_setting('data_directory'), inet_server_addr()")
            directory, ip = cursor.fetchone()
            if Path(directory).resolve() != root / "data" or ip is not None:
                raw.close()
                raise RuntimeError("Expected the newly initialized private cluster")
        raw.rollback()
        with raw.cursor() as cursor:
            cursor.execute("SELECT set_config('search_path', %s, false)", (schema,))
        raw.commit()
        return app.DatabaseConnection(raw)

    with patch.object(app, "connect_main_db", connect), patch.object(app, "_lookup_zip", return_value=(32.7,-117)):
        app.init_db()
        app._ws_contact_init(connect)
        db = connect()
        # Fixture for the optional photo column consumed by the public API.
        db.execute("ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS dc_photos TEXT[] DEFAULT ARRAY[]::TEXT[]")
        db.execute("INSERT INTO dealers(name,city,zip_code) VALUES ('Fixture','City','92101')")
        db.execute("""INSERT INTO vehicles(dealer_id,year,make,model,price,mileage)
                      SELECT 1,2025,'Make','Model',21000,n FROM generate_series(1,26) n""")
        db.execute("INSERT INTO cars_login_windows VALUES ('sentinel',4102444800,2)")
        db.commit()
        db.close()
        app.init_db()
        app._ws_contact_init(connect)
        db = connect()
        assert db.execute("SELECT COUNT(*) AS n FROM vehicles").fetchone()["n"] == 26
        assert db.execute("SELECT attempts FROM cars_login_windows WHERE bucket='sentinel'").fetchone()["attempts"] == 2
        db.close()
        client = app.app.test_client()
        assert client.get(API+"dealers?zip=92101").json["dealers"][0]["listings"] == 26
        assert client.get(API+"inventory?dealer_id=1&zip=92101&page=2").json["total"] == 26
        assert "26 vehicles found" in client.get("/dealerships/results?model=ode&zip=92101").text
        with client.session_transaction() as session:
            session["csrf"] = "offline"
        for i in range(11):
            response = client.post("/login",data={"email":"test@example.org","csrf":"offline"})
            assert response.status_code == (429 if i == 10 else 200)
        print("PostgreSQL schema replay, row preservation, inventory, web search and throttle passed")


    class NativeWorkflows(Workflows):
        """Run the same application routes with real per-request PostgreSQL connections."""
        def setUp(self):
            schema = "fixture_" + self._testMethodName
            with connect().connection as bootstrap:
                with bootstrap.cursor() as cursor:
                    from psycopg2 import sql
                    cursor.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            bootstrap.close()
            factory = lambda: connect(schema)
            self.enterContext(patch.object(app, "connect_main_db", factory))
            self.enterContext(patch.object(app, "_lookup_zip", lambda code: {
                "92101": (32.7,-117), "92102": (32.72,-117), "10001": (40.7,-74)
            }.get(code)))
            for name in ("socket.socket.connect", "smtplib.SMTP", "smtplib.SMTP_SSL"):
                self.enterContext(patch(name, self.fail))
            app.init_db()
            app._ws_contact_init(factory)
            self.db = db = factory()
            self.addCleanup(db.close)
            db.connection.autocommit = True
            db.execute("""
                ALTER TABLE vehicles ADD COLUMN IF NOT EXISTS dc_photos TEXT[] DEFAULT ARRAY[]::TEXT[];
                INSERT INTO dealers(name,city,approved,zip_code) VALUES
                  ('One','City',1,'92101'),('Two','City',1,'10001'),
                  ('Hidden','City',0,'92101'),('Empty','City',1,'92102');
                INSERT INTO wesell_dealer_invoices(dealer_id,number,description,amount_cents,issued_on,due_on)
                  VALUES (1,'OWN','Example',500,'2026-01-01','2026-02-01'),
                         (2,'OTHER','Example',900,'2026-01-01','2026-02-01');
                INSERT INTO vehicles(dealer_id,active,year,make,model,price,mileage,condition,zip_code,created_at)
                  SELECT CASE n WHEN 27 THEN 2 WHEN 28 THEN 3 ELSE 1 END,
                         CASE WHEN n=29 THEN 0 ELSE 1 END, 2025,'Make','Model',n*1000,42,
                         CASE WHEN n=30 THEN 'new' ELSE 'used' END,
                         CASE WHEN n=1 THEN '92102' ELSE '' END, lpad(n::text,3,'0')
                  FROM generate_series(1,30) n ORDER BY n;
            """)
            db.execute("""INSERT INTO users(email,name,role,dealer_id,password_hash)
                          VALUES('one@example.org','Owner','dealer',1,?)""",
                       (generate_password_hash("synthetic password"),))
            self.client = app.app.test_client()

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeWorkflows)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)
    scenarios.run(NativeWorkflows)
    # Synthetic cluster only. pg_dump and pg_restore use the same verified socket.
    tools = Path(shutil.which("initdb")).resolve().parent
    host_args = ["--host",str(root),"--port","55439","--no-password"]
    db = connect()
    db.execute("INSERT INTO users(name,email,role,password_hash) VALUES ('Fixture','tester@example.org','buyer','disabled')")
    db.execute("INSERT INTO wesell_account_vehicle_saves(vehicle_id,buyer_id) VALUES(1,1)")
    db.commit()
    db.connection.autocommit = True
    db.execute("CREATE DATABASE restored_fixture")
    db.close()
    out = root/"fixture.dump"
    clean = {"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":str(root)}
    subprocess.run([tools/"pg_dump", *host_args, "--format=custom", "--file",out,
                    "--schema=public","--dbname=postgres"],check=True,env=clean)
    subprocess.run([tools/"pg_restore", *host_args, "--exit-on-error","--single-transaction",
                    "--clean","--if-exists","--no-owner","--no-privileges","--dbname=restored_fixture",out],check=True,env=clean)
    def fingerprint(name):
        db = connect(database=name)
        try:
            tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
            results = {}
            for table in tables:
                from psycopg2 import sql
                identifier = sql.Identifier(table['tablename']).as_string(db.connection)
                rows = db.execute("SELECT to_jsonb(t)::text AS payload FROM "+identifier+" t ORDER BY 1").fetchall()
                results[table['tablename']] = [row['payload'] for row in rows]
            results["sequences"] = [tuple(x) for x in db.execute("SELECT sequencename,last_value FROM pg_sequences WHERE schemaname='public' ORDER BY 1")]
            return results
        finally:
            db.close()
    before = fingerprint("postgres")
    assert before == fingerprint("restored_fixture")
    db = connect(database="restored_fixture")
    db.execute("UPDATE vehicles SET active=0 WHERE id=1")
    db.rollback()
    db.close()
    assert before == fingerprint("restored_fixture")
    with patch.object(app, "connect_main_db", lambda:connect(database="restored_fixture")):
        assert app.app.test_client().get(API+"inventory").json["total"]==26
    print("Private pg_dump, restore, all public row and sequence comparisons, rollback and restored API passed")


def main():
    if not shutil.which("initdb"):
        raise SystemExit("Add the PostgreSQL bin directory to PATH.")
    initdb = Path(shutil.which("initdb")).resolve(strict=True)
    pg_ctl = initdb.with_name("pg_ctl")
    root = Path(tempfile.mkdtemp(prefix="wesell-pg-", dir="/private/tmp"))
    env = {"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":str(root)}
    def run(*cmd):
        subprocess.run(cmd, check=True, cwd=root, env=env)
    started = False
    try:
        run(initdb,"-D",root/"data","--no-locale","-E","UTF8","--auth-local=peer","--auth-host=reject")
        run(pg_ctl,"-D",root/"data","-l",root/"server.log","-o",f"-h '' -k {root} -p 55439","-w","start")
        started = True
        exercise(root)
    finally:
        if started:
            run(pg_ctl,"-D",root/"data","-m","fast","-w","stop")
        if not (root/"data/postmaster.pid").exists():
            shutil.rmtree(root)


if __name__ == "__main__":
    with patch.dict(os.environ, {}, clear=False):
        for key in list(os.environ):
            if key.startswith("PG") or key == "DATABASE_URL":
                del os.environ[key]
        main()
