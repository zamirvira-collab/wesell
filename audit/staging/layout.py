from scenarios import Scenarios,Workflows,app
from pathlib import Path
import time,statistics,re
class Case(Scenarios,Workflows): pass
c=Case('test_stage_tools')
c.setUp()
import tempfile
out=Path(tempfile.mkdtemp(prefix='wesell-layout-'))
print(out)
out.mkdir(exist_ok=True)
frames=[]
for i,path in enumerate(['/','/dealerships/results','/vehicle/1','/customer/register','/customer/login','/sell-your-car','/ai-tools','/cars/privacy','/saved-cars','/dealer?view=inventory','/dealer?view=ai','/dealer?view=leads']):
 if i==8:c.signup()
 if i==9:c.dealer()
 times=[]
 for _ in range(11):
  t=time.perf_counter()
  r=c.client.get(path)
  times.append((time.perf_counter()-t)*1000)
 assert r.status_code==200,path
 print(i,path,round(statistics.median(times),2),len(r.data),'viewport' in r.text)
 html=re.sub(r'<script\b.*?</script>','',r.text,flags=re.S|re.I).replace('/static/',Path('static').resolve().as_uri()+'/')
 (out/f'{i}.html').write_text('<meta http-equiv="Content-Security-Policy" content="default-src &apos;none&apos;; style-src &apos;unsafe-inline&apos; file:; img-src data: file:; font-src file:;">'+html)
 for w in (320,390,768,1440):
  frames.append(f'<iframe width="{w}" height="850" src="{i}.html"></iframe>')
(out/'index.html').write_text(''.join(frames)+'''<script>onload=()=>{document.body.innerText=JSON.stringify([...document.querySelectorAll("iframe")].map(f=>[f.getAttribute("src"),f.width,f.contentDocument.documentElement.scrollWidth]))}</script>''')
c.doCleanups()
