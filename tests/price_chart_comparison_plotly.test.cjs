// The three-line plotly chart must draw what the archived three-line
// apexcharts chart draws. Both are exercised with their actual JavaScript.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const read = name => fs.readFileSync(path.join(__dirname, '../examples', name), 'utf8');
const plotlyYaml = read('price-chart-comparison-plotly.yaml');
const apexYaml = read('price-chart-comparison.yaml');

const plotly = [...plotlyYaml.matchAll(/      - fn: \|-\r?\n((?:          .*(?:\r?\n|$))+)/g)]
  .map(match => (0, eval)(`(${match[1]})`));
const apex = [...apexYaml.matchAll(/    data_generator: \|\r?\n((?:      .*\r?\n)+)/g)]
  .map(match => new Function('entity', match[1]));

const pairs = result => result.xs.map((x, i) => [+x, result.ys[i]]);
// What a step line shows at time t: the last point at or before t.
const stepAt = (points, t) => {
  let value;
  for (const [x, y] of points) if (x <= t) value = y;
  return t < points.at(-1)[0] ? value : undefined;
};
const slot = (start, end, value, extra = {}) => ({ start, end, value, ...extra });
const t = value => Date.parse(value);

// No unit: both charts draw the raw value, so they can be compared directly.
const meta = {
  raw_today: [
    slot('2026-12-08T10:00:00Z', '2026-12-08T10:15:00Z', 0.12),
    slot('2026-12-08T10:15:00Z', '2026-12-08T10:30:00Z', 0),
    slot('2026-12-08T10:45:00Z', '2026-12-08T11:00:00Z', -0.02),
  ],
  raw_tomorrow: [slot('2026-12-09T00:00:00Z', '2026-12-09T00:15:00Z', 0.2)],
  raw_forecast: [
    slot('2026-12-08T09:45:00Z', '2026-12-08T10:00:00Z', 0.11),
    slot('2026-12-09T00:15:00Z', '2026-12-09T00:30:00Z', 0.21),
    slot('2026-12-09T00:30:00Z', '2026-12-09T00:45:00Z', 0.22),
    slot('2026-12-09T01:00:00Z', '2026-12-09T01:15:00Z', null),
    slot('2026-12-09T02:00:00Z', '2026-12-09T02:15:00Z', 0.19),
  ],
  raw_forecast_reference: [
    slot('2026-12-08T10:00:00Z', '2026-12-08T10:15:00Z', 0.1, { final_value: 0.105 }),
    slot('2026-12-08T10:45:00Z', '2026-12-08T11:00:00Z', 0.01),
    slot('2026-12-09T02:00:00Z', '2026-12-09T02:15:00Z', 0.3),
  ],
};

test('the file holds the three lines of the apexcharts chart', () => {
  assert.equal(plotly.length, 3);
  assert.equal(apex.length, 3);
});

test('every line shows what the apexcharts line shows, at every moment', () => {
  const all = [...meta.raw_today, ...meta.raw_tomorrow, ...meta.raw_forecast,
    ...meta.raw_forecast_reference];
  const times = all.flatMap(e => [(t(e.start) + t(e.end)) / 2, t(e.end) + 60000]);
  plotly.forEach((fromPlotly, i) => {
    const expected = apex[i]({ attributes: meta });
    const points = pairs(fromPlotly({ meta }));
    assert.ok(expected.length > 0);
    for (const time of times) {
      assert.equal(stepAt(points, time), stepAt(expected, time), `${i} ${new Date(time).toISOString()}`);
    }
  });
});

test('euro markets in cents, every other unit as it is', () => {
  const eur = pairs(plotly[0]({ meta: { ...meta, unit_of_measurement: 'EUR/kWh' } }));
  const dkk = pairs(plotly[0]({ meta: { ...meta, unit_of_measurement: 'DKK/kWh' } }));
  assert.equal(eur[0][1], 12);
  assert.equal(dkk[0][1], 0.12);
});

test('a tooltip names the slot start; empty attributes draw nothing', () => {
  plotly.forEach(fn => {
    pairs(fn({ meta })).forEach(([x]) => assert.equal(x % 60000, 0));
    const empty = fn({ meta: {} });
    assert.deepEqual([empty.xs, empty.ys, empty.states, empty.statistics], [[], [], [], []]);
  });
});

test('the window runs from midnight today to midnight three days on', () => {
  const block = plotlyYaml.match(/time_offset: >-\r?\n((?:  .*\r?\n)+)/)[1]
    .split(/\r?\n/).map(line => line.trim()).filter(Boolean).join(' ');
  const offset = (0, eval)(`(({ hass, vars }) => ${block.slice(3)})`)({});
  assert.match(offset, /^\d+s$/);
  const end = new Date(); end.setHours(0, 0, 0, 0); end.setDate(end.getDate() + 3);
  assert.ok(Math.abs(Date.now() + parseInt(offset, 10) * 1000 - end.getTime()) <= 2000);
});
