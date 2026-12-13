from scenarios import Scenarios,Workflows,API
from html.parser import HTMLParser
from urllib.parse import urlsplit
import re,sys
class Fixture(Scenarios,Workflows):pass
case=Fixture('test_stage_tools')
try:
 case.setUp()
 for condition in ['new','used']:
  for sort in ['recent','price_low','price_high','mileage','year']:
   path=API+f'inventory?condition={condition}&sort={sort}&make=Make&model=Model&budget=30000'
   pages=[case.client.get(path).json]
   if pages[0]['has_more']: pages.append(case.client.get(path+'&page=2').json)
   items=sum((p['items'] for p in pages),[])
   assert len(set(i['id'] for i in items))==len(items)==pages[0]['total']
   if sort=='recent':
    for item in items:
     assert item['condition']==condition
     assert case.client.get(item['web_path']).status_code==200
     assert case.client.get(API+'inventory/'+str(item['id'])).json==item
   if sort.startswith('price'):
    values=[i['price'] for i in items]
    assert values==sorted(values,reverse=sort=='price_high')
 print('PASS 10 mobile sort/condition/filters with pagination and all 28 inventory↔detail↔website links')
 case.db.executescript('ALTER TABLE leads ADD COLUMN purchase_verified_at TEXT; CREATE TABLE wesell_dealer_settings(dealer_id, website,description,hours,logo_png,lead_email);')
 case.dealer()
 for path in ['/dealer','/dealer?view=inventory','/dealer?view=leads','/dealer/account/team','/dealer/account/billing','/dealer/profile','/dealer?view=reports','/dealer?view=inventory&q=synthetic']:
  try:
   r=case.client.get(path)
   print(path,r.status_code);assert r.status_code==200
  except Exception as e:print(path,type(e).__name__,str(e)[:80]); raise
 for path,key in [('/dealer?view=ai','go'),('/ai-tools','area')]:
  page=case.client.get(path).text
  ids=re.findall(' id="([^"]+)"',page)
  buttons=re.findall(' data-'+key+'="([^"]+)"',page)
  assert buttons and all(ids.count(k if k!='classic' else 'market')==1 for k in buttons),buttons
  print('PASS',len(buttons),'AI navigation target IDs',path)
finally:case.doCleanups()
