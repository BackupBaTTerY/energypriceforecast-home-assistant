// The bar charts of the next 24 hours, exercised with their actual JavaScript.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const HOUR = 3600000;
const load = name => {
  const yaml = fs.readFileSync(path.join(__dirname, '../examples', name), 'utf8');
  const fn = (0, eval)(`(${yaml.match(/      - fn: \|-\r?\n((?:          .*\r?\n)+)/)[1]})`);
  return { yaml, run: (meta, hass = {}) => { const vars = {}; return { ...fn({ meta, vars, hass }), vars }; } };
};
const co2 = load('co2-bars-24h-plotly.yaml');
const price = load('price-bars-24h-plotly.yaml');
const now = Math.floor(Date.now() / HOUR) * HOUR;
const slot = (from, value, minutes = 60) => ({
  start: new Date(from).toISOString(), end: new Date(from + minutes * 60000).toISOString(), value });
const hours = values => values.map((v, i) => slot(now + i * HOUR, v));

test('it starts with the running hour and ends after 24', () => {
  const raw = Array.from({ length: 60 }, (_, i) => slot(now + (i - 12) * HOUR, i));
  for (const chart of [co2, price]) {
    const { xs, ys } = chart.run({ raw_today: raw.slice(0, 20), raw_forecast: raw.slice(20) });
    assert.equal(xs.length, 24);
    assert.equal(ys.length, 24);
    assert.equal(+xs[0], now);
    assert.equal(+xs[23], now + 23 * HOUR);
  }
});

test('quarter-hours become the average of their hour, below zero too', () => {
  const quarters = [-0.01, -0.03, 0.01, -0.05].map((v, i) => slot(now + i * HOUR / 4, v, 15));
  const { ys } = price.run({ unit_of_measurement: 'EUR/kWh', raw_today: quarters });
  assert.equal(ys.length, 1);
  assert.ok(Math.abs(ys[0] + 2) < 1e-9);
  assert.ok(Math.abs(price.run({ unit_of_measurement: 'DKK/kWh', raw_today: quarters }).ys[0] + 0.02) < 1e-9);
});

test('the line marks the lowest three hours in a row, never across a gap', () => {
  const { vars } = co2.run({ raw_forecast: hours([90, 50, 80, 60, 61, 62, 99]) });
  assert.deepEqual(vars.line.map(Number), [now + 3 * HOUR, now + 6 * HOUR]);
  assert.match(vars.label, /^Cleanest 3 hours: \d\d:00–\d\d:00$/);
  const american = co2.run({ raw_forecast: hours([5, 4, 3]) }, { locale: { language: 'en-US' } });
  assert.doesNotMatch(american.vars.label, /[AP]M/);
  const gap = hours([90, 90, 90, 10, 10, 10, 10]);
  gap.splice(4, 1);
  assert.deepEqual(co2.run({ raw_forecast: gap }).vars.line.map(Number), [now + HOUR, now + 4 * HOUR]);
});

test('only forecast hours of the price are hatched', () => {
  const all = hours([0.1, 0.2, 0.3, 0.4]);
  const { vars } = price.run({ raw_today: all.slice(0, 2), raw_forecast: all.slice(2) });
  assert.deepEqual(vars.forecast, [false, false, true, true]);
});

test('colours go from low to high and follow the dark theme', () => {
  for (const [chart, light, dark] of [[co2, '#0E9F7A', '#34D399'], [price, '#1D4ED8', '#3B82F6']]) {
    const meta = { raw_forecast: hours([5, 1, 4, 2, 3, 6]) };
    const day = chart.run(meta).vars.colors;
    assert.equal(day[1], light);
    assert.equal(day.length, 6);
    assert.notEqual(day[5], day[1]);
    assert.equal(chart.run(meta, { themes: { darkMode: true } }).vars.colors[1], dark);
  }
});

test('many equal hours get the colour of their rank, not one too low', () => {
  const count = colors => colors.reduce((n, c) => ({ ...n, [c]: (n[c] ?? 0) + 1 }), {});
  for (const [chart, scale] of [
    [co2, ['#0E9F7A', '#7FD1B5', '#D9DDE3', '#A68A73', '#5B4636']],
    [price, ['#1D4ED8', '#7EA6F2', '#D9DDE3', '#F2A65A', '#D9580D']]]) {
    const colors = values => chart.run({ raw_forecast: hours(values) }).vars.colors;
    // Eight low hours, then the highest value for the rest of the day.
    const plateau = colors([87, 88, 88.5, 89, 89.5, 90, 90.5, 91, ...Array(14).fill(110.2), 109.6, 110.1]);
    assert.equal(plateau[0], scale[0]);
    assert.deepEqual([...new Set(plateau.slice(8))], [scale[3]]);
    assert.deepEqual(count(colors(Array(24).fill(50))), { [scale[2]]: 24 });
    // Without equal hours each colour gets a fifth.
    assert.deepEqual(Object.values(count(colors(Array.from({ length: 24 }, (_, i) => i)))), [5, 5, 4, 5, 5]);
    assert.equal(colors([7])[0], scale[2]);
    // However many hours share the highest or lowest value, it never looks like the opposite.
    for (let many = 1; many < 24; many++) {
      const top = colors([...Array(24 - many).fill(50), ...Array(many).fill(80)]).map(c => scale.indexOf(c));
      assert.ok(top[23] >= 2 && top[0] <= 2 && top[0] < top[23]);
    }
    // A higher value never gets a lower colour, below zero too.
    const mixed = Array.from({ length: 24 }, (_, i) => Math.round(Math.sin(i * 7.3) * 80) / 10 + 4);
    const steps = colors(mixed).map(c => scale.indexOf(c));
    const order = mixed.map((v, i) => [v, steps[i]]).sort((a, b) => a[0] - b[0]);
    order.forEach(([, s], i) => assert.ok(s >= 0 && (!i || s >= order[i - 1][1])));
  }
});

test('nothing breaks without data', () => {
  for (const chart of [co2, price]) {
    for (const meta of [{}, { raw_today: null, raw_forecast: [slot(now, null), { start: 'x' }] }]) {
      const { xs, ys, vars } = chart.run(meta);
      assert.deepEqual([xs, ys, vars.line, vars.colors], [[], [], [], []]);
    }
  }
});

test('the axis includes zero and the window opens at the running hour', () => {
  for (const { yaml } of [co2, price]) {
    assert.match(yaml, /rangemode: tozero/);
    const block = yaml.match(/time_offset: >-\r?\n((?:  .*\r?\n)+)/)[1].replace(/\s+/g, ' ').trim();
    const seconds = parseInt((0, eval)(block.slice(3)), 10);
    assert.ok(Math.abs(Date.now() + seconds * 1000 - 24 * HOUR - now) < 2000);
    assert.equal(yaml.match(/entity: sensor\.CHANGE_ME/g).length, 1);
  }
});
