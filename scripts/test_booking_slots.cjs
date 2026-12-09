const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('templates/booking/book_station.html', 'utf8');
const plateScript = fs.readFileSync('booking/static/booking/js/client-plate.js', 'utf8');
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
  get childElementCount() { return this.children.length; }
  setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  }
  setRangeText(text, start, end) {
    this.value = this.value.slice(0, start) + text + this.value.slice(end);
    this.setSelectionRange(start + text.length, start + text.length);
  }
  replaceChildren(...children) { this.children = children; }
  add(child) { this.appendChild(child); }
  focus() {}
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
  car.options = ['CAR', 'TRUCK'].map((vehicleType, index) => ({
    value: String(index + 1), textContent: 'Машина ' + (index + 1),
    dataset: {vehicleType, plate: 'А123ВС77'},
  }));
  car.selectedIndex = 0;
  fields['car-mode'].value = 'existing';
  fields.date.value = firstDay;
  const requests = [];
  const context = vm.createContext({
    window: {}, URLSearchParams, AbortController, Event,
    Option: class {
      constructor(text, value) { this.textContent = text; this.value = String(value); }
    },
    document: {
      getElementById: id => fields[id],
      querySelectorAll: () => [],
      createElement: () => new Element(),
    },
    fetch(url) {
      return new Promise((resolve, reject) => {
        requests.push({
          path: new URL(url, 'https://example.test').pathname,
          query: new URL(url, 'https://example.test').searchParams,
          async reply(slots) {
            resolve({ok: true, json: async () => ({slots})});
            await flush();
          },
          async replyModels(models) {
            resolve({ok: true, json: async () => models});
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
    else if (attributes.includes('booking/js/client-plate.js')) vm.runInContext(plateScript, context);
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

test('typing or pasting a formatted plate preserves the full region and updates matches', () => {
  const {fields, car} = openBookingPage();
  car.options[0].dataset.plate = 'С845ТУ13';
  car.options[1].dataset.plate = 'С845ТУ136';
  fields['car-mode'].change('new');
  const plate = fields['new-plate'];
  const matches = () => fields['garage-match-list'].children.map(btn => btn.textContent);
  for (const char of ' c845тy 13') {
    plate.value += char;
    plate.setSelectionRange(plate.value.length, plate.value.length);
    plate.dispatchEvent(new Event('input'));
  }
  assert.equal(plate.value, 'С845ТУ13');
  assert.deepEqual(matches(), ['Машина 1']);
  plate.value += '6';
  plate.dispatchEvent(new Event('input'));
  assert.equal(plate.value, 'С845ТУ136');
  assert.deepEqual(matches(), ['Машина 2']);

  function paste(text, start, end) {
    plate.setSelectionRange(start, end);
    const event = new Event('paste', {cancelable: true});
    event.clipboardData = {getData: () => text};
    plate.dispatchEvent(event);
    assert.equal(event.defaultPrevented, true);
  }
  paste(' 13', 6, 9);
  assert.equal(plate.value, 'С845ТУ13');
  assert.deepEqual(matches(), ['Машина 1']);
  paste(' C845TY-136', 0, 8);
  assert.equal(plate.value, 'С845ТУ136');
  assert.deepEqual(matches(), ['Машина 2']);
  assert.equal(fields['car-mode'].value, 'new');
});

test('new car mode keeps all plate matches optional and uses the draft type for slots', async () => {
  const {fields, requests, car} = openBookingPage();
  await requests[0].reply([slot(firstDay)]);
  fields.slots.children[0].click();
  fields['car-mode'].change('new');
  assert.equal(fields['submit-btn'].disabled, true);
  assert.equal(car.disabled, true);
  assert.equal(fields['new-car-fields'].disabled, false);
  const plate = fields['new-plate'];
  plate.value = 'а123вс77';
  plate.dispatchEvent(new Event('input'));
  const candidates = fields['garage-match-list'].children;
  assert.deepEqual(candidates.map(btn => btn.textContent), ['Машина 1', 'Машина 2']);
  assert.equal(fields['car-mode'].value, 'new');

  fields['new-type'].change('TRUCK');
  assert.equal(requests[1].query.get('car_mode'), 'new');
  assert.equal(requests[1].query.get('vehicle_type'), 'TRUCK');
  assert.equal(requests[1].query.has('car'), false);
  await requests[1].reply([slot(firstDay, '11:00')]);
  assert.equal(fields.end.value, slot(firstDay, '11:00').end);
  assert.equal(fields['submit-btn'].disabled, false);

  candidates[1].click();
  assert.equal(fields['car-mode'].value, 'existing');
  assert.equal(fields['new-car-fields'].disabled, true);
  assert.equal(car.disabled, false);
  assert.equal(requests[2].query.get('car'), '2');
  assert.equal(requests[2].query.has('vehicle_type'), false);
});

test('a stale model list cannot overwrite the selected brand and a failed request can be retried', async () => {
  const {fields, requests} = openBookingPage();
  fields['car-mode'].change('new');
  fields['new-brand'].change('1');
  fields['new-brand'].change('2');
  assert.equal(requests[2].path, '/api/models/2/');
  await requests[2].fail();
  assert.equal(fields['retry-models'].hidden, false);
  fields['retry-models'].click();
  await requests[3].replyModels([{id: 17, name: 'Vesta'}]);
  await requests[1].replyModels([{id: 9, name: 'Corolla'}]);
  assert.deepEqual(fields['new-model'].children.map(option => option.textContent), ['Выберите модель', 'Vesta']);
  assert.equal(fields['retry-models'].hidden, true);
});
