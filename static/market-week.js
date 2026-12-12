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
  function draw() {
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
      card.append(row,receipt);list.append(card);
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
