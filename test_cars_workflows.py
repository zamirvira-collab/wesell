"""Offline route regression suite. Run in a fresh process with python -B test_cars_workflows.py."""
import os
import sqlite3
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from werkzeug.security import generate_password_hash

# No real configuration, startup migrations, outgoing requests or email.
with patch.dict(os.environ, {"SECRET_KEY": "offline-fixture", "DATABASE_URL": "postgresql://invalid.invalid/test",
                            "WESELL_SUPPORT_EMAIL_WORKER": "0"}, clear=True), \
        patch("dotenv.load_dotenv"), patch("psycopg2.connect"):
    import app
    import wesell_support_notifications

app.app.testing = True
API = "/api/v1/dealership/"


class Database(sqlite3.Connection):
    def execute(self, sql, params=()):
        sql = sql.replace("FOR UPDATE OF n SKIP LOCKED", "").replace("FOR UPDATE OF u", "").replace("FOR UPDATE", "")
        sql = sql.replace("to_jsonb(v)->>'body_style'", "v.body_style").replace("to_jsonb(v)->>'body_type'", "v.body_type")
        return super().execute(sql, params)

    def close(self):
        pass  # share the in-memory fixture across requests


class Workflows(unittest.TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(":memory:", factory=Database)
        self.addCleanup(sqlite3.Connection.close, db)
        db.create_function("strpos", 2, lambda text, part: text.find(part) + 1)
        db.row_factory = lambda cur, row: dict(zip((c[0] for c in cur.description), row))
        for target, replacement in [
            ("app.connect_main_db", lambda: db),
            ("app._lookup_zip", lambda code: {"92101": (32.7, -117), "92102": (32.72, -117),
                                             "10001": (40.7, -74)}.get(code)),
            ("psycopg2.connect", self.fail), ("socket.socket.connect", self.fail),
            ("smtplib.SMTP", self.fail), ("smtplib.SMTP_SSL", self.fail),
        ]:
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        db.executescript("""
            CREATE TABLE wesell_dealer_team_invites(id,email,dealer_id,expires_at,revoked_at,used_at);
            CREATE TABLE wesell_dealer_invoices(id,dealer_id,number,description,amount_cents,issued_on,due_on,status,payment_url);
            INSERT INTO wesell_dealer_invoices VALUES (1,1,'OWN','Example',500,'2026-01-01','2026-02-01','open',''),
              (2,2,'OTHER','Example',900,'2026-01-01','2026-02-01','open','');
            CREATE TABLE wesell_public_messages(id,kind,topic,name,email,message,account_type,business,phone,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,reviewed_at TEXT);
            CREATE TABLE wesell_cars_support_email_notifications(
              reference TEXT PRIMARY KEY,status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP,next_attempt_at TEXT DEFAULT CURRENT_TIMESTAMP,
              claimed_at TEXT,sent_at TEXT,last_error TEXT);
            CREATE TABLE leads(id,buyer_id);
            CREATE TABLE lead_events(lead_id);
            CREATE TABLE rewards(lead_id);
            CREATE TABLE wesell_customer_access_history(customer_id);
            CREATE TABLE wesell_customer_deletion_codes(user_id,challenge,code_hash,expires_at,attempts);
            CREATE TABLE dealers(id INTEGER PRIMARY KEY, name, city, approved, zip_code);
            INSERT INTO dealers VALUES (1,'One','City',1,'92101'),(2,'Two','City',1,'10001'),
              (3,'Hidden','City',0,'92101'),(4,'Empty','City',1,'92102');
            CREATE TABLE vehicles(id INTEGER PRIMARY KEY,dealer_id,active,year,make,model,trim,price,
              mileage,condition,image_url,dc_photos,description,created_at,zip_code,body_style,body_type);
            CREATE TABLE users(id INTEGER PRIMARY KEY,email,password_hash,name,phone,role,dealer_id,
              customer_session_version DEFAULT 0,customer_suspended_at);
            CREATE TABLE wesell_dealer_staff(user_id,dealer_id,disabled_at,access_version);
            CREATE TABLE wesell_dealer_deletion_requests(id INTEGER PRIMARY KEY,user_id,dealer_id,kind,email,completed_at);
            CREATE UNIQUE INDEX pending ON wesell_dealer_deletion_requests(user_id,kind) WHERE completed_at IS NULL;
        """)
        app.cars_security.initialize(db)
        app.cars_agreements.initialize(db)
        db.execute("INSERT INTO users(id,email,role,dealer_id,password_hash) VALUES(1,'one@example.org','dealer',1,?)",
                   (generate_password_hash("synthetic password",method="pbkdf2:sha256:1000"),))
        for i in range(1,31):
            db.execute("""INSERT INTO vehicles VALUES (?,?,?,2025,'Make','Model','',?,42,?,NULL,NULL,
                          'Example',?,?,NULL,NULL)""",
                       (i, {27:2,28:3}.get(i,1), int(i!=29), i*1000, "new" if i==30 else "used",
                        i, "92102" if i==1 else ""))
        db.commit()
        self.client = app.app.test_client()

    def post(self, path, **fields):
        with self.client.session_transaction() as session:
            fields["csrf"] = session.setdefault("csrf","fixture")
        return self.client.post(path, data=fields)

    def test_links(self):
        for url in ("/","/privacy","/dealers/privacy","/cars/terms","/cars/privacy","/cars/cookies",
                    "/support","/feedback","/customer/account","/customer/delete-account","/customer/login",
                    "/customer/register","/login","/about-us","/guides/buying-a-used-car","/dealerships",
                    "/dealerships/results?zip=92101","/sell-your-car","/dealers/all"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code,200)

    def test_directory(self):
        def counts(query):
            return {d["id"]:d["listings"] for d in self.client.get(API+"dealers"+query).json["dealers"]}
        self.assertEqual(counts(""),{1:27,2:1,4:0})
        self.assertEqual(counts("?zip=92101"),{1:27})
        self.assertEqual(self.client.get(API+"dealers?zip=99999").status_code,422)

    def test_mobile_inventory_consistency(self):
        self.db.execute("UPDATE vehicles SET condition='unknown' WHERE id=1")
        counts = {d["id"]: d["listings"] for d in self.client.get(API+"dealers").json["dealers"]}
        self.assertEqual(counts[1], 26)
        self.assertEqual(self.client.get(API+"inventory/1").status_code, 404)
        other = self.client.get(API+"inventory?dealer_id=2").json["items"]
        self.assertEqual([v["dealer_id"] for v in other], [2])
        self.assertEqual(self.client.get(API+"inventory/27").json["dealer_id"], 2)

    def test_directory_matches_mobile(self):
        import re
        self.db.execute("UPDATE vehicles SET condition='unknown' WHERE id=1")
        page = self.client.get("/dealers/all")
        counts = re.findall(r"<strong>\s*(\d+)\s*</strong>\s*<span>Available Vehicles",page.text)
        self.assertEqual([int(n) for n in counts], [0,26,1])

    def test_legacy_directory_city(self):
        import re
        from html import unescape
        page = self.client.get("/dealers/all").text
        locations = re.findall(r'<div class="dealer-location"[^>]*>(.*?)</div>',page,re.S)
        self.assertEqual([unescape(text).strip("📍 ") for text in locations], ["City"]*3)
        self.assertIn("92101",page)

    def test_invalid_text(self):
        for url in ("/dealerships/results?model=%00",API+"inventory?make=%00",API+"inventory?model=%00"):
            self.assertEqual(self.client.get(url).status_code,400)
        for url in ("/customer/login","/login"):
            self.assertEqual(self.post(url,email="bad\x00@example.org").status_code,400)

    def test_repeated_login_migration(self):
        self.post("/login", email="example@example.org")
        counters = self.db.execute("SELECT * FROM cars_login_windows ORDER BY bucket").fetchall()
        self.assertEqual(len(counters), 2)
        app.cars_security.initialize(self.db)
        self.assertEqual(counters, self.db.execute("SELECT * FROM cars_login_windows ORDER BY bucket").fetchall())

    def test_pages(self):
        page = self.client.get(API+"inventory?zip=92101").json
        self.assertEqual((page["total"],len(page["items"]),page["has_more"]),(26,24,True))
        last = self.client.get(API+"inventory?zip=92101&page=2").json
        self.assertEqual([r["id"] for r in last["items"]],[2,1])
        self.assertFalse(last["has_more"])
        self.assertEqual(self.client.get(API+"inventory?dealer_id=2").json["total"],1)
        self.assertEqual(self.client.get(API+"inventory?condition=new").json["total"],1)
        self.assertEqual(self.client.get(API+"options").json["makes"],["Make"])
        self.assertEqual(self.client.get(API+"inventory/1").json["id"],1)
        for n in (28,29):
            self.assertEqual(self.client.get(API+"inventory/"+str(n)).status_code,404)
        for query in ("dealer_id=-1","zip=12","page=0","budget=abc","condition=other"):
            self.assertEqual(self.client.get(API+"inventory?"+query).status_code,400)

    def test_buyer(self):
        data = dict(email="buyer@example.org",password="synthetic password",name="Buyer")
        self.assertEqual(self.post("/customer/register",**data).status_code,400)
        self.assertEqual(self.post("/customer/register",cars_agreement=app.cars_agreements.VERSION,**data).status_code,302)
        self.assertEqual(self.db.execute("SELECT count(*) AS n FROM cars_agreement_receipts").fetchone()["n"],1)
        self.assertEqual(self.post("/logout").status_code,302)
        self.assertEqual(self.post("/customer/login",**data).status_code,302)
        with self.client.session_transaction() as session:
            self.assertEqual(session["uid"],2)

    def test_dealer(self):
        self.assertEqual(self.post("/login",email="one@example.org",password="synthetic password").status_code,302)
        path = "/dealer/account/delete-account"
        self.assertEqual(self.client.get(path).status_code,200)
        with self.client.session_transaction() as session:
            token = session["wesell_deletion_token"]
        for _ in range(2):
            self.assertEqual(self.post(path,kind="personal",confirmed="yes",deletion_token=token).status_code,303)
        rows = self.db.execute("SELECT * FROM wesell_dealer_deletion_requests").fetchall()
        self.assertEqual(len(rows),1)
        self.assertTrue(app.cars_security.still_active(self.db,rows[0]))
        self.db.execute("DELETE FROM users WHERE id=1")
        self.assertFalse(app.cars_security.still_active(self.db,rows[0]))

    def test_dealer_workspace(self):
        self.post("/login",email="one@example.org",password="synthetic password")
        self.assertEqual(self.client.get("/dealer/account/team").status_code,200)
        billing = self.client.get("/dealer/account/billing")
        self.assertIn("OWN",billing.text)
        self.assertNotIn("OTHER",billing.text)
        self.assertEqual(self.client.get("/dealer/account/billing/invoices/1").status_code,200)
        self.assertEqual(self.client.get("/dealer/account/billing/invoices/2").status_code,404)
        self.db.execute("INSERT INTO wesell_dealer_staff VALUES(1,1,NULL,1)")
        with self.client.session_transaction() as session:
            session["wesell_staff_access_version"] = 1
        for path in ("/dealer/account/billing","/dealer/account/team","/dealer/profile"):
            self.assertEqual(self.client.get(path).status_code,403)
        self.db.execute("UPDATE wesell_dealer_staff SET access_version=2")
        self.assertEqual(self.client.get("/dealer/account/delete-account").status_code,403)

    def test_dealer_closure(self):
        request = dict(kind="dealership",dealer_id=1)
        self.assertTrue(app.cars_security.still_active(self.db,request))
        self.db.execute("UPDATE dealers SET approved=0 WHERE id=1")
        self.assertFalse(app.cars_security.still_active(self.db,request))
        self.assertEqual(self.client.get(API+"inventory?dealer_id=1").json["total"],0)

    def test_app_links(self):
        home = self.client.get("/").text
        for path in ("/cars/terms","/cars/privacy","/cars/cookies"):
            self.assertIn('href="'+path+'"',home)
        self.assertIn('/dealers/privacy',self.client.get("/login").text)
        self.assertIn('/customer/delete-account',self.client.get("/customer/account").text)
        self.assertIn('id="ws-chat-open"',self.client.get("/support").text)
        self.assertIn('id="wm-seller-start"',self.client.get("/sell-your-car").text)

    def test_limits(self):
        self.assertEqual(self.client.post("/login").status_code,400)
        for i in range(10):
            self.assertEqual(self.post("/login" if i%2 else "/customer/login",email="fake@example.org").status_code,200)
        self.assertEqual(self.post("/login",email="FAKE@example.org").status_code,429)
        with patch("cars_security.time.time",return_value=4000000000):
            self.assertEqual(self.post("/customer/login",email="fake@example.org").status_code,200)

    def test_web_search(self):
        path = "/dealerships/results?zip=92101&sort=price-asc&model=ode&year=2025"
        first = self.client.get(path).text
        self.assertIn("26 vehicles found", first)
        self.assertIn("$1,000", first)
        self.assertNotIn("$19,000", first)
        second = self.client.get(path + "&page=2").text
        self.assertIn("$19,000", second)
        self.assertNotIn("$1,000", second)
        self.assertIn("1 vehicle found", self.client.get(path + "&max_price=1000").text)

    def test_seller(self):
        fields = dict(seller_request="1",year="2024",make="Make",model="Model",mileage="1000",
                      zip_code="92101",name="Seller",email="test@example.org",phone="5555555555",condition="good")
        self.assertEqual(self.post("/support",**fields).status_code,400)
        fields["cars_agreement"] = app.cars_agreements.VERSION
        self.assertEqual(self.post("/support",**fields).status_code,303)
        self.assertEqual(self.db.execute("SELECT topic FROM wesell_public_messages").fetchone()["topic"],"seller")
        receipt = self.db.execute("""
            SELECT r.version, r.accepted_at FROM cars_agreement_receipts r
            JOIN wesell_public_messages m ON m.id=r.reference_id
            WHERE m.topic='seller' AND r.action='seller'
        """).fetchone()
        self.assertEqual(receipt["version"], app.cars_agreements.VERSION)
        self.assertTrue(receipt["accepted_at"])
        self.assertEqual(self.post("/support",**fields).status_code,429)

    def test_cars_support_email_success_and_deduplication(self):
        notifications=wesell_support_notifications
        fields=dict(account_type='customer',topic='seller',name='Honda Civic Test',
                    email='honda-test@example.invalid',phone='5550100200',
                    message='Please contact me about my Honda Civic.')
        response=self.post('/support',**fields)
        self.assertEqual(response.status_code,303)
        receipt=self.client.get('/support')
        self.assertIn('Support request received',receipt.text)
        reference=self.db.execute("SELECT id FROM wesell_public_messages WHERE kind='support'").fetchone()['id']
        self.assertRegex(reference,r'S-[0-9A-F]{32}')
        notification=self.db.execute("SELECT status,attempts FROM wesell_cars_support_email_notifications WHERE reference=?",(reference,)).fetchone()
        self.assertEqual(notification,{'status':'pending','attempts':0})
        notifications.queue_notification(self.db,reference)
        notifications.queue_notification(self.db,reference)
        self.assertEqual(self.db.execute("SELECT COUNT(*) AS n FROM wesell_cars_support_email_notifications WHERE reference=?",(reference,)).fetchone()['n'],1)

        cfg=dict(SMTP_HOST='smtp.invalid',SMTP_PORT='587',SMTP_USER='mailer@example.invalid',
                 SMTP_PASSWORD='offline-fixture-only',SMTP_FROM='support@example.invalid')
        with patch.dict(os.environ,cfg),patch('wesell_support_notifications.smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value={}
            self.assertTrue(notifications.process_one(lambda:self.db))
            send=smtp.return_value.__enter__.return_value.send_message
            send.assert_called_once()
            message=send.call_args.args[0]
            self.assertEqual(str(message['To']),'dealerships@gowesell.com')
            self.assertEqual(str(message['From']),'support@example.invalid')
            self.assertEqual(str(message['Reply-To']),'honda-test@example.invalid')
            self.assertIn(reference,str(message['Subject']))
            body=message.get_content()
            for item in (reference,'Honda Civic Test','honda-test@example.invalid','5550100200',
                         'Sell my car','Please contact me about my Honda Civic.','Submitted:'):
                self.assertIn(item,body)
        sent=self.db.execute("SELECT status,attempts,last_error FROM wesell_cars_support_email_notifications WHERE reference=?",(reference,)).fetchone()
        self.assertEqual(sent,{'status':'sent','attempts':1,'last_error':None})
        self.assertFalse(notifications.process_one(lambda:self.db))
        self.assertEqual(self.db.execute("SELECT COUNT(*) AS n FROM wesell_public_messages WHERE id=?",(reference,)).fetchone()['n'],1)

    def test_staging_support_email_requires_controlled_recipient(self):
        notifications=wesell_support_notifications
        row={"reference":"S-0123456789ABCDEF0123456789ABCDEF","topic":"account",
             "name":"Fixture","email":"customer@example.invalid","phone":"",
             "account_type":"customer","business":"","message":"Synthetic message only.",
             "created_at":"2026-12-14T12:00:00+00:00"}
        with patch.dict(os.environ,{"RENDER_SERVICE_ID":notifications.STAGING_SERVICE_ID},clear=False):
            os.environ.pop("WESELL_CARS_SUPPORT_TEST_RECIPIENT",None)
            with self.assertRaisesRegex(RuntimeError,"Controlled Cars staging support recipient"):
                notifications._notification_recipient()
            with patch.dict(os.environ,{"WESELL_CARS_SUPPORT_TEST_RECIPIENT":"dealerships@gowesell.com"}):
                with self.assertRaisesRegex(RuntimeError,"must be a controlled test inbox"):
                    notifications._notification_recipient()
            with patch.dict(os.environ,{"WESELL_CARS_SUPPORT_TEST_RECIPIENT":"cars-qa@example.org"}):
                self.assertEqual(str(notifications.message_for(row)["To"]),"cars-qa@example.org")

    def test_staging_origin_without_service_id_also_fails_closed(self):
        notifications=wesell_support_notifications
        with patch.dict(os.environ,{"RENDER_SERVICE_ID":"",
                                    "RENDER_EXTERNAL_URL":"https://wesell-staging.onrender.com"},clear=False):
            os.environ.pop("WESELL_CARS_SUPPORT_TEST_RECIPIENT",None)
            with self.assertRaisesRegex(RuntimeError,"Controlled Cars staging support recipient"):
                notifications._notification_recipient()

    def test_non_staging_service_keeps_fixed_support_recipient(self):
        notifications=wesell_support_notifications
        with patch.dict(os.environ,{"RENDER_SERVICE_ID":"srv-production-cars",
                                    "RENDER_EXTERNAL_URL":"https://www.gowesell.com",
                                    "WESELL_CARS_SUPPORT_TEST_RECIPIENT":"cars-qa@example.org"},clear=False):
            self.assertEqual(str(notifications._notification_recipient()),"dealerships@gowesell.com")

    def test_cars_support_email_failure_retries_without_losing_request(self):
        import io, logging, smtplib
        notifications=wesell_support_notifications
        fields=dict(account_type='customer',topic='seller',name='Synthetic Seller',
                    email='retry-test@example.invalid',phone='5550100300',
                    message='Private fixture message for retry test.')
        self.assertEqual(self.post('/support',**fields).status_code,303)
        reference=self.db.execute("SELECT id FROM wesell_public_messages WHERE kind='support'").fetchone()['id']
        log_output=io.StringIO()
        logger=logging.getLogger('cars-support-test')
        handler=logging.StreamHandler(log_output)
        logger.addHandler(handler)
        logger.setLevel(logging.WARNING)
        try:
            cfg=dict(SMTP_HOST='smtp.invalid',SMTP_PORT='587',SMTP_USER='mailer@example.invalid',
                     SMTP_PASSWORD='offline-fixture-only',SMTP_FROM='support@example.invalid')
            with patch.dict(os.environ,cfg),patch('wesell_support_notifications.smtplib.SMTP') as smtp:
                send=smtp.return_value.__enter__.return_value.send_message
                send.side_effect=smtplib.SMTPException('credential-like detail must not be logged')
                self.assertTrue(notifications.process_one(lambda:self.db,logger=logger))
                after_failure=self.db.execute("SELECT status,attempts,last_error FROM wesell_cars_support_email_notifications WHERE reference=?",(reference,)).fetchone()
                self.assertEqual(after_failure,{'status':'pending','attempts':1,'last_error':'SMTPException'})
                self.assertEqual(self.db.execute("SELECT COUNT(*) AS n FROM wesell_public_messages WHERE id=?",(reference,)).fetchone()['n'],1)
                self.assertIn('Support request received',self.client.get('/support').text)
                self.assertNotIn('credential-like detail',log_output.getvalue())
                self.db.execute("UPDATE wesell_cars_support_email_notifications SET next_attempt_at='2000-01-01 00:00:00+00:00' WHERE reference=?",(reference,))
                self.db.commit()
                send.side_effect=None
                send.return_value={}
                self.assertTrue(notifications.process_one(lambda:self.db,logger=logger))
                after_retry=self.db.execute("SELECT status,attempts,last_error FROM wesell_cars_support_email_notifications WHERE reference=?",(reference,)).fetchone()
                self.assertEqual(after_retry,{'status':'sent','attempts':2,'last_error':None})
                self.assertEqual(send.call_count,2)
                self.assertFalse(notifications.process_one(lambda:self.db,logger=logger))
                self.assertEqual(send.call_count,2)
        finally:
            logger.removeHandler(handler)

    def test_travel_support_is_not_queued_to_cars(self):
        base='https://travelers.gowesell.com'
        self.client.get('/support',base_url=base)
        with self.client.session_transaction(base_url=base) as session:
            csrf=session.setdefault('csrf','travel-fixture')
        response=self.client.post('/support',base_url=base,data={
            'csrf':csrf,'account_type':'customer','topic':'account','name':'Travel fixture',
            'email':'travel-test@example.invalid','message':'Travel support fixture message only.'
        })
        self.assertEqual(response.status_code,303)
        self.assertEqual(self.db.execute("SELECT COUNT(*) AS n FROM wesell_cars_support_email_notifications").fetchone()['n'],0)

    def test_buyer_deletion(self):
        self.db.execute("INSERT INTO users(id,role,email,password_hash,name) VALUES (2,'buyer','fixture@example.org','disabled','Buyer')")
        with app.app.app_context():
            digest = app.wesell_customer_deletion.code_hash("fixture","12345678")
        self.db.execute("INSERT INTO wesell_customer_deletion_codes (user_id,challenge,code_hash,expires_at,attempts) VALUES (2,'fixture',?,'2099-01-01',0)",(digest,))
        self.db.commit()
        with self.client.session_transaction() as session:
            session["customer_deletion_challenge"] = "fixture"
        for code, expected in (("00000000",2),("12345678",1)):
            response = self.post("/customer/delete-account",action="confirm",confirm_delete="yes",code=code)
            self.assertEqual(response.status_code,303)
            self.assertEqual(len(self.db.execute("SELECT * FROM users").fetchall()),expected)
        self.assertEqual(self.db.execute("SELECT role FROM users").fetchone()["role"],"dealer")

    def test_secure_cookie(self):
        self.assertIn("Secure",self.client.get("/customer/login").headers["Set-Cookie"])

    def test_website_vin_review_reset_and_stale_response(self):
        script = Path(__file__).resolve().parent / "audit/staging/cars-vin-check.js"
        result = subprocess.run(["node", str(script)], cwd=script.parents[2], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
