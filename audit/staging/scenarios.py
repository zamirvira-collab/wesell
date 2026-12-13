"""Additional staged HTTP flows against synthetic data only."""
import os
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import sys, unittest
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
from test_cars_workflows import app, Workflows, API

real_alert=app._wesell_send_inquiry_alert

class Scenarios:
    def test_stage_inventory_edit(self):
        import re
        self.dealer()
        path='/dealer/inventory/1/edit'
        self.assertEqual(self.client.get('/dealer/inventory/27/edit').status_code,404)
        page=self.client.get(path)
        self.assertTrue(page.cache_control.no_store)
        revision=re.search('name="revision" value="([^"]+)"',page.text).group(1)
        fields=dict(revision=revision,year='2025',make='Make',model='Model',condition='used',price='2500',mileage='42',zip_code='92102')
        self.assertEqual(self.post('/dealer/inventory/27/edit',**fields).status_code,404)
        self.assertEqual(self.post(path,**dict(fields,price='-1')).status_code,422)
        self.assertEqual(self.post(path,**fields).status_code,302)
        self.assertEqual(self.client.get(API+'inventory/1').json['price'],2500)
        self.post(path,**dict(fields,price='5000'))
        self.assertEqual(self.client.get(API+'inventory/1').json['price'],2500)


    def test_stage_toggle_owner(self):
        self.dealer()
        self.assertEqual(self.post('/dealer/vehicles/27/toggle').status_code,404)
        self.assertEqual(self.client.get(API+'inventory/27').status_code,200)
        for status in [404,200]:
            self.assertIn(self.post('/dealer/vehicles/1/toggle').status_code,(302,303))
            self.assertEqual(self.client.get(API+'inventory/1').status_code,status)
            self.assertEqual(self.client.get('/vehicle/1').status_code,status)

    def test_stage_delete_and_mail(self):
        if not isinstance(self.db,app.DatabaseConnection):
            self.skipTest('Requires PostgreSQL time and foreign key behavior')
        import re
        address='controlled@example.invalid'
        uid=self.signup(address)
        self.post('/vehicle/1/account-save',action='save')
        self.post('/inquire/1',cars_agreement=self.accept,note='Synthetic')
        self.assertTrue(self.db.execute('SELECT 1 FROM leads WHERE buyer_id=?',(uid,)).fetchone())
        with patch.dict(os.environ,SMTP_HOST='smtp.invalid',SMTP_USER='test@example.invalid',SMTP_PASSWORD='fixture',WESELL_CARS_RESET_ORIGIN='https://stage.invalid'), patch('smtplib.SMTP') as smtp:
            send=smtp.return_value.__enter__.return_value.send_message
            self.post('/forgot-password',email=address)
            send.assert_called_once()
            msg=send.call_args.args[0]
            self.assertEqual(str(msg['To']),address)
            self.assertIn('https://stage.invalid/',msg.get_content())
            send.reset_mock()
            path='/customer/delete-account'
            for _ in range(2):
                self.post(path,action='send_code',email=address)
            send.assert_called_once()
            msg=send.call_args.args[0]
            self.assertEqual(str(msg['To']),address)
            code=re.search(r'\b[0-9]{8}\b',msg.get_content()).group()
            self.assertEqual(self.post(path,action='confirm',confirm_delete='yes',code=code).status_code,303)
            for table,column in [('users','id'),('leads','buyer_id'),('wesell_account_vehicle_saves','buyer_id'),('wesell_customer_deletion_codes','user_id')]:
                self.assertFalse(self.db.execute('SELECT 1 FROM '+table+' WHERE '+column+'=?',(uid,)).fetchone())
            self.assertEqual(self.client.get('/dashboard').status_code,302)


    def test_stage_eligibility(self):
        self.signup()
        self.post('/vehicle/2/account-save',action='save')
        self.db.execute("UPDATE vehicles SET condition='unknown' WHERE id IN (1,2)")
        self.db.commit()
        self.assertEqual(self.client.get(API+'inventory/1').status_code,404)
        with self.subTest('web'):
            self.assertEqual(self.client.get('/vehicle/1').status_code,404)
        with self.subTest('save'):
            self.post('/vehicle/1/account-save',action='save')
            self.assertFalse(self.db.execute('SELECT * FROM wesell_account_vehicle_saves WHERE vehicle_id=1').fetchone())
        with self.subTest('saved'):
            self.assertIn('listing unavailable',self.client.get('/saved-cars').text)
        with self.subTest('inquiry'):
            self.assertEqual(self.post('/inquire/1',cars_agreement=self.accept).status_code,404)
            self.alert.assert_not_called()

    def test_stage_email(self):
        if not isinstance(self.db,app.DatabaseConnection):
            self.db.execute('CREATE TABLE wesell_dealer_settings(dealer_id,lead_email)')
        self.db.execute("INSERT INTO wesell_dealer_settings(dealer_id,lead_email) VALUES(1,'dealer@example.org')")
        self.db.commit()
        vehicle=self.db.execute('SELECT * FROM vehicles WHERE id=1').fetchone()
        buyer=dict(name='Example Buyer',email='buyer@example.org',phone='5551234567')
        cfg=('smtp.invalid',465,'fixture','fixture','sender@example.org')
        with app.app.test_request_context('/'), patch.object(app,'_wesell_notification_mail_config',return_value=cfg), patch('smtplib.SMTP_SSL') as smtp, patch.dict(os.environ,WESELL_PUBLIC_BASE_URL='https://stage.invalid'):
            send=smtp.return_value.__enter__.return_value.send_message
            for consent in (False,True):
                send.reset_mock()
                real_alert(1,1,vehicle,buyer,'Private note',consent)
                send.assert_called_once()
                msg=send.call_args.args[0]
                self.assertEqual(str(msg['To']),'dealer@example.org')
                self.assertEqual(bool(msg['Reply-To']),consent)
                for part in msg.iter_parts():
                    body=part.get_content()
                    self.assertIn('https://stage.invalid/leads/1',body)
                    for field in (*buyer.values(),'Private note'):
                        self.assertEqual(field in body,consent)


    def test_stage_social_session(self):
        import social_auth as social
        self.db.execute("UPDATE users SET customer_session_version=3 WHERE id=1")
        self.db.commit()
        with app.app.test_request_context('/'):
            from flask import session
            session.update(social_provider="google",social_portal="dealer",social_intent="login")
            with patch.object(social,'provider_client',return_value=object()), patch.object(social,'get_google_identity',return_value=('fixture','one@example.org')), patch.object(social,'ensure_identity_table'), patch.object(social,'find_social_account',return_value=1):
                self.assertEqual(social.complete_social_login('google').status_code,302)
            self.assertEqual(session.get('uid'),1)
            self.assertEqual(session.get('customer_session_version'),3)

    def test_stage_recovery(self):
        from urllib.parse import urlsplit
        if not isinstance(self.db,app.DatabaseConnection):
            self.db.execute('CREATE TABLE IF NOT EXISTS password_reset_tokens(id INTEGER PRIMARY KEY,user_id,token_hash,expires_at,used_at,created_at)')
        self.assertEqual(app._cars_reset_origin(),'https://www.gowesell.com')
        with patch.dict(os.environ,WESELL_CARS_RESET_ORIGIN='http://stage.invalid'):
            self.assertRaises(RuntimeError,app._cars_reset_origin)
        for dealer,email,page in [(False,'buyer@example.org','/saved-cars'),(True,'one@example.org','/dealer?view=ai')]:
            self.client=app.app.test_client()
            if dealer: self.dealer()
            else: self.signup()
            original=self.client
            self.assertEqual(original.get(page).status_code,200)
            self.client=app.app.test_client()
            with patch.dict(os.environ,WESELL_CARS_RESET_ORIGIN='https://stage.invalid'),patch.object(app,'send_password_reset_email',return_value=True) as send:
                for _ in range(2):
                    self.assertEqual(self.post('/forgot-password',email=email).status_code,302)
                send.assert_called_once()
                url=urlsplit(send.call_args.args[1])
            expires=self.db.execute("SELECT expires_at FROM password_reset_tokens WHERE used_at IS NULL").fetchone()["expires_at"]
            self.db.execute("UPDATE password_reset_tokens SET expires_at='2099-01-01T00:00:00' WHERE used_at IS NULL")
            self.db.commit()
            self.assertEqual(self.client.get(url.path).location,'/forgot-password')
            self.db.execute("UPDATE password_reset_tokens SET expires_at=? WHERE used_at IS NULL",(expires,))
            self.db.commit()
            response=self.client.get(url.path)
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.cache_control.no_store)
            self.assertEqual(response.headers['Referrer-Policy'],'no-referrer')
            password='fixture replacement passphrase'
            self.assertEqual(self.post(url.path,password=password,confirm_password=password).location,'/login')
            original.get(page)
            with original.session_transaction() as current: self.assertIsNone(current.get("uid"))
            self.assertEqual(url.netloc,'stage.invalid')
            self.assertEqual(self.client.get(url.path).location,'/forgot-password')
            self.assertEqual(self.post('/login',email=email,password=password).status_code,302)
            self.assertEqual(self.client.get(page).status_code,200)

    def test_stage_vehicle_creation(self):
        self.dealer()
        path='/dealer/vehicles/new'
        fields=dict(year='2024',make='Fixture',model='Test',price='22000',mileage='5',zip_code='92101',condition='used')
        for key,value in [('year','1000'),('price','-1'),('mileage','-5'),('make',' '),('model',''),('zip_code','bad'),('condition','bad')]:
            self.assertEqual(self.post(path,**{**fields,key:value}).status_code,200)
        self.assertEqual(self.db.execute('SELECT COUNT(*) AS n FROM vehicles').fetchone()['n'],30)
        self.assertEqual(self.post(path,**fields).status_code,302)
        self.assertEqual(self.db.execute("SELECT dealer_id FROM vehicles WHERE make='Fixture'").fetchone()['dealer_id'],1)

    def setUp(self):
        super().setUp()
        if isinstance(self.db, app.DatabaseConnection):
            pass
        else:
            self.db.executescript("""
                ALTER TABLE dealers ADD COLUMN email TEXT;
                ALTER TABLE dealers ADD COLUMN sales_phone TEXT;
                ALTER TABLE vehicles ADD COLUMN vin TEXT DEFAULT '';
                CREATE TABLE wesell_shopper_vehicle_details(vehicle_id,identity,history_url);
                CREATE TABLE wesell_dealership_ratings(lead_id,stars,comment);
                CREATE TABLE wesell_account_vehicle_saves(vehicle_id INTEGER,buyer_id INTEGER,PRIMARY KEY(vehicle_id,buyer_id));
                DROP TABLE leads;
                DROP TABLE lead_events;
                CREATE TABLE leads(id INTEGER PRIMARY KEY,vehicle_id,buyer_id,dealer_id,buyer_note,gas_station,status,dealer_note,appointment_time,created_at DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE lead_events(id INTEGER PRIMARY KEY,lead_id,actor_role,message,created_at DEFAULT CURRENT_TIMESTAMP);
            """)
        self.password='synthetic password'
        self.accept=app.cars_agreements.VERSION
        self.enterContext(patch("wesell_partner_sync.dealer_sync_summary",return_value=None))
        self.alert=self.enterContext(patch.object(app, '_wesell_send_inquiry_alert'))
        self.enterContext(patch.dict(os.environ,{},clear=True))
        self.client = app.app.test_client()

    def post(self,path,**data):
        with self.client.session_transaction() as s:
            data['csrf']=s.setdefault('csrf','test-session')
        return self.client.post(path,data=data)

    def signup(self,email='buyer@example.org'):
        response=self.post('/customer/register',email=email,password=self.password,name='Example',cars_agreement=self.accept)
        self.assertEqual(response.status_code,302)
        with self.client.session_transaction() as s:
            return s['uid']

    def dealer(self):
        response=self.post('/login',email='one@example.org',password=self.password)
        self.assertEqual(response.status_code,302)
        with self.client.session_transaction() as s:
            self.assertEqual(s.get('uid'),1)

    def test_stage_cookie_and_logout(self):
        r=self.client.get('/customer/login',base_url='https://shop.test')
        cookie=r.headers['Set-Cookie']
        for flag in ('HttpOnly','Secure','SameSite=Lax','Path=/'):
            self.assertIn(flag,cookie)
        self.assertNotIn('Domain=',cookie)
        self.client=app.app.test_client()
        self.client.get('/customer/register')
        with self.client.session_transaction() as s:
            first=s['csrf']
        self.signup()
        self.assertEqual(self.client.post('/logout',data={'csrf':first}).status_code,400)
        self.assertEqual(self.client.get('/dealer/account/billing').status_code,403)
        self.assertEqual(self.post('/logout').status_code,302)
        self.assertEqual(self.client.get('/dashboard').status_code,302)
        self.assertIsNone(self.client.get_cookie(app.app.config['SESSION_COOKIE_NAME']))

    def test_stage_revocation(self):
        uid=self.signup()
        self.db.execute('UPDATE users SET customer_session_version=customer_session_version+1 WHERE id=?',(uid,))
        self.db.commit()
        self.assertEqual(self.client.get('/dashboard').status_code,302)
        with self.client.session_transaction() as s: self.assertNotIn('uid',s)
        self.dealer()
        self.db.execute('UPDATE dealers SET approved=0 WHERE id=1')
        self.db.commit()
        self.assertEqual(self.client.get('/dealer/account/billing').status_code,302)
        with self.client.session_transaction() as s: self.assertNotIn('uid',s)

    def test_stage_dealer_registration(self):
        fields=dict(email='apply@example.org',password=self.password,name='Case',dealership='Staging Autos',city='San Diego',phone='5550101')
        self.assertIn('name="cars_agreement"',self.client.get('/dealer/register').text)
        self.assertEqual(self.post('/dealer/register',cars_agreement='stale',**fields).status_code,400)
        self.assertEqual(self.post('/dealer/register',cars_agreement=self.accept,**fields).status_code,302)
        row=self.db.execute('SELECT id,approved FROM dealers WHERE email=?',(fields['email'],)).fetchone()
        self.assertEqual(row['approved'],0)
        receipt=self.db.execute("SELECT version FROM cars_agreement_receipts WHERE action='dealer' AND reference_id=?",(str(row['id']),)).fetchone()
        self.assertEqual(receipt['version'],self.accept)
        self.assertNotIn(row['id'],[d['id'] for d in self.client.get(API+'dealers').json['dealers']])
        self.post('/login',**fields)
        with self.client.session_transaction() as s:self.assertNotIn('uid',s)
        self.db.execute('UPDATE dealers SET approved=1 WHERE id=?',(row['id'],))
        self.db.commit()
        self.post('/login',**fields)
        with self.client.session_transaction() as s:self.assertIn('uid',s)

    def test_stage_policies(self):
        import wesell_dealership_policies as dp
        self.db.execute(dp.SCHEMA)
        self.db.commit()
        self.dealer()
        self.enterContext(patch.dict(app.app.config,WESELL_DEALER_POLICY_ACTIVE_VERSION=dp.RECEIPT_VERSION))
        self.assertEqual(self.client.get('/dealer?view=ai').status_code,303)
        path='/dealer/policies'
        self.assertTrue(self.client.get(path).cache_control.no_store)
        self.assertEqual(self.post(path,version=dp.RECEIPT_VERSION).status_code,400)
        self.assertEqual(self.post(path,version='obsolete',policy=list(dp.POLICIES)).status_code,400)
        for _ in range(2):
            self.assertEqual(self.post(path,version=dp.RECEIPT_VERSION,policy=list(dp.POLICIES)).status_code,303)
        rows=self.db.execute('SELECT policy_snapshot FROM wesell_dealer_policy_acceptances').fetchall()
        self.assertEqual([r['policy_snapshot'] for r in rows],[dp.CONTENT])
        self.assertEqual(self.client.get('/dealer?view=ai').status_code,200)

    def test_stage_saved(self):
        uid=self.signup()
        for n in (1,1,28,29):
            self.assertEqual(self.post(f'/vehicle/{n}/account-save',action='save').status_code,303)
        self.assertEqual(len(self.db.execute('SELECT * FROM wesell_account_vehicle_saves').fetchall()),1)
        r=self.client.get('/saved-cars')
        self.assertIn('no-store',r.headers['Cache-Control'])
        self.assertIn('/vehicle/1/account-save',r.text)
        self.client=app.app.test_client()
        self.signup('another@example.org')
        self.assertNotIn('/vehicle/1/account-save',self.client.get('/saved-cars').text)
        self.post('/vehicle/1/account-save',action='remove')
        self.assertEqual(self.db.execute('SELECT buyer_id FROM wesell_account_vehicle_saves').fetchone()['buyer_id'],uid)
        self.post('/login',email='buyer@example.org',password=self.password)
        self.post('/vehicle/1/account-save',action='remove')
        self.assertFalse(self.db.execute('SELECT * FROM wesell_account_vehicle_saves').fetchall())

    def test_stage_inquiry(self):
        self.signup()
        buyer=self.client
        detail=buyer.get('/vehicle/1')
        self.assertIn('name="cars_agreement"',detail.text)
        self.assertEqual(self.post('/inquire/1',note='hello').status_code,400)
        self.assertEqual(self.post('/inquire/28',cars_agreement=self.accept).status_code,404)
        self.assertEqual(self.post('/inquire/1',cars_agreement=self.accept,note='Viewing requested').status_code,302)
        self.alert.assert_called_once()
        self.assertFalse(self.alert.call_args.args[-1])
        lead=self.db.execute('SELECT id,dealer_id FROM leads').fetchone()
        self.assertEqual(lead['dealer_id'],1)
        self.assertEqual(self.db.execute("SELECT version FROM cars_agreement_receipts WHERE action='inquiry'").fetchone()['version'],self.accept)
        path='/leads/'+str(lead['id'])
        response=buyer.get(path)
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.cache_control.no_store)
        self.assertEqual(response.headers['Referrer-Policy'],'no-referrer')
        self.client=app.app.test_client()
        self.signup('other@example.org')
        self.assertEqual(self.client.get(path).status_code,403)
        self.dealer()
        self.assertEqual(self.client.get(path).status_code,200)
        self.assertTrue(self.client.get(path).cache_control.no_store)
        before=self.db.execute('SELECT status FROM leads').fetchone()['status']
        self.assertEqual(self.post(path+'/dealer-response',action='propose',appointment_time='2000-01-01T01:00:00+02:00').status_code,302)
        self.assertEqual(self.db.execute('SELECT status FROM leads').fetchone()['status'],before)
        future='2099-01-01T10:00:00+00:00'
        self.assertEqual(self.post(path+'/dealer-response',action='propose',appointment_time=future).status_code,302)
        self.client=buyer
        self.assertEqual(self.post(path+'/buyer-response',action='accept').status_code,302)
        self.assertEqual(self.db.execute('SELECT status FROM leads').fetchone()['status'],'confirmed')

    def test_stage_tools(self):
        self.assertIn('wesell-guide.js',self.client.get('/ai-tools').text)
        self.assertEqual(self.client.get('/dealer?view=ai').status_code,302)
        self.dealer()
        for tab in ('inventory','leads','ai'):
            r=self.client.get('/dealer?view='+tab)
            self.assertEqual(r.status_code,200)
            if tab=='ai':self.assertIn('dealer-studio-v2.js',r.text)
        for url in ('/privacy','/dealers/privacy','/cars/privacy','/cars/ai','/cars/dealer','/cars/terms','/cars/cookies'):
            self.assertEqual(self.client.get(url).status_code,200)

    def test_stage_search(self):
        r=self.client.get(API+'inventory?condition=used&budget=3000&sort=price_low')
        self.assertEqual([v['price'] for v in r.json['items']],[1000,2000,3000])
        self.assertEqual(self.client.get(API+'inventory?condition=new&dealer_id=1').json['total'],1)
        self.assertEqual(self.client.get(API+'inventory/29').status_code,404)
        self.assertEqual(self.client.get(API+'inventory?dealer_id=3').json['items'],[])

def run(base):
    cls=type('StagedFlows',(Scenarios,base),{})
    suite=unittest.TestSuite(cls(k) for k in sorted(vars(Scenarios)) if k.startswith('test_stage'))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful(): raise SystemExit(1)

if __name__=='__main__': run(Workflows)
