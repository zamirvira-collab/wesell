const vm=require('node:vm'), fs=require('node:fs'), assert=require('node:assert/strict');
const pages=JSON.parse(fs.readFileSync(0,'utf8'));
const wait=()=>new Promise(r=>setImmediate(r));
function tools(kind,model,timeout=setTimeout,transport){
  const ids={};
  function element(id){
    return {id,value:'',selectedIndex:0,children:[],elements:{amount:{}},dataset:{},append(...items){this.children.push(...items)},
      replaceChildren(...items){this.children=items},querySelectorAll(){return []},querySelector(){return element('title')},
      addEventListener(){},scrollIntoView(){},focus(){},setAttribute(){},getContext(){return {}}}
  }
  for(const m of pages[kind].matchAll(/\bid=["']([^"']+)["']/g))ids[m[1]]=element(m[1]);
  const document={getElementById(id){assert(ids[id],'Missing actual HTML element '+id);return ids[id]},createElement:element};
  const fetch=async path=>{
    assert(path.startsWith('/api/v1/dealership/inventory?'));
    const n=+new URL(path,'https://local.test').searchParams.get('page');
    assert([1,2].includes(n));
    return {headers:{get:()=>'application/json'},ok:true,json:async()=>pages.inventory[n-1]};
  };
  const form=class{constructor(el){return Object.entries(el.fields||{})}};
  const context={setTimeout:timeout,clearTimeout,AbortController,document,fetch:transport||fetch,window:{LanguageModel:model},location:{hash:'',search:''},URLSearchParams,FormData:form,confirm:()=>true};
  const file=kind==='shopper'?'wesell-guide.js':'dealer-studio-v2.js';
  vm.runInNewContext(fs.readFileSync('static/'+file,'utf8'),context,{filename:file,timeout:2000});
  return ids;
}
(async()=>{
  const event={preventDefault(){}};
  const stalled=(_,options)=>new Promise((resolve,reject)=>{
    options.signal.addEventListener('abort',()=>reject(Error('aborted')));
  });
  for(const kind of ['shopper','dealer']){
    let expire;
    const ui=tools(kind,null,fn=>{expire=fn},stalled);
    const form=ui.findCars||ui.searchCars;
    form.onsubmit({...event,target:form});
    expire(); await wait();
    assert.match((ui.searchStatus||ui.resultsInfo).textContent,/timed out/);
  }
  let calls=0;
  const retry=tools('shopper',null,setTimeout,async()=>{
    if(++calls===2)throw Error('offline');
    return {ok:true,headers:{get:()=>'application/json'},json:async()=>pages.inventory[calls===1?0:1]};
  });
  retry.findCars.onsubmit({...event,target:retry.findCars});await wait();
  await retry.loadMore.onclick();
  assert.equal(retry.loadMore.hidden,false);
  await retry.loadMore.onclick();
  assert.equal(retry.matches.children.length,27);
  console.log('Shopper pagination retry passed');
  const v=tools('shopper',null,setTimeout,stalled);
  v.vinText.value='1TEST2345ABCDEF78';
  const pendingVIN=v.vinForm.onsubmit(event);
  v.vinText.value='';v.vinText.oninput();
  await pendingVIN;
  assert.equal(v.vinResult.textContent,'');
  console.log('Both inventory deadlines and VIN cancellation passed');
  const s=tools('shopper');
  s.findCars.onsubmit({...event,target:s.findCars}); await wait();
  assert.equal(s.matches.children.length,24);
  await s.loadMore.onclick();
  assert.equal(s.matches.children.length,27);
  for(const card of s.matches.children.slice(0,2))card.children[3].onclick();
  s.goalAI.selectedIndex=2; await s.askLocal.onclick();
  assert.match(s.aiOutput.value,/Compared with first/);
  assert.match(s.aiStatus.textContent,/unavailable/);
  s.estimate.fields={amount:12000,extras:0,deposit:0,apr:0,months:12,operating:0};
  s.estimate.onsubmit({...event,target:s.estimate});
  assert.match(s.costOutput.textContent,/Monthly payment \$1,000.00/);
  s.clearGuide.onclick();assert.equal(s.aiOutput.value,'');
  console.log('Shopper inventory, paging, comparison, cost, fallback and clear passed');
  const d=tools('dealer');
  d.searchCars.onsubmit(event);await wait();
  assert.equal(d.cars.children.length,24);
  await d.cars.children[0].children[1].onclick();
  assert.match(d.median.textContent,/median across/);
  d.replyTitle.value='Example';d.writeReply.onclick();await wait();
  assert.match(d.answer.value,/Thanks for your interest/);
  d.vehicleTitle.value='Synthetic sedan';d.price.value='14000';d.mileage.value='30000';
  d.campaign.onsubmit({...event,submitter:{value:'template'}});await wait();
  assert.match(d.ad.value,/Synthetic sedan/);assert.match(d.ad.value,/14,000/);
  console.log('Dealer inventory, median, fallback reply and advertisement template passed');
  for(const [text,found] of [
    ['$14,000 · 30,000 mi',true], ['$14000.00 / 30000 miles',true],
    ['$140,000 · 30,000 mi',false], ['$14,000.50 · 30,000 mi',false],
    ['$14,000 · -30,000 mi',false], ['$14,000 · 130,000 mi',false], ['$14,000 · 30,000 minutes',false]
  ]){
    d.ad.value=text;d.review.onclick();await wait();
    assert.equal(d.coach.textContent.includes('Price and mileage text found.'),found,text);
  }
  console.log('Dealer fallback rejects mismatched price, mileage and units');
  for(const kind of ['shopper','dealer']){
    let disposed=false;
    const ai=tools(kind,{create:async()=>({prompt:async()=>'Simulated response',destroy(){disposed=true}})});
    if(kind==='shopper'){await ai.askLocal.onclick();assert.equal(ai.aiOutput.value,'Simulated response')}
    else{ai.writeReply.onclick();await wait();assert.equal(ai.answer.value,'Simulated response')}
    if(kind==='dealer'){
      ai.vehicleTitle.value='Sedan';ai.price.value='1400';ai.mileage.value='3000';
      ai.campaign.onsubmit({...event,submitter:{value:'template'}});await wait();
      ai.ad.value='$14,000 / 3,000 minutes';ai.review.onclick();await wait();
      assert.match(ai.coach.textContent,/Simulated response.*missing exact values/s);
    }
    assert(disposed);
  }
  for(const kind of ['shopper','dealer']){
    for(const stall of ['create','prompt']){
      let expire, disposed=false, finish;
      const pending=new Promise(resolve=>{finish=resolve});
      const session={prompt:()=>pending,destroy(){disposed=true}};
      const model={create:()=>stall==='create'?pending:Promise.resolve(session)};
      const ui=tools(kind,model,callback=>{expire=callback});
      if(kind==='shopper')ui.askLocal.onclick();else ui.writeReply.onclick();
      await wait();
      assert.equal(typeof expire,'function','AI needs a deadline when '+stall+' stalls');
      expire();await wait();
      const output=kind==='shopper'?ui.aiOutput:ui.answer;
      assert(output.value.length>0);
      const fallback=output.value;
      finish(stall==='create'?session:'late reply');await wait();
      assert.equal(output.value,fallback);
      assert(disposed);
    }
  }
  console.log('Both tools recover from stalled startup and inference, discard late output and release sessions.');
  console.log('Simulated browser model response and cleanup passed for both interfaces. No real AI inference or browser rendering.');
})().catch(e=>{console.error(e);process.exitCode=1});
