"""Run with python test_dealercenter_sync.py in an isolated environment with pgserver."""
import tempfile,hashlib,os,time,json,datetime
from pathlib import Path
from flask import Flask,Blueprint
import pgserver,psycopg2
from psycopg2.extras import DictCursor
import wesell_partner_sync as sync
import dealercenter_worker as worker
from wesell_mobile_dealership import register_mobile_dealership
from unittest.mock import patch

tmp=tempfile.TemporaryDirectory()
root=Path(tmp.name)
server=pgserver.get_server(root/'pg')
class DB:
    def __init__(self):
        self.c=psycopg2.connect(server.get_uri())
    def execute(self,q,p=None):
        cur=self.c.cursor(cursor_factory=DictCursor)
        cur.execute(q.replace('?','%s'),p or ())
        return cur
    def commit(self): self.c.commit()
    def rollback(self): self.c.rollback()
    def close(self): self.c.close()
db=DB()
db.execute("""CREATE TABLE dealers(id serial primary key,name text,city text,approved int);
INSERT INTO dealers(name,approved) VALUES ('Test lot',1),('Second lot',1);
CREATE TABLE vehicles(id serial primary key,dealer_id int,year int,make text,model text,trim text,price int,mileage int,image_url text,description text,zip_code text,condition text,vin text,active int,created_at timestamp default now());
INSERT INTO vehicles(dealer_id,vin,active) VALUES(1,'manual',1);""")
db.commit()
sync.init_schema(DB)
sync.init_schema(DB)
app=Flask(__name__)
app.testing=True
bp=Blueprint('owner_portal',__name__,url_prefix='/we-sell-admin')
bp.add_url_rule('/','dashboard',lambda:'Dashboard')
sync.register_routes(bp,lambda:db,lambda f:f,lambda:'test',lambda:None)
app.register_blueprint(bp)
app.add_url_rule('/vehicle/<int:vid>','vehicle',lambda vid:'ok')
register_mobile_dealership(app,lambda:db,None,None)
client=app.test_client()
portal='/we-sell-admin/inventory-sync/dealership'
account='27394626'
feed='WS0000000001'
token='a'*64
def bind(value):
    return client.post(portal,data=dict(feed_id=value,account=account,action='bind')).status_code
