// The plotly chart, now the dashboard card's, must draw what the archived
// apexcharts chart draws. Both are exercised with their actual JavaScript,
// not a rewrite.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');

const read = name => fs.readFileSync(path.join(__dirname, '../examples', name), 'utf8');
const plotlyYaml = read('price-chart-plotly.yaml');
const apexYaml = read('price-chart-apexcharts.yaml');

// plotly-graph-card evaluates a filter's `fn` as one arrow function.
const plotly = [...plotlyYaml.matchAll(/      - fn: \|-\r?\n((?:          .*(?:\r?\n|$))+)/g)]
  .map(match => (0, eval)(`(${match[1]})`));
// apexcharts-card runs a data_generator as a function body over `entity`.
const apex = [...apexYaml.matchAll(/    data_generator: \|\r?\n((?:      .*\r?\n)+)/g)]
  .map(match => new Function('entity', match[1]));
const [plotlyCheap, plotlySpike, plotlyPublished, plotlyForecast, plotlyReference] = plotly;
const [apexCheap, apexSpike, , apexForecast, apexReference] = apex;

const pairs = result => result.xs.map((x, i) => [+x, result.ys[i]]);
// What a step line shows at time t: the last point at or before t. Plotly
// holds a point until the next one (shape hv), apexcharts draws each slot
// from its start to a point one millisecond before its end.
const stepAt = (points, t) => {
  let value;
  for (const [x, y] of points) if (x <= t) value = y;
  return t < points.at(-1)[0] ? value : undefined;
};
const slot = (start, end, value, extra = {}) => ({ start, end, value, ...extra });
const t = value => Date.parse(value);

const meta = {
  unit_of_measurement: 'EUR/kWh',
  raw_today: [
    slot('2026-12-08T10:00:00Z', '2026-12-08T10:15:00Z', 0.12),
    slot('2026-12-08T10:15:00Z', '2026-12-08T10:30:00Z', 0),
    slot('2026-12-08T10:45:00Z', '2026-12-08T11:00:00Z', -0.02),
  ],
  raw_tomorrow: [slot('2026-12-09T00:00:00Z', '2026-12-09T00:15:00Z', 0.2)],
  raw_forecast: [
    // the running slot, its official price late
    slot('2026-12-08T09:45:00Z', '2026-12-08T10:00:00Z', 0.11),
    slot('2026-12-09T00:15:00Z', '2026-12-09T00:30:00Z', 0.21, { spike_possible: true }),
    slot('2026-12-09T00:30:00Z', '2026-12-09T00:45:00Z', 0.22, { spike_possible: true }),
    slot('2026-12-09T01:00:00Z', '2026-12-09T01:15:00Z', null),
    slot('2026-12-09T02:00:00Z', '2026-12-09T02:15:00Z', 0.19, { spike_possible: true }),
  ],
  raw_forecast_reference: [
    slot('2026-12-08T10:00:00Z', '2026-12-08T10:15:00Z', 0.1, { final_value: 0.105 }),
    slot('2026-12-08T10:45:00Z', '2026-12-08T11:00:00Z', 0.01),
    slot('2026-12-09T02:00:00Z', '2026-12-09T02:15:00Z', 0.3),
  ],
  hours: [
    { start: '2026-12-08T12:00:00Z', end: '2026-12-08T13:00:00Z' },
    { start: '2026-12-08T13:00:00Z', end: '2026-12-08T14:00:00Z' },
    { start: '2026-12-09T03:00:00Z', end: '2026-12-09T04:00:00Z' },
  ],
};

test('the file holds the five drawn series, in the order of the apexcharts chart', () => {
  assert.equal(plotly.length, 5);
  assert.equal(apex.length, 5);
  plotly.forEach(fn => assert.equal(typeof fn, 'function'));
});

test('the bands are point for point the apexcharts ones', () => {
  for (const [fromPlotly, fromApex] of [[plotlyCheap, apexCheap], [plotlySpike, apexSpike]]) {
    const expected = fromApex({ attributes: meta });
    assert.ok(expected.length > 0);
    assert.deepEqual(pairs(fromPlotly({ meta })), expected);
  }
});

test('the forecast lines show what the apexcharts lines show, at every moment', () => {
  // the middle of every slot, and of every gap between them
  const all = [...meta.raw_today, ...meta.raw_tomorrow, ...meta.raw_forecast,
    ...meta.raw_forecast_reference];
  const times = all.flatMap(e => [(t(e.start) + t(e.end)) / 2, t(e.end) + 60000]);
  for (const [fromPlotly, fromApex] of [
    [plotlyForecast, apexForecast], [plotlyReference, apexReference],
  ]) {
    const expected = fromApex({ attributes: meta });
    const points = pairs(fromPlotly({ meta }));
    assert.ok(expected.length > 0);
    for (const time of times) {
      assert.equal(stepAt(points, time), stepAt(expected, time), new Date(time).toISOString());
    }
  }
});

