const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('templates/booking/book_station.html', 'utf8');
const bookingScript = fs.readFileSync('booking/static/booking/js/booking.js', 'utf8');
const firstDay = '2026-12-14';
const nextDay = '2026-12-15';
const flush = () => new Promise(resolve => setImmediate(resolve));

class Element extends EventTarget {
  value = '';
  children = [];
  style = {};
  classList = {
    add() {}, remove() {}, toggle() {},
  };

  set innerHTML(value) { this.children = []; }
  appendChild(child) { this.children.push(child); }
  scrollIntoView() {}
  click() {
    this.onclick?.();
    this.dispatchEvent(new Event('click'));
  }
  change(value) {
    this.value = value;
    this.dispatchEvent(new Event('change'));
  }
}

function openBookingPage() {
  const fields = Object.fromEntries(
    Array.from(template.matchAll(/\bid="([\w-]+)"/g), ([, id]) => [id, new Element()])
  );
  const car = fields['car-select'];
  car.value = '1';
  car.options = ['CAR', 'TRUCK'].map(vehicleType => ({dataset: {vehicleType}}));
  car.selectedIndex = 0;
  fields.date.value = firstDay;
  const requests = [];
  const context = vm.createContext({
    window: {}, URLSearchParams, AbortController,
    document: {
      getElementById: id => fields[id],
      querySelectorAll: () => [],
      createElement: () => new Element(),
    },
    fetch(url) {
      return new Promise((resolve, reject) => {
        requests.push({
          query: new URL(url, 'https://example.test').searchParams,
          async reply(slots) {
            resolve({ok: true, json: async () => ({slots})});
            await flush();
          },
          async fail() {
            reject(new Error('offline'));
            await flush();
          },
        });
      });
    },
  });
  // Exercise the initial load and the page's change handlers in browser order.
  for (const [, attributes, body] of template.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)) {
    if (!attributes.includes('src=')) vm.runInContext(body.replaceAll('{{ station.id }}', '4'), context);
    else if (attributes.includes('booking/js/booking.js')) vm.runInContext(bookingScript, context);
  }
  assert.equal(requests.length, 1, 'opening the page requests the initial day once');
  return {fields, requests, car};
}

function slot(day, end = '10:30') {
  return {start: day + 'T10:00:00+04:00', end: day + 'T' + end + ':00+04:00'};
}

test('a late initial response cannot replace the day to be booked', async () => {
  const {fields, requests} = openBookingPage();
  fields.date.change(nextDay);
  assert.equal(requests[0].query.get('date'), firstDay);
  assert.equal(requests[1].query.get('date'), nextDay);
  await requests[1].reply([slot(nextDay)]);
  await requests[0].reply([slot(firstDay)]);

  fields.slots.children[0].click();
  assert.equal(fields.start.value, slot(nextDay).start);
  assert.equal(fields.end.value, slot(nextDay).end);
  assert.match(fields['slot-display'].textContent, /15 декабря/);
  assert.equal(fields['submit-btn'].disabled, false);
});

test('a late failure cannot hide the slots for the current day', async () => {
  const {fields, requests} = openBookingPage();
  fields.date.change(nextDay);
  await requests[1].reply([slot(nextDay)]);
  fields.slots.children[0].click();
  await requests[0].fail();
  assert.equal(fields.slots.children.length, 1);
  assert.equal(fields.start.value, slot(nextDay).start);
  assert.equal(fields['submit-btn'].disabled, false);
});

test('only the current vehicle determines whether the selected time still fits', async () => {
  const {fields, requests, car} = openBookingPage();
  await requests[0].reply([slot(firstDay)]);
  fields.slots.children[0].click();
  car.change('2');
  car.selectedIndex = 1;
  car.change('3');
  assert.equal(requests[2].query.get('car'), '3');
  assert.equal(fields['submit-btn'].disabled, true);
  await requests[2].reply([slot(firstDay, '11:00')]);
  await requests[1].reply([]);
  assert.equal(fields.start.value, slot(firstDay).start);
  assert.equal(fields.end.value, slot(firstDay, '11:00').end);
  assert.equal(fields['submit-btn'].disabled, false);

  car.change('4');
  await requests[3].reply([]);
  assert.equal(fields.start.value, '');
  assert.equal(fields.end.value, '');
  assert.equal(fields['submit-btn'].disabled, true);
});

test('clearing the date invalidates a pending request', async () => {
  const {fields, requests} = openBookingPage();
  fields.date.change('');
  await requests[0].reply([slot(firstDay)]);
  assert.equal(fields.slots.children.length, 0);
  assert.equal(fields.start.value, '');
  assert.equal(fields['submit-btn'].disabled, true);
});
