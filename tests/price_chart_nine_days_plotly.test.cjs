// The nine-day chart of the new model, exercised with its actual JavaScript.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const yaml = fs.readFileSync(
  path.join(__dirname, '../examples/price-chart-nine-days-plotly.yaml'), 'utf8');
const [low, high, rough, published, forecast] =
  [...yaml.matchAll(/      - fn: \|-\r?\n((?:          .*(?:\r?\n|$))+)/g)]
    .map(match => (0, eval)(`(${match[1]})`));
const slot = (h, value, extra = {}) => ({
  start: new Date(Date.UTC(2026, 11, 22, h)).toISOString(),
  end: new Date(Date.UTC(2026, 11, 22, h + 1)).toISOString(), value, ...extra });
const meta = {
  unit_of_measurement: 'EUR/kWh',
  raw_today: [slot(10, 0.1)],
  raw_tomorrow: [],
  raw_forecast: [
    slot(11, 0.2, { value_low: 0.1, value_high: 0.4 }),
    slot(12, 0.3, { value_low: 0.2, value_high: 0.5 }),
  ],
  limited_from: new Date(Date.UTC(2026, 11, 22, 12)).toISOString(),
};
const near = (a, b) => a.length === b.length && a.every((x, i) => Math.abs(x - b[i]) < 1e-9);

test('the band has the same times at both ends and holds the forecast', () => {
  const [l, h, f] = [low, high, forecast].map(fn => fn({ meta }));
  assert.deepEqual(l.xs, h.xs);
  assert.deepEqual(l.xs, f.xs);
  assert.ok(near(l.ys, [10, 20, 20]));
  assert.ok(near(h.ys, [40, 50, 50]));
  assert.ok(near(f.ys, [20, 30, 30]));
});

test('the rough days are marked only where the zone has them', () => {
  assert.equal(+rough({ meta }).xs[0], Date.parse(meta.limited_from));
  assert.equal(rough({ meta: { ...meta, limited_from: null } }).xs.length, 0);
});

test('without a range the band stays empty and the lines remain', () => {
  const old = { ...meta, unit_of_measurement: 'NOK/kWh', raw_forecast: [slot(11, 0.2)] };
  assert.equal(low({ meta: old }).xs.length, 0);
  assert.equal(high({ meta: old }).xs.length, 0);
  assert.ok(near(forecast({ meta: old }).ys, [0.2, 0.2]));
  assert.ok(near(published({ meta: old }).ys, [0.1, 0.1]));
  assert.equal(forecast({ meta: {} }).xs.length, 0);
});
