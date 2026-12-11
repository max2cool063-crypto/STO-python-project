const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('booking/static/booking/js/call-verify.js', 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));

function page() {
  const form = new EventTarget();
  const path = '/accounts/call/verify/';
  // Browsers expose the buttons named "action" as form.action.
  form.action = [new EventTarget(), new EventTarget()];
  form.getAttribute = name => name === 'action' ? path : null;
  const checkButton = {};
  const checkAction = {remove() { this.removed = true; }};
  const restartButton = {}, message = {}, numbers = {};
  const document = new EventTarget();
  document.getElementById = id => ({
    'call-verification': form, 'check-call': checkButton, 'check-call-action': checkAction,
    'restart-call': restartButton,
    'call-status': message, 'call-destinations': numbers,
  })[id];
  const location = new URL(path, 'https://booking.example');
  const redirects = [];
  location.replace = url => redirects.push(url);
  const window = new EventTarget();
  window.location = location;
  const requests = [];
  window.fetch = (url, options) => new Promise(resolve => requests.push({
    url, options, reply(result) { resolve({json: async () => result}); },
  }));
  class FormData extends URLSearchParams {
    constructor(element) {
      assert.equal(element, form);
      super({csrfmiddlewaretoken: 'csrf-token', flow_id: 'first-flow'});
    }
  }
  let timerId = 0;
  const timers = new Map();
  vm.runInNewContext(source, {document, window, URL, FormData, fetch: window.fetch,
    setTimeout(callback) { timers.set(++timerId, callback); return timerId; },
    clearTimeout(id) { timers.delete(id); },
  });
  return {
    timers, requests, redirects, window, document, checkButton, checkAction, restartButton, message, numbers,
    tick() {
      assert.equal(timers.size, 1);
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      callback();
    },
    submit(button) {
      const event = new Event('submit', {cancelable: true});
      event.submitter = button;
      form.dispatchEvent(event);
      return event.defaultPrevented;
    },
  };
}

test('manual check sends the session form once and navigates when the server confirms', async () => {
  const p = page();
  assert.equal(p.submit(p.checkButton), true);
  p.submit(p.checkButton);
  p.window.dispatchEvent(new Event('focus'));
  assert.equal(p.requests.length, 1);
  assert.equal(p.timers.size, 0);
  const {url, options} = p.requests[0];
  assert.equal(url, p.window.location.pathname);
  assert.equal(options.method, 'POST');
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.headers.Accept, 'application/json');
  assert.deepEqual(Object.fromEntries(options.body), {
    csrfmiddlewaretoken: 'csrf-token', flow_id: 'first-flow', action: 'check',
  });
  p.requests[0].reply({status: 'confirmed', redirect_url: '/accounts/call/password/'});
  await flush();
  assert.deepEqual(p.redirects, ['https://booking.example/accounts/call/password/']);
  assert.equal(p.timers.size, 0);
});

test('polling pauses in the background and resumes on return from the dialler', async () => {
  const p = page();
  p.document.hidden = true;
  p.document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(p.timers.size, 0);
  p.document.hidden = false;
  p.document.dispatchEvent(new Event('visibilitychange'));
  p.tick();
  p.requests[0].reply({status: 'pending'});
  await flush();
  assert.match(p.message.textContent, /звонок/);
  assert.equal(p.timers.size, 1);
});

test('an expired check hides the old numbers and keeps the native restart form usable', async () => {
  const p = page();
  p.tick();
  p.requests[0].reply({status: 'expired'});
  await flush();
  assert.equal(p.checkAction.removed, true);
  assert.equal(p.numbers.hidden, true);
  assert.equal(p.timers.size, 0);
  assert.equal(p.restartButton.disabled, false);
  assert.equal(p.submit(p.restartButton), false);
});

test('a temporary provider failure or unusable redirect permits another status check', async () => {
  const p = page();
  for (const reply of [
    {status: 'unavailable'},
    {status: 'confirmed', redirect_url: 'https://elsewhere.example/'},
    {status: 'confirmed', redirect_url: p.window.location.href},
  ]) {
    p.tick();
    p.requests.at(-1).reply(reply);
    await flush();
    assert.equal(p.timers.size, 1);
    assert.equal(p.checkButton.disabled, false);
    assert.equal(p.redirects.length, 0);
  }
});