assert bind(feed)==302
assert bind('WS0000000002')==409
db.execute('UPDATE wesell_dealer_feed_connections SET token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
db.commit()
print('PASS schema, owner mapping and duplicate mapping protection')
def csvdata(count=6,price=15200,miles=45000):
    header='AccountID,StockNumber,VIN,Year,Make,Model,SpecialPrice,Odometer,PhotoURLs,Condition,Status\n'
    return (header+''.join(f'{account},S{i},1HGCM82633A00435{i},2020,Example,Test,{price},{miles},https://example.org/a.jpg|https://example.org/b.jpg,Used,In Inventory\n' for i in range(count))).encode()
data=csvdata()
for bad in [csvdata(0),data.replace(b'27394626',b'999',1),data.replace(b'S1',b'S0'),data.replace(b'15200',b'0'),data.replace(b'https:',b'http:'),data[:65],data.replace(b'Used',b'Unknown')]:
    try: worker.build(bad,account,'used',1)
    except ValueError: pass
    else: raise RuntimeError('invalid feed accepted')
print('PASS empty, mixed dealer, duplicate stock, zero price, insecure photo, missing headers, unknown condition')
dc=portal.replace("dealership","dealercenter")
def submit(body):
    return client.post(dc+'/'+feed,data=body,content_type='application/json',headers={'Authorization':'Bearer '+token})
def deliver(url,secret,raw):
    assert url.endswith(dc+'/'+feed) and token==secret
    result=submit(raw)
    assert result.status_code==200,result.data
    assert submit(raw).json['replayed']
conf=dict(account=account,condition='used',feed=feed,token=token,first_sha256=hashlib.sha256(data).hexdigest())
csvfile=root/f'DealerCenter_{datetime.date.today():%Y%m%d}_{account}.csv'
log=root/'log'
stamp=int(time.time())-200
def put(content,kind):
    csvfile.write_bytes(content)
    os.utime(csvfile,(stamp,stamp))
    log.write_text(time.ctime(stamp)+f' [pid 1] [dealercenter] {kind} UPLOAD: Client "example", "/incoming/{csvfile.name}", {len(content)} bytes, 10Kbyte/sec\n')
def run(live=True):
    worker.scan(conf,root,root,log,deliver,live)
put(data,'FAIL')
run(False)
try: run()
except ValueError as exc: assert 'FTPS' in str(exc)
else: raise AssertionError()
assert db.execute('SELECT count(*) FROM vehicles').fetchone()[0]==1
put(data,'OK')
run()
run()
print('PASS preview, failed transfer, full import, idempotent replay')
stamp+=10
put(csvdata(5,13000,48000),'OK')
run()
api='/api/v1/dealership/inventory'
rows=client.get(api).json
assert rows['total']==5,rows
item=rows['items'][0]
assert item['price']==13000 and item['mileage']==48000 and len(item['photo_urls'])==2
assert client.get(api+'/7').status_code==404
assert db.execute('select active from vehicles where id=1').fetchone()[0]==1
assert b'27394626' in client.get(portal).data
print('PASS price, mileage, gallery, owner status, mobile API, absent listing hidden, manual listing preserved')
rev=stamp*10**9+1
for bad in [worker.build(data,account,'used',1),worker.build(csvdata(1),account,'used',rev),worker.build(data,account,'used',rev).replace(b'27394626',b'1234')]:
    assert submit(bad).status_code==409
assert client.get(api).json['total']==5
assert submit(worker.build(csvdata(5).replace(b'In Inventory',b'Sold',1),account,'used',rev)).status_code==200
assert client.get(api).json['total']==4
print('PASS stale, large drop, account mismatch, sold status')
with patch('dealercenter_worker.smtplib.SMTP') as smtp:
    conf['smtp']=dict(sender='a@example.org',recipient='b@example.org',host='example.org',user='a',password='fake')
    worker.alert(conf,'Test',root)
    worker.alert(conf,'Test',root)
    smtp.return_value.__enter__.return_value.send_message.assert_called_once()
print('PASS simulated SMTP alert and rate limit')
from jinja2 import Environment
Environment().parse((Path(__file__).parent/'templates/vehicle.html').read_text())
assert client.post(dc+'/'+feed,json={}).status_code==401
assert client.post(portal+'/'+feed,data=worker.build(data,account,'used',1),content_type='application/json',headers={'Authorization':'Bearer '+token}).status_code==400
print('PASS template parse, authentication, endpoint isolation')
first=sync.dealer_sync_summary(db,1)
assert first['active_count']==4 and first['missing_photos']==0 and first['failed']
assert sync.dealer_sync_summary(db,2) is None
other='WS0000000002'
second='99999999'
assert client.post(portal,data=dict(feed_id=other,account=second,action='bind')).status_code==302
assert not sync.dealer_sync_summary(db,2)['configured']
key='b'*64
db.execute('UPDATE wesell_dealer_feed_connections SET token_hash=? WHERE dealer_id=2',(hashlib.sha256(key.encode()).hexdigest(),))
db.commit()
raw=worker.build(csvdata(2,29000).replace(account.encode(),second.encode()).replace(b'1HG',b'2HG'),second,'used',1)
def second_post(secret):
    return client.post(dc+'/'+other,data=raw,content_type='application/json',headers={'Authorization':'Bearer '+secret})
assert second_post(token).status_code==401
assert second_post(key).status_code==200
assert sync.dealer_sync_summary(db,2)['active_count']==2
assert sync.dealer_sync_summary(db,1)['active_count']==4
assert db.execute('SELECT count(*) FROM vehicles WHERE dealer_id=1 AND price=29000').fetchone()[0]==0
db.execute("UPDATE wesell_dealer_feed_connections SET last_success=now()-interval '49 hours' WHERE dealer_id=2")
assert sync.dealer_sync_summary(db,2)['overdue']
db.rollback()
print('PASS overlapping stock numbers, separate tokens, isolated counts, error and overdue states')
db.close()
server.cleanup()
tmp.cleanup()
