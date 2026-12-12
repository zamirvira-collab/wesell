(() => {
  'use strict';
  const el=id=>document.getElementById(id);
  const panel=el('marketWeek'), status=el('weekStatus'), list=el('weekList'), days=el('weekDays');
  const message=text=>status.textContent=text;
  const create='https://www.facebook.com/marketplace/create/vehicle';
  const manage='https://www.facebook.com/marketplace/you/selling';
  const dateLabel=d=>new Date(d+'T12:00:00Z').toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric',timeZone:'UTC'});
  function node(tag,text,cls='') {
    const n=document.createElement(tag); n.textContent=text; n.className=cls; return n;
  }
  function button(text,handler,cls='') {
    const b=node('button',text,cls); b.type='button'; b.onclick=handler; return b;
  }
  let data,loading=false,tab='';
  async function load(vehicle=null) {
    if(loading) return;
    loading=true;
    el('weekRefresh').disabled=true;
    message('Checking WE-SELL inventory…');
    const body=new URLSearchParams({csrf:panel.dataset.csrf});
    if(vehicle!==null) {body.set('action','done');body.set('vehicle',vehicle);}
    try {
      const r=await fetch(panel.dataset.url,{method:'POST',body,cache:'no-store'});
      if(!r.headers.get('content-type')?.includes('application/json')) throw Error('Unable to load inventory. Reload the page and check your sign-in.');
      const result=await r.json();
      if(!r.ok) throw Error(result.error || 'Refresh inventory to try again.');
      data=result;
      if(vehicle!==null) tab='due';
      draw();
    } catch(e) { days.replaceChildren();list.replaceChildren();data=null;message(e.message); }
    finally {loading=false;el('weekRefresh').disabled=false;}
  }
  // Private browser-side preferences, scoped to the dealership.
  let groups=[],scope='';
  const notice=text=>el('placeNotice').textContent=text;
  function read(key,initial) {
    try {return JSON.parse(localStorage.getItem(scope+key)) ?? initial;} catch {return initial;}
  }
  function store(key,value) {
    try {localStorage.setItem(scope+key,JSON.stringify(value));return true;}
    catch {message('Browser storage unavailable. Changes will not persist.');return false;}
  }
  function setup(){
    const key='wesell:groups:'+data.dealer+':';
    if(scope===key) return;
    scope=key;groups=read('names',[]);
    el('placeNames').value=groups.join('\n');
    el('placeCount').textContent=groups.length+' of 21 groups';
  }
  el('placeFile').onchange=async event=>{
    const file=event.target.files[0];
    if(!file) return;
    if(file.size>15000) return notice('Select a short text file.');
    el('placeNames').value=await file.text();
    notice('Check the names and save. You can add a 21st group.');
  };
  el('placeSave').onclick=()=>{
    if(!data) return notice('Refresh your dealership inventory first.');
    const names=el('placeNames').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
    if(names.length>21||names.some(n=>n.length>180||n.toLowerCase()==='marketplace')||
       new Set(names.map(n=>n.toLowerCase())).size!==names.length) return notice('Enter up to 21 unique group names. Marketplace is already included.');
    if(!store('names',names)) return notice('Could not save in this browser.');
    groups=names;
    el('placeCount').textContent=groups.length+' of 21 groups';
    notice('Saved locally. Select the groups separately on Facebook.');
    draw();
  };
  function tracking(v) {
    const area=node('details','','box');
    const head=node('summary','');head.style.cursor='pointer';
    area.append(head,node('p','Check only after you verify each destination on Facebook. These marks stay on this device for this review cycle.','hint'));
    const key='checked:'+v.id+':'+v.due;
    const done=new Set(read(key,[]));
    const names=['Marketplace',...groups];
    function count(){head.textContent='Confirmed by you · '+names.filter(n=>done.has(n)).length+' of '+names.length+' places';}
    count();
    for(const name of names){
      const line=node('label','','check'), check=node('input','');
      check.type='checkbox';check.checked=done.has(name);
      check.onchange=()=>{if(check.checked)done.add(name);else done.delete(name);store(key,[...done]);count();};
      line.append(check,document.createTextNode(name));area.append(line);
    }
    return area;
  }
  function worksheet(v,ad) {
    const sheet=node('details','','box'),summary=node('summary','Marketplace fields & photos');
    summary.style.cursor='pointer';
    const body=node('div','','stack'),grid=node('div','','tiles');
    body.style.marginTop='14px';
    body.append(node('p','Transfer these values to the matching Facebook fields. Verify dropdowns, title, damage, accident history and warranty. Blank values need review. Edits stay in this browser.','hint'));
    if(v.photo){
      try{
        const url=new URL(v.photo,location.origin);
        if(url.protocol==='https:' || url.origin===location.origin){
          const photo=node('a','Open main photo ↗','detail-link');
          photo.href=url.href;photo.target='_blank';photo.rel='noopener noreferrer';body.append(photo);
        }
      }catch{}
    }
    body.append(node('p','Choose the main photo first. Your example allows 20 photos and one optional video up to 60 seconds. Upload media in Facebook.','hint'),grid);
    const key='fields:'+v.id+':'+v.due, saved=read(key,{}), inputs={};
    const conflict=node('p','','msg');
    const labels={type:'Vehicle type',year:'Year',make:'Make',model:'Model',trim:'Trim',body:'Body style',exterior:'Exterior color',interior:'Interior color',transmission:'Transmission',fuel:'Fuel type',mileage:'Mileage',title:'Clean title and no significant damage or persistent problems',owners:'Number of owners',owed:'Money still owed',location:'Location / ZIP',price:'Price ($)',description:'Description'};
    const defaults={type:'Cars & Trucks',...v.fields};
    function validate(){
      const style=inputs.body.value.toLowerCase(), desc=inputs.description.value.toLowerCase();
      const warnings=[];
      if((style.includes('sedan')&&desc.includes('wagon'))||(style.includes('wagon')&&desc.includes('sedan'))) warnings.push('Body style and description may disagree. Verify sedan versus wagon.');
      if(inputs.title.value==='Yes' && /salvage|rebuilt|significant damage/.test(desc)) warnings.push('Check title and damage history before claiming a clean title.');
      const missing=Object.keys(labels).filter(k=>!inputs[k].value.trim());
      summary.textContent='Marketplace fields & photos · '+missing.length+' blank';
      conflict.textContent=warnings.join(' ');
    }
    for(const [k,label] of Object.entries(labels)){
      const box=node('div','','stack'), tag=node('label',label);
      const select=['title','owed'].includes(k);
      const control=node(select?'select':k==='description'?'textarea':'input','');
      if(select) for(const option of ['','Yes','No']) control.add(new Option(option||'Verify first',option));
      if(k==='description'){control.rows=6;box.style.gridColumn='1 / -1';}
      if(['price','mileage','year'].includes(k)) control.inputMode='numeric';
      control.placeholder='Verify or enter';
      const source=String(defaults[k]??'');
      control.value=saved[k]?.source===source?saved[k].value:source;
      control.oninput=()=>{
        saved[k]={source,value:control.value};store(key,saved);validate();
      };
      inputs[k]=control;
      const copyField=button('Copy '+label.split(' and ')[0],async()=>{
        if(!control.value.trim()){control.focus();return;}
        try{await navigator.clipboard.writeText(control.value);copyField.textContent='Copied';}
        catch {control.focus();control.select?.();copyField.textContent='Copy manually';}
        setTimeout(()=>copyField.textContent='Copy '+label.split(' and ')[0],1800);
      });
      tag.append(control);box.append(tag,copyField);grid.append(box);
    }
    const update=button('Build draft from reviewed fields',()=>{
      const get=k=>inputs[k].value.trim();
      const lines=[['year','make','model','trim'].map(get).filter(Boolean).join(' '),
        [get('price')&&'$'+get('price').replace(/^\$/,''),get('mileage')&&get('mileage')+' mi',get('location')].filter(Boolean).join(' · '),
        ['body','exterior','interior','transmission','fuel'].filter(k=>get(k)).map(k=>labels[k]+' — '+get(k)).join('\n'),get('description')];
      ad.value=lines.filter(Boolean).join('\n\n');ad.dispatchEvent(new Event('input'));ad.focus();
    });
    body.insertBefore(conflict,grid);
    body.append(update,node('p','On Facebook, review the AI label and commenting settings. Leave paid promotion off unless you intend to purchase an ad.','hint'));
    sheet.append(summary,body);validate();return sheet;
  }
  function draw() {
    setup();
    const {items,first}=data;
    days.replaceChildren();list.replaceChildren();
    message(items.length ? items.length+' active vehicles · '+items.filter(v=>v.ready).length+' due now · Review each draft before sharing.' : 'No eligible vehicles yet. Add or activate a vehicle in Inventory, then refresh.');
    const buckets=new Map([['due',items.filter(v=>v.ready)]]);
    for(let i=0;i<7;i++){
      const date=new Date(first+'T12:00:00Z');
      date.setUTCDate(date.getUTCDate()+i);
      const key=date.toISOString().slice(0,10);
      buckets.set(key,items.filter(v=>!v.ready && v.due===key));
    }
    if(!buckets.has(tab)) tab=buckets.get('due').length?'due':first;
    for(const [key,group] of buckets) {
      const b=button((key==='due'?'Due now':dateLabel(key))+' · '+group.length,()=>{tab=key;draw();},key===tab?'primary':'');
      b.setAttribute('aria-pressed',String(tab===key));days.append(b);
    }
    const group=buckets.get(tab);
    if(!group.length) list.append(node('p',tab==='due'?'You’re caught up.':'No vehicles scheduled for this evening.'));
    for(const v of group) {
      const card=node('article','','stack box'), row=node('div','','row');
      const ad=node('textarea','');ad.value=v.ad;ad.rows=5;ad.setAttribute('aria-label','Draft for '+v.title);
      const link=node('a','Vehicle & photos ↗','detail-link');
      link.href='/vehicle/'+v.id;link.target='_blank';link.rel='noopener';
      card.append(node('h3',v.title),node('p',dateLabel(v.due)+' · 7:00 PM PT'+(v.last?' · Last marked done '+dateLabel(v.last):'')),ad);
      const receipt=node('p','','hint');
      async function copy(url) {
        if(!ad.value.trim()) return;
        try {
          const pending=navigator.clipboard.writeText(ad.value);
          if(url) window.open(url,'_blank','noopener,noreferrer');
          await pending; receipt.textContent='Copied. Paste and verify details and photos on Facebook.';
        } catch { ad.select();receipt.textContent='Use Copy on the selected text, then open Facebook below.'; }
      }
      row.append(link,button('Copy draft',()=>copy()));
      if(v.ready){
        row.append(button(v.last?'Copy & manage listings ↗':'Copy & create listing ↗',()=>copy(v.last?manage:create),'primary'),
          button('Mark done',()=>{if(confirm('Finished on Facebook? Schedule the next review in seven days?')) load(v.id);}));
      } else receipt.textContent='Preview only. Posting actions appear at 7:00 PM Pacific.';
      const edit=node('a','Manage existing ads ↗','detail-link');
      edit.href=manage;edit.rel='noopener';edit.target='_blank';row.append(edit);
      const draftKey='draft:'+v.id+':'+v.due, previous=read(draftKey,null);
      if(previous?.original===v.ad) ad.value=previous.value;
      ad.oninput=()=>store(draftKey,{original:v.ad,value:ad.value});
      card.insertBefore(worksheet(v,ad),ad);
      card.append(row,receipt,tracking(v));list.append(card);
    }
  }
  el('weekRefresh').onclick=()=>{tab='';load();};
  const visible=()=>!el('facebook').hidden && !document.hidden;
  let minute='';
  function refresh(){
    if(!visible()) return;
    const now=new Date().toLocaleTimeString('en-US',{hourCycle:'h23',hour:'2-digit',minute:'2-digit',timeZone:'America/Los_Angeles'});
    if(now!==minute && now==='19:00'){tab='';load();}
    minute=now;
  }
  new MutationObserver(()=>{if(visible()){tab='';load();}}).observe(el('facebook'),{attributes:true,attributeFilter:['hidden']});
  document.addEventListener('visibilitychange',()=>{if(visible() && !list.querySelector('textarea')) {tab='';load();} refresh();});
  setInterval(refresh,15000);
  el('weekAlarm').onclick=()=>{
    if(!data) return message('Refresh inventory before downloading the reminder.');
    const stamp=new Date().toISOString().replace(/[-:]/g,'').split('.')[0]+'Z';
    const day=data.first.replaceAll('-','');
    const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//WE-SELL//Dealer Studio//EN',
      'BEGIN:VTIMEZONE','TZID:America/Los_Angeles','BEGIN:DAYLIGHT','DTSTART:20070311T020000','TZOFFSETFROM:-0800','TZOFFSETTO:-0700','RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU','END:DAYLIGHT',
      'BEGIN:STANDARD','DTSTART:20071104T020000','TZOFFSETFROM:-0700','TZOFFSETTO:-0800','RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU','END:STANDARD','END:VTIMEZONE',
      'BEGIN:VEVENT','UID:dealer-market-week@gowesell.com','DTSTAMP:'+stamp,
      'DTSTART;TZID=America/Los_Angeles:'+day+'T190000','DURATION:PT15M','RRULE:FREQ=DAILY',
      'SUMMARY:WE-SELL Marketplace review','URL:https://www.gowesell.com/dealer?view=ai#marketplace',
      'BEGIN:VALARM','TRIGGER:PT0S','ACTION:DISPLAY','DESCRIPTION:Review your WE-SELL queue','END:VALARM','END:VEVENT','END:VCALENDAR',''];
    const a=node('a','');a.href=URL.createObjectURL(new Blob([lines.join('\r\n')],{type:'text/calendar'}));
    a.download='WE-SELL-7pm.ics';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    message('Open the downloaded calendar file and add the daily reminder once. It repeats even on empty days.');
  };
  if(location.hash==='#marketplace') document.querySelector('[data-go="facebook"]').click();
})();
