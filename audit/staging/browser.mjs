import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {mkdtempSync} from 'node:fs';
import {setTimeout as wait} from 'node:timers/promises';
const root='https://stage.invalid';
const server=spawn(process.env.P || 'python3',['-B','audit/staging/browser.py'],{stdio:['pipe','pipe','inherit'],env:{PATH:process.env.PATH}});
// Always use an ephemeral profile and isolate macOS credential storage.
const profile=mkdtempSync('/private/tmp/ws-browser-');
const chrome=spawn('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',['--headless','--password-store=basic','--use-mock-keychain','--remote-debugging-pipe','--disable-background-networking','--disable-sync','--no-first-run','--host-resolver-rules=MAP * ~NOTFOUND','--user-data-dir='+profile,'about:blank'],{env:{HOME:profile,PATH:process.env.PATH,TMPDIR:profile},stdio:['ignore','ignore','ignore','pipe','pipe']});
chrome.once('exit',(code,signal)=>{
  if(!chrome.killed){console.error('Chrome exited before test completion',code,signal);server.kill();process.exit(2)}
});
let seq=0,sessionId,buffer='',pending=new Map(),queue=[],errors=0;
const flask=req=>new Promise(resolve=>{queue.push(resolve);server.stdin.write(JSON.stringify(req)+'\n')});
createInterface({input:server.stdout}).on('line',line=>queue.shift()(JSON.parse(line)));
function send(method,params={}){return new Promise((resolve,reject)=>{let id=++seq;pending.set(id,r=>r.error?reject(Error(method)):resolve(r.result));chrome.stdio[3].write(JSON.stringify({method,params,id,sessionId})+'\0')})}
async function event(m){
 if(m.id){pending.get(m.id)(m);pending.delete(m.id);return}
 if(m.method==='Runtime.exceptionThrown'){errors++;console.log('JS exception',m.params.exceptionDetails.lineNumber)}
 if(m.method==='Fetch.requestPaused'){
 const {requestId,request}=m.params,u=new URL(request.url);
 if(m.params.resourceType==='Image'||u.origin!==root)return send('Fetch.failRequest',{requestId,errorReason:'BlockedByClient'});
 const result=await flask({path:u.pathname+u.search,method:request.method,postData:request.postData});
 if(result.responseCode>=400&&u.pathname!='/favicon.ico'||request.method==='POST')console.log(request.method,u.pathname,result.responseCode);
 return send('Fetch.fulfillRequest',{requestId,...result})}
}
chrome.stdio[4].setEncoding('utf8').on('data',chunk=>{buffer+=chunk;let i;while((i=buffer.indexOf('\0'))>=0){event(JSON.parse(buffer.slice(0,i)));buffer=buffer.slice(i+1)}});
const run=async expression=>{let r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error('Evaluation failed '+r.exceptionDetails.lineNumber);return r.result.value};
const check=async(label,expr)=>{for(let i=0;i<360;i++){await wait(100);if(await run(expr)){console.log('PASS',label);return}}throw Error(label)};
const go=async path=>{await send('Page.navigate',{url:root+path});await check(path,'location.pathname==='+JSON.stringify(path.split('?')[0])+' && document.readyState==="complete"')};
const timer=setTimeout(()=>{chrome.kill();server.kill();process.exit(2)},245000);
try{
 const {targetId}=await send('Target.createTarget',{url:'about:blank'});
 ({sessionId}=await send('Target.attachToTarget',{targetId,flatten:true}));
 await send('Page.enable');await send('Runtime.enable');await send('Fetch.enable',{patterns:[{urlPattern:'*'}]});
 await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:2,mobile:true});
 await send('Page.addScriptToEvaluateOnNewDocument',{source:'window.q=s=>document.querySelector(s)'});
 await go('/customer/register');
 await run(`q('[name=name]').value='Fixture';q('[name=email]').value='browser@example.invalid';q('[name=password]').value='local-only-fixture';q('[name=cars_agreement]').click();q('[name=password]').form.requestSubmit()`);
 await check('register',`location.pathname==='/'`);
 await go('/customer/login');
 await run(`q('[name=email]').value='browser@example.invalid';q('[name=password]').value='local-only-fixture';q('[name=password]').form.requestSubmit()`);
 await check('login',`location.pathname!='/customer/login'`);
 await go('/dealerships/results');
 await run(`q('#cars-filter-button').click();q('[name=max_price]').value='1000';q('#wm-shop-filters').requestSubmit()`);
 await check('filter',`document.body.innerText.includes('1 vehicle found')`);
 await go('/vehicle/1');
 await run(`q('button[value=save]').click()`);
 await check('save',`!!q('button[value=remove]')`);
 await go('/saved-cars');await check('saved list',`!!q('form[action="/vehicle/1/account-save"]')`);
 await go('/vehicle/1');await run(`q('[name=cars_agreement]').click();q('[name=note]').value='Synthetic';q('[name=note]').form.requestSubmit()`);
 await check('inquiry',`location.pathname.startsWith('/leads/')`);
 await go('/ai-tools');console.log('model',await run('typeof window.LanguageModel'));
 await run("q('#findCars').requestSubmit()");await check('shopper search',`q('#matches').children.length===24`);
 await run("q('#loadMore').click()");await check('more',`q('#matches').children.length>24`);
 await run("q('#askLocal').click()");await check('shopper output and controls',`q('#aiOutput').value.length>0&&!q('#askLocal').disabled`);console.log('shopper status',await run("q('#aiStatus').textContent"),await run("q('#askLocal').disabled"));
 await flask({dealer:true});await go('/dealer?view=ai');
 await run("q('#searchCars').requestSubmit()");await check('dealer search',`q('#cars').children.length>0`);
 await run("q('#replyTitle').value='Example';q('#writeReply').click()");await check('dealer output and controls',`q('#answer').value.length>0&&!q('#writeReply').disabled`);console.log('dealer status',await run("q('#studioStatus').textContent"),await run("q('#writeReply').disabled"));
 await go('/dealer?view=inventory');
 await check('edit access',`!!q('a[href*="/dealer/inventory/"]')`);
 console.log('JS errors',errors);if(errors)process.exitCode=1;
}catch(e){console.log('FAIL',e.message,await run('location.pathname'),await run('Array.from(document.querySelectorAll(":invalid")).map(el=>el.name)'));process.exitCode=1}
finally{clearTimeout(timer);server.stdin.end();chrome.kill()}
