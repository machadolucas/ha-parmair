import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL(
  "../custom_components/parmair/frontend/parmair-card.js",
  import.meta.url,
), "utf8");
const elements = new Map();

const element = () => ({
  classList: { toggle() {} },
  style: { setProperty() {} },
  addEventListener() {},
  appendChild() {},
  querySelector: () => null,
});

runInNewContext(source, {
  HTMLElement: class {
    attachShadow() {
      return element();
    }

    dispatchEvent() {}
  },
  ResizeObserver: class {
    observe() {}

    disconnect() {}
  },
  CustomEvent: class {},
  customElements: { get: (name) => elements.get(name), define: (name, cls) => elements.set(name, cls) },
  document: { createElement: element },
  window: {},
  // A pending timer must not keep the test run alive.
  setTimeout: (...args) => setTimeout(...args).unref(),
  clearTimeout,
});

const Card = elements.get("parmair-card");

const unit = (id) => ({ id, identifiers: [["parmair", `entry_${id}`]] });
const entry = (entity_id, translation_key, device_id = "unit", platform = "parmair") =>
  ({ entity_id, translation_key, device_id, platform });
const byKey = (list, key) => Object.fromEntries(list.map((item) => [item[key], item]));

function makeHass({ entities, devices = [unit("unit")], states = {} }) {
  return {
    entities: byKey(entities, "entity_id"),
    devices: byKey(devices, "id"),
    states,
    callWS: () => assert.fail("the card asked the server for a registry"),
    callService: (...call) => {
      calls.push(call);
      return Promise.resolve();
    },
  };
}

let calls = [];

function makeCard(config = {}) {
  calls = [];
  const card = new Card();
  card.setConfig(config);
  return card;
}

const FAN = entry("fan.house", "fan");
const SPEED = entry("sensor.house_speed", "fan_speed_state");
const BOOST = entry("switch.house_boost", "boost");
const STATES = {
  "fan.house": { state: "on", attributes: {} },
  "sensor.house_speed": { state: "3", attributes: {} },
  "switch.house_boost": { state: "off", attributes: {} },
};
const html = (card) => card._card.innerHTML;
const tap = (card, dataset) =>
  card._onClick({ target: { closest: (selector) => (selector === "[data-action]" ? { dataset } : null) } });

test("finds the unit's entities in the page's own registry copy", () => {
  const card = makeCard();
  card.hass = makeHass({ entities: [FAN, SPEED, BOOST], states: STATES });

  assert.doesNotMatch(html(card), /Loading/);
  assert.match(html(card), /data-action="speed-step"/);
  tap(card, { action: "speed-step", dir: "1" });
  assert.equal(calls.length, 1);
  assert.equal(JSON.stringify(calls[0]), '["fan","set_percentage",{"entity_id":"fan.house","percentage":80}]');
});

test("follows a renamed entity with the next update", () => {
  const card = makeCard();
  card.hass = makeHass({ entities: [FAN, SPEED, BOOST], states: STATES });
  const renamed = entry("switch.ventilation_boost", "boost");
  card.hass = makeHass({
    entities: [FAN, SPEED, renamed],
    states: { ...STATES, "switch.ventilation_boost": { state: "on", attributes: {} } },
  });

  tap(card, { action: "toggle", switch: "boost" });
  assert.equal(JSON.stringify(calls[0]), '["switch","turn_off",{"entity_id":"switch.ventilation_boost"}]');
});

test("never drives another unit when the configured one is gone", () => {
  const card = makeCard({ device_id: "gone" });
  card.hass = makeHass({ entities: [FAN, SPEED, BOOST], states: STATES });

  assert.match(html(card), /configured Parmair device \(gone\) was not found/);
  assert.doesNotMatch(html(card), /data-action="speed-step"/);
});

test("picks the configured unit out of two", () => {
  const card = makeCard({ device_id: "second" });
  card.hass = makeHass({
    entities: [FAN, SPEED, entry("fan.second", "fan", "second"), entry("sensor.second", "fan_speed_state", "second")],
    devices: [unit("unit"), unit("second")],
    states: { ...STATES, "fan.second": { state: "on", attributes: {} }, "sensor.second": { state: "1", attributes: {} } },
  });

  tap(card, { action: "speed-step", dir: "1" });
  assert.equal(calls[0][2].entity_id, "fan.second");
});

test("ignores entities that other integrations attach to the unit", () => {
  const card = makeCard();
  card.hass = makeHass({
    entities: [FAN, SPEED, entry("fan.other", "fan", "unit", "other_integration")],
    states: STATES,
  });

  tap(card, { action: "speed-step", dir: "1" });
  assert.equal(calls[0][2].entity_id, "fan.house");
});

test("says so when there is no unit, and waits while the registries load", () => {
  const card = makeCard();
  const loading = makeHass({ entities: [], devices: [] });
  delete loading.entities;
  card.hass = loading;
  assert.match(html(card), /Loading/);

  card.hass = makeHass({ entities: [], devices: [] });
  assert.match(html(card), /No Parmair device found/);
});

test("looks through the registry only when it changed", () => {
  const card = makeCard();
  const hass = makeHass({ entities: [FAN, SPEED, BOOST], states: STATES });
  let scans = 0;
  hass.entities = new Proxy(hass.entities, {
    ownKeys: (target) => {
      scans += 1;
      return Reflect.ownKeys(target);
    },
  });
  card.hass = hass;
  assert.equal(scans, 1);
  card.hass = { ...hass, states: { ...STATES, "sensor.house_speed": { state: "4", attributes: {} } } };
  assert.equal(scans, 1);
});
