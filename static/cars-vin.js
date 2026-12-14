(() => {
  'use strict';
  const vin = document.getElementById('sc-vin');
  const decodeButton = document.getElementById('sc-vin-decode');
  const status = document.getElementById('sc-vin-status');
  const review = document.getElementById('sc-vin-review');
  const result = document.getElementById('sc-vin-result');
  if (!vin || !decodeButton || !status || !review || !result) return;

  const form = document.getElementById('sell-car-form');
  const year = document.getElementById('sc-year');
  const make = document.getElementById('sc-make');
  const model = document.getElementById('sc-model');
  const trim = document.getElementById('sc-trim');
  let request = null;
  let generation = 0;
  let decoded = null;
  let applied = null;
  const check = new Map(Object.entries({
    A:1,B:2,C:3,D:4,E:5,F:6,G:7,H:8,J:1,K:2,L:3,M:4,N:5,P:7,R:9,
    S:2,T:3,U:4,V:5,W:6,X:7,Y:8,Z:9,
    0:0,1:1,2:2,3:3,4:4,5:5,6:6,7:7,8:8,9:9
  }));
  const weights=[8,7,6,5,4,3,2,10,0,9,8,7,6,5,4,3,2];
  function valid(value) {
    const text=value.trim().toUpperCase();
    if (!/^[A-HJ-NPR-Z0-9]{17}$/.test(text)) return false;
    if (!'12345'.includes(text[0])) return true;
    const remainder=[...text].reduce((sum,ch,i)=>sum+check.get(ch)*weights[i],0)%11;
    return text[8]===(remainder===10?'X':String(remainder));
  }
  globalThis.WESellVIN = Object.freeze({isValid: valid});
  function resetRequest() {
    generation++;
    request?.abort();
    request=null;
    decoded=null;
    review.hidden=true;
    result.textContent='';
    status.textContent='';
    decodeButton.disabled=false;
    vin.setCustomValidity('');
  }
  async function decode() {
    const value=vin.value.trim().toUpperCase();
    if (!valid(value)) {
      status.textContent='Enter a valid 17-character VIN. Check the ninth-character check digit for North American VINs.';
      vin.setCustomValidity('Enter a valid VIN.');
      vin.reportValidity();
      return;
    }
    resetRequest();
    const current=generation;
    const controller=new AbortController();
    request=controller;
    const timer=setTimeout(()=>controller.abort(),12000);
    status.textContent='Looking up vehicle information…';
    decodeButton.disabled=true;
    try {
      const endpoint='https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValuesExtended/'+encodeURIComponent(value)+'?format=json';
      const response=await fetch(endpoint,{credentials:'omit',referrerPolicy:'no-referrer',signal:controller.signal,headers:{Accept:'application/json'}});
      if (!response.ok) throw new Error('Vehicle lookup is temporarily unavailable.');
      const payload=await response.json();
      if (current!==generation || vin.value.trim().toUpperCase()!==value) return;
      const item=payload.Results?.[0];
      if (!item || (String(item.ErrorCode)!=='0' && String(item.ErrorCode).split(',').some(code=>code.trim()!=='0'))) {
        throw new Error('This VIN could not be decoded. Check it or enter the vehicle details manually.');
      }
      const details={
        year:String(item.ModelYear||'').trim(),
        make:String(item.Make||'').trim(),
        model:String(item.Model||'').trim(),
        trim:String(item.Trim||'').trim(),
        body:String(item.BodyClass||'').trim()
      };
      if (!details.year || !details.make || !details.model) {
        throw new Error('Vehicle information is unavailable for this VIN. You can enter the details manually.');
      }
      decoded={vin:value,...details};
      result.textContent=[details.year,details.make,details.model,details.trim,details.body].filter(Boolean).join(' · ');
      review.hidden=false;
      status.textContent='Review the decoded details before using them.';
    } catch (error) {
      if (current!==generation) return;
      if (error.name==='AbortError') status.textContent='The lookup timed out. Check your connection or enter vehicle details manually.';
      else if (error.name==='SyntaxError') status.textContent='Vehicle information could not be read. Try again or enter the details manually.';
      else status.textContent=error.message||'Vehicle lookup failed. Enter details manually.';
    } finally {
      clearTimeout(timer);
      if (current===generation) {
        request=null;
        decodeButton.disabled=false;
      }
    }
  }
  function populate() {
    if (!decoded || decoded.vin!==vin.value.trim().toUpperCase()) return;
    year.value=decoded.year;
    make.value=decoded.make;
    model.value=decoded.model;
    trim.value=decoded.trim;
    applied={...decoded};
  }
  function clearUnchangedAppliedDetails() {
    if (!applied) return;
    for (const key of ['year','make','model','trim']) {
      const field={year,make,model,trim}[key];
      if (field && field.value===applied[key]) field.value='';
    }
    applied=null;
  }
  function vinChanged() {
    const next=vin.value.trim().toUpperCase();
    if (applied && next!==applied.vin) clearUnchangedAppliedDetails();
    resetRequest();
  }
  decodeButton.addEventListener('click',decode);
  vin.addEventListener('input',vinChanged);
  document.getElementById('sc-vin-confirm').addEventListener('click',()=>{
    populate();review.hidden=true;
    status.textContent='Vehicle information added. Review the details and complete the seller form.';
    year.focus();
  });
  document.getElementById('sc-vin-edit').addEventListener('click',()=>{
    populate();review.hidden=true;
    status.textContent='Details copied into the form. Review or edit them before continuing.';
    year.focus();
  });
  document.getElementById('sc-vin-again').addEventListener('click',()=>{
    clearUnchangedAppliedDetails();
    resetRequest();vin.value='';vin.focus();
    status.textContent='Enter the VIN again to decode another vehicle.';
  });
  form?.addEventListener('submit',event=>{
    if (vin.value && !valid(vin.value)) {
      event.preventDefault();vin.setCustomValidity('Enter a valid VIN.');vin.reportValidity();
    } else {
      vin.setCustomValidity('');
    }
  });
})();
