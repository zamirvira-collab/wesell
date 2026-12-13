from scenarios import Scenarios, Workflows, app
import sys,json,base64,traceback
class Case(Scenarios,Workflows): pass
c=Case('test_stage_tools')
c.setUp()
try:
 for line in sys.stdin:
  req=json.loads(line)
  try:
   if req.get('dealer'):
    c.client=app.app.test_client()
    with c.client.session_transaction(base_url='https://stage.invalid') as sess: sess['csrf']='fixture'
    assert c.client.post('/login',base_url='https://stage.invalid',data=dict(email='one@example.org',password=c.password,csrf='fixture')).status_code==302
    print('{}',flush=True)
    continue
   r=c.client.open(req['path'],method=req['method'],data=req.get('postData',''),content_type='application/x-www-form-urlencoded',base_url='https://stage.invalid')
   headers=[dict(name=k,value=v) for k,v in r.headers if k.lower() not in ('set-cookie','content-length','transfer-encoding')]
   print(json.dumps(dict(responseCode=r.status_code,responseHeaders=headers,body=base64.b64encode(r.data).decode())),flush=True)
  except Exception as e:
   print(type(e).__name__,traceback.extract_tb(e.__traceback__)[-1].lineno,file=sys.stderr)
   print('{"responseCode":500}',flush=True)
finally:c.doCleanups()
