// Run the shipped CARS seller VIN script against a deterministic DOM and NHTSA mock.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const ids = {};
function element(id) {
  return ids[id] = {
    id, value: '', hidden: false, disabled: false, textContent: '',
    listeners: {},
    addEventListener(name, callback) { this.listeners[name] = callback; },
    setCustomValidity(value) { this.validationMessage = value; },
    reportValidity() { this.reported = true; },
    focus() { this.focused = true; }
  };
}
for (const id of [
  'sc-vin', 'sc-vin-decode', 'sc-vin-status', 'sc-vin-review', 'sc-vin-result',
  'sc-year', 'sc-make', 'sc-model', 'sc-trim', 'sc-vin-confirm', 'sc-vin-edit', 'sc-vin-again'
]) element(id);
const form = element('sell-car-form');
const firstVIN = '1HGCM82633A004352';
const secondVIN = '2HGCM82673A004350';
let delayed = false;
const context = {
  document: { getElementById: id => ids[id] || null },
  AbortController,
  setTimeout,
  clearTimeout,
  fetch: async (url, options) => {
    if (delayed) {
      return new Promise((resolve, reject) => {
        options.signal.addEventListener('abort', () => {
          const error = new Error('aborted'); error.name = 'AbortError'; reject(error);
        });
      });
    }
    const vin = decodeURIComponent(url.split('/').pop().split('?')[0]);
    assert.equal(options.credentials, 'omit');
    assert.equal(options.referrerPolicy, 'no-referrer');
    const second = vin === secondVIN;
    return {
      ok: true,
      json: async () => ({ Results: [{
        ErrorCode: '0', ModelYear: second ? '2023' : '2022',
        Make: second ? 'Toyota' : 'Honda', Model: second ? 'Camry' : 'Accord',
        Trim: second ? 'SE' : 'EX', BodyClass: 'Sedan'
      }] })
    };
  }
};
vm.runInNewContext(fs.readFileSync('static/cars-vin.js', 'utf8'), context);
const click = id => ids[id].listeners.click();
const input = id => ids[id].listeners.input();

async function run() {
  assert.equal(context.WESellVIN.isValid(firstVIN), true);
  assert.equal(context.WESellVIN.isValid('1HGCM82633A004353'), false);
  assert.equal(context.WESellVIN.isValid('1HGCM82633A00435I'), false);
  assert.equal(context.WESellVIN.isValid('1HGCM82633A00435Q'), false);
  console.log('PASS VIN format and check-digit validation');

  ids['sc-vin'].value = firstVIN;
  await click('sc-vin-decode');
  assert.equal(ids['sc-vin-review'].hidden, false);
  assert.match(ids['sc-vin-result'].textContent, /2022 · Honda · Accord · EX · Sedan/);
  await click('sc-vin-confirm');
  assert.deepEqual(['sc-year', 'sc-make', 'sc-model', 'sc-trim'].map(id => ids[id].value),
    ['2022', 'Honda', 'Accord', 'EX']);
  console.log('PASS decode, review and confirmation populate seller details');

  ids['sc-make'].value = 'My corrected make';
  ids['sc-vin'].value = secondVIN;
  input('sc-vin');
  assert.deepEqual(['sc-year', 'sc-make', 'sc-model', 'sc-trim'].map(id => ids[id].value),
    ['', 'My corrected make', '', '']);
  await click('sc-vin-decode');
  await click('sc-vin-edit');
  assert.deepEqual(['sc-year', 'sc-make', 'sc-model', 'sc-trim'].map(id => ids[id].value),
    ['2023', 'Toyota', 'Camry', 'SE']);
  await click('sc-vin-again');
  assert.deepEqual(['sc-year', 'sc-make', 'sc-model', 'sc-trim'].map(id => ids[id].value),
    ['', '', '', '']);
  assert.equal(ids['sc-vin'].value, '');
  assert.equal(ids['sc-vin-review'].hidden, true);
  console.log('PASS VIN changes and Scan again clear stale auto-filled values but preserve customer edits');

  delayed = true;
  ids['sc-vin'].value = firstVIN;
  const pending = click('sc-vin-decode');
  ids['sc-vin'].value = secondVIN;
  input('sc-vin');
  await pending;
  assert.equal(ids['sc-vin-review'].hidden, true);
  assert.equal(ids['sc-vin-result'].textContent, '');
  console.log('PASS stale NHTSA response is discarded after VIN changes');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
