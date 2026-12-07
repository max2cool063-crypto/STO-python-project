const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('templates/booking/station_list.html', 'utf8');
const scripts = [...template.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)]
  .filter(([, attributes]) => !attributes.includes('src='))
  .map(([, , source]) => source);

const samara = [53.2, 50.1];
const moscow = [55.7, 37.6];
const catalog = [
  {id: 1, lat: 53.20, lng: 50.10},
  {id: 2, lat: 53.21, lng: 50.11},
  {id: 3, lat: 53.22, lng: 50.12},
  {id: 4, lat: 53.23, lng: 50.13},
  {id: 5, lat: 55.70, lng: 37.60},
  {id: 6, lat: null, lng: null},
];

class Element extends EventTarget {
  hidden = false;
  setAttribute(name, value) { this[name] = value; }
}

async function openPage({stations = catalog, location = samara, sdk = true, api = true} = {}) {
  const cards = stations.map(({id}) => ({dataset: {stationId: String(id)}, hidden: false}));
  const fields = Object.fromEntries(Array.from(
    template.matchAll(/<[^<>]*\bid="([\w-]+)"[^<>]*>/g),
    ([tag, id]) => [id, Object.assign(new Element(), {hidden: /\bhidden\b/.test(tag)})],
  ));
  if (!stations.length) delete fields['station-show-more'];
  const window = new EventTarget();
  const mapEvents = new Map();
  let center = samara;
  let initialized;
  class StationMap {
    events = {add: (name, handler) => mapEvents.set(name, handler)};
    geoObjects = {add() {}};
    getBounds() {
      const [lat, lng] = center;
      return [[lat - 0.1, lng - 0.1], [lat + 0.1, lng + 0.1]];
    }
    setCenter(position) {
      center = position;
      mapEvents.get('boundschange')?.();
    }
  }
  const context = vm.createContext({
    window,
    document: {
      getElementById: id => fields[id] || null,
      querySelectorAll: () => cards,
    },
    fetch: async () => {
      if (!api) throw new Error('Station coordinates unavailable');
      return {ok: true, json: async () => stations.filter(station => station.lat !== null)};
    },
    ...(sdk && {ymaps: {
      ready: callback => { initialized = Promise.resolve().then(callback); },
      Map: StationMap,
      Placemark: class {},
      templateLayoutFactory: {createClass() {}},
      geolocation: {get: async () => {
        if (!location) throw new Error('Location unavailable');
        return {geoObjects: {position: location}};
      }},
    }}),
  });
  for (const source of scripts) vm.runInContext(source, context);
  window.dispatchEvent(new Event('load'));
  await initialized;
  return {
    visible: () => cards.filter(card => !card.hidden).map(card => Number(card.dataset.stationId)),
    toggle: fields['station-show-more'],
    status: fields['map-location-status'],
    panTo(position) { center = position; mapEvents.get('boundschange')?.(); },
  };
}

test('an empty map area leaves the entire station catalog visible', async () => {
  const page = await openPage({location: [60, 30]});
  assert.deepEqual(page.visible(), [1, 2, 3, 4, 5, 6]);
  assert.ok(page.toggle.hidden);
});

test('show all includes remote and unmapped stations and survives map movements', async () => {
  const page = await openPage();
  assert.deepEqual(page.visible(), [1, 2, 3]);
  assert.equal(page.toggle.hidden, false);
  page.toggle.dispatchEvent(new Event('click'));
  assert.deepEqual(page.visible(), [1, 2, 3, 4, 5, 6]);
  page.panTo(moscow);
  assert.deepEqual(page.visible(), [1, 2, 3, 4, 5, 6]);
  assert.equal(page.toggle.hidden, false);
  page.toggle.dispatchEvent(new Event('click'));
  assert.deepEqual(page.visible(), [5]);
  assert.equal(page.toggle.hidden, false, 'a single nearby station still allows access to the catalog');
});

test('server-rendered stations remain available without the map SDK or station API', async () => {
  for (const options of [{sdk: false}, {api: false}]) {
    const page = await openPage(options);
    assert.deepEqual(page.visible(), [1, 2, 3, 4, 5, 6]);
    assert.ok(page.toggle.hidden);
  }
});

test('a station without coordinates is still listed when it is the only station', async () => {
  const page = await openPage({stations: [catalog[5]]});
  assert.deepEqual(page.visible(), [6]);
  assert.ok(page.toggle.hidden);
});

test('when location is unavailable, the mapped station and the full catalog are accessible', async () => {
  const page = await openPage({stations: [catalog[4], catalog[5]], location: null});
  assert.deepEqual(page.visible(), [5]);
  assert.equal(page.toggle.hidden, false);
  page.toggle.dispatchEvent(new Event('click'));
  assert.deepEqual(page.visible(), [5, 6]);
});

test('an empty catalog initializes without showing the catalog toggle', async () => {
  const page = await openPage({stations: []});
  assert.deepEqual(page.visible(), []);
  assert.match(page.status.textContent, /станций пока нет/i);
});