test('a tooltip names the slot start, never a minute before the end', () => {
  for (const fn of [plotlyPublished, plotlyForecast, plotlyReference]) {
    pairs(fn({ meta })).forEach(([x]) => assert.equal(x % 60000, 0));
  }
});

test('the published line draws every slot to its end and leaves gaps open', () => {
  const points = pairs(plotlyPublished({ meta }));
  assert.deepEqual(points.slice(0, 5), [
    [t('2026-12-08T10:00:00Z'), 12], [t('2026-12-08T10:15:00Z'), 0],
    [t('2026-12-08T10:30:00Z'), 0], [t('2026-12-08T10:30:00Z'), null],
    [t('2026-12-08T10:45:00Z'), -2],
  ]);
  assert.deepEqual(points.at(-1), [t('2026-12-09T00:15:00Z'), 20]);
  // zero and negative prices are prices, not gaps
  assert.ok(points.some(([, y]) => y === -2));
  assert.ok(points.every((p, i) => i === 0 || p[0] >= points[i - 1][0]));
});

test('the late running slot does not stretch the forecast across the published day', () => {
  const points = pairs(plotlyForecast({ meta }));
  const gap = points.findIndex(([, y]) => y === null);
  assert.deepEqual(points.slice(0, 3), [
    [t('2026-12-08T09:45:00Z'), 11], [t('2026-12-08T10:00:00Z'), 11],
    [t('2026-12-08T10:00:00Z'), null],
  ]);
  assert.equal(gap, 2);
});

test('other currencies keep their unit; empty attributes draw nothing', () => {
  const dkk = { ...meta, unit_of_measurement: 'DKK/kWh' };
  assert.equal(plotlyPublished({ meta: dkk }).ys[0], 0.12);
  plotly.forEach(fn => {
    const empty = fn({ meta: {} });
    assert.deepEqual(empty.xs, []);
    assert.deepEqual(empty.ys, []);
  });
});

test('every series replaces the fetched history entirely', () => {
  plotly.forEach(fn => {
    const result = fn({ meta });
    assert.equal(result.xs.length, result.ys.length);
    assert.ok(result.xs.every(x => x instanceof Date));
    assert.deepEqual(result.states, []);
    assert.deepEqual(result.statistics, []);
  });
});

test('the window runs from midnight today to the end of the last price', () => {
  const read = field => {
    const block = plotlyYaml.match(new RegExp(`^${field}: >-\\r?\\n((?:  .*\\r?\\n)+)`, 'm'))[1]
      .split(/\r?\n/).map(line => line.trim()).filter(Boolean).join(' ');
    assert.ok(block.startsWith('$ex '));
    // as plotly-graph-card turns `$ex` into a function
    return (0, eval)(`(({ hass, vars }) => ${block.slice(3)})`);
  };
  const [hours, offset] = [read('hours_to_show'), read('time_offset')];
  const day = new Date(); day.setHours(0, 0, 0, 0);
  const at = h => new Date(day.getTime() + h * 3600000).toISOString();
  const shown = attributes => {
    const hass = { states: attributes
      ? { 'sensor.energy_price_forecast_eu_de_current_retail_price': { attributes } } : {} };
    // the card's own duration syntax: whole seconds
    assert.match(offset({ hass }), /^-?\d+s$/);
    const end = Date.now() + parseInt(offset({ hass }), 10) * 1000;
    assert.ok(Math.abs(end - hours({ hass }) * 3600000 - day.getTime()) <= 2000);
    return hours({ hass });
  };
  const slot = (from, to) => ({ start: at(from), end: at(to), value: 0.1 });
  assert.equal(shown({ raw_today: [slot(0, 24)], raw_forecast: [slot(24, 57)] }), 57);
  assert.equal(shown({ raw_today: [slot(0, 24)], raw_tomorrow: [slot(24, 48)],
    raw_forecast: [slot(48, 217)] }), 217);
  // never shorter than today, whatever is missing or broken
  assert.equal(shown({ raw_today: [slot(0, 12)], raw_forecast: [{ end: 'x' }] }), 24);
  assert.equal(shown({ raw_forecast: null }), 24);
  assert.equal(shown(null), 24);
});

test('the tooltip rounds like the axis: one decimal in cents, three otherwise', () => {
  const templates = [...plotlyYaml.matchAll(/    hovertemplate: >-\r?\n((?:      .*\r?\n)+)/g)]
    .map(m => m[1].split(/\r?\n/).map(l => l.trim()).filter(Boolean).join(' '));
  assert.equal(templates.length, 3);
  for (const block of templates) {
    const fn = (0, eval)(`(({ get, meta }) => ${block.slice(3)})`);
    const get = path => ({ '.name': 'Forecast', '.unit_of_measurement': 'X' })[path];
    assert.match(fn({ get, meta: { unit_of_measurement: 'EUR/kWh' } }), /%\{y:\.1f\} X/);
    assert.match(fn({ get, meta: { unit_of_measurement: 'DKK/kWh' } }), /%\{y:\.3f\} X/);
  }
});
