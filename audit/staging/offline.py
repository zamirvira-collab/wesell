from scenarios import Scenarios,Workflows,app,root
import io,sqlite3,sys,runpy
from urllib.parse import urlsplit
from unittest.mock import patch
class Fixture(Scenarios,Workflows): pass
case=Fixture('test_stage_inquiry')
class Offline:
    def open(self,url,timeout):
        target=urlsplit(url)
        if target.netloc!='stage.invalid': raise RuntimeError('Unexpected host')
        r=case.client.get(target.path+'?'+target.query,base_url='https://stage.invalid')
        body=io.BytesIO(r.data)
        body.status=r.status_code
        return body
try:
    case.setUp()
    with patch('urllib.request.build_opener',return_value=Offline()),patch.object(sys,'argv',['offline','https://stage.invalid']):
        print('IN-PROCESS FLASK ONLY. No HTTPS connection.')
        runpy.run_path(str(root/'release/staging.py'),run_name='__main__')
    case.test_stage_inquiry()
    case.db.commit()
    with sqlite3.connect(':memory:') as snapshot, sqlite3.connect(':memory:') as restored:
        case.db.backup(snapshot)
        snapshot.backup(restored)
        case.assertEqual(list(case.db.iterdump()),list(restored.iterdump()))
        restored.execute("UPDATE leads SET status='cancelled'")
        restored.rollback()
        case.assertEqual(restored.execute('SELECT status FROM leads').fetchone()[0],'confirmed')
        print('SQLite synthetic snapshot, restore and rollback passed')
finally:
    case.doCleanups()
