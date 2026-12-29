# Dashboard and charts

A ready-to-paste dashboard, a price chart that marks the planned hours, and a
prompt that lets an AI assistant build a card for your own setup. Back to
the [README](../README.md).

## The easy way *(2.1.0)*

The integration fills in your own sensor names. You only copy and paste.

1. Install **Plotly Graph Card** 4.0 or newer from HACS.
2. Open **Settings > Tools > Actions** (**Developer Tools > Actions** in older
   versions of Home Assistant), choose *Get dashboard with my sensors* and
   click **Perform action**.
3. Copy the response with the copy symbol at its top right.
4. Open your dashboard, click the pencil, then **+** next to the view tabs.
   Open the three-dot menu, switch to the YAML editor, replace everything with
   what you copied and save.

Under *Sections* you choose what the dashboard contains: tick the parts you want
before you perform the action. *Charge or wait*, *Price, next 24 hours* and
*News* are extras and not ticked at the start. *News* needs the News sensor,
which is off by default: enable it on the device page first. You can drag the
sections into another order in Home Assistant afterwards.

Under *Template* you can also get a single card: the next 24 hours of price or
CO2 as bars, the nine-day chart, *Charge or wait* or *News*. Paste a card under
**Add card > Manual**.

The dashboard follows your settings: with or without retail pricing, with or
without a cheapest-hours plan, and as many days as your forecast has. If you
change one of these or rename a sensor, get it again.

The rest of this page is for building or changing cards by hand.

> **Which chart card?** The charts here use the community card
> [plotly-graph-card](https://github.com/dbuezas/lovelace-plotly-graph-card)
> (in HACS as *Plotly Graph Card*). Until December 2026 they used
> [apexcharts-card](https://github.com/RomRider/apexcharts-card). If your
> dashboard already runs on it, you can keep it - the apexcharts version stays
> [further down](#still-on-apexcharts-card).

Two sensors carry `raw_today` / `raw_tomorrow` attributes - a list of price
time slots, made for charting: the always-on price series sensor (day-ahead/spot
price) and, if you enabled retail pricing during setup, the current retail
price sensor (the all-in price, estimated or from your own formula). Both also
carry a third attribute,
`raw_forecast`: the entries beyond the published day-ahead window - the actual
ML/weather-based forecast, richer with a longer configured horizon.

**If you enabled retail pricing, chart the retail sensor.** The spot price is
not what you pay, so a chart built on it will disagree with your bill. The
shape of both sensors' attributes is identical, so the card below works for
either - just point it at the right entity.

### Ready-to-paste card

Install **Plotly Graph Card 4.0 or newer** through HACS first. The card is the
chart of the [dashboard view below](#a-dashboard-view-that-answers-what-to-do-now-1130) on
its own: today from midnight to the end of the forecast, with

- a **green line** for the published day-ahead prices,
- an **orange line** for the current forecast after them,
- a **dashed blue line** over the green one: the last forecast before each
  price was published,
- **blue bands** for the planned cheap hours,
- **red bands** for evenings where a price spike is possible - a warning,
  often a false alarm,

and a dotted line at the present moment.

The card uses the English entity IDs of a German market entry
(`sensor.energy_price_forecast_eu_de_...`). Look yours up under **Developer
Tools > States**, filter for `energypriceforecast`, and replace the prefix
everywhere (see
[Finding your entity IDs](../README.md#finding-your-entity-ids-first) - on a
German instance the retail sensor is likely `sensor..._aktueller_endkundenpreis`).
On a German instance, the
[German entity IDs](entities.md#entity-ids-on-a-german-instance) table gives
the German ID for every English one in the card. Two of them are easy to mix
up: the blue bands need *Next cheapest hour* (`_nachste_gunstige_stunde`),
the start of the hour plan - not *Cheapest window start*
(`_start_gunstigstes_fenster...`), which has no `hours` list and leaves the
bands empty.
**Without retail pricing**, replace `_current_retail_price` with
`_price_forecast_series` (German: `sensor..._preisreihe`), the sensor that
carries the exchange price slots. Add the card via
**Dashboard > Edit > Add card > Manual**.

```yaml
type: custom:plotly-graph
# From midnight to where the prices end, however far the forecast goes:
# the length of the window in hours, and the seconds left until its end.
hours_to_show: >-
  $ex { const a = hass.states['sensor.energy_price_forecast_eu_de_current_retail_price']?.attributes ?? {};
  const day = new Date(); day.setHours(0, 0, 0, 0);
  const end = Math.max(day.getTime() + 86400000, ...[...(a.raw_today ?? []),
  ...(a.raw_tomorrow ?? []), ...(a.raw_forecast ?? [])]
  .map(e => Date.parse(e.end)).filter(Number.isFinite));
  return (end - day) / 3600000; }
time_offset: >-
  $ex { const a = hass.states['sensor.energy_price_forecast_eu_de_current_retail_price']?.attributes ?? {};
  const day = new Date(); day.setHours(0, 0, 0, 0);
  const end = Math.max(day.getTime() + 86400000, ...[...(a.raw_today ?? []),
  ...(a.raw_tomorrow ?? []), ...(a.raw_forecast ?? [])]
  .map(e => Date.parse(e.end)).filter(Number.isFinite));
  return Math.round((end - Date.now()) / 1000) + 's'; }
# A chart to read, not to explore: neither the mouse wheel nor dragging
# zooms or moves it, since there is no button to put the view back.
config:
  displayModeBar: false
  scrollZoom: false
extended_touch_support:
  pinch_to_zoom: false
  double_tap_drag_to_zoom: false
layout:
  height: 340
  dragmode: false
  margin:
    r: 30
  xaxis:
    hoverformat: '%a %d %b %H:%M'
    fixedrange: true
  yaxis:
    fixedrange: true
  # The hidden 0..1 axis behind the price lines: the bands span its full height.
  yaxis2:
    overlaying: 'y'
    range: [0, 1]
    visible: false
    fixedrange: true
    showgrid: false
entities:
  - entity: sensor.energy_price_forecast_eu_de_next_cheapest_hour
    name: Cheapest hours
    yaxis: y2
    unit_of_measurement: ''
    hoverinfo: skip
    fill: tozeroy
    fillcolor: 'rgba(30, 136, 229, 0.15)'
    line:
      width: 0
      shape: hv
      color: '#1e88e5'
    filters:
      - fn: |-
          ({ meta }) => {
            const raw = (meta.hours ?? []).map(h => ({
              start: new Date(h.start).getTime(),
              end: new Date(h.end).getTime(),
            })).filter(h => Number.isFinite(h.start) && Number.isFinite(h.end))
              .sort((a, b) => a.start - b.start);
            const runs = [];
            for (const hour of raw) {
              const last = runs[runs.length - 1];
              if (last && hour.start <= last.end) last.end = Math.max(last.end, hour.end);
              else runs.push({ ...hour });
            }
            const points = runs.flatMap(run => [[run.start, 1], [run.end, 0]]);
            return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                     states: [], statistics: [] };
          }
  - entity: sensor.energy_price_forecast_eu_de_current_retail_price
    name: Price spike possible
    yaxis: y2
    unit_of_measurement: ''
    hoverinfo: skip
    fill: tozeroy
    fillcolor: 'rgba(229, 57, 53, 0.15)'
    line:
      width: 0
      shape: hv
      color: '#e53935'
    filters:
      - fn: |-
          ({ meta }) => {
            // Evenings the forecast marks as a possible price spike
            // (AT BE CZ DE DK1 DK2 FR NL, 1.18.0) - a warning, often a
            // false alarm; elsewhere this band simply stays empty.
            const raw = (meta.raw_forecast ?? [])
              .filter(e => e.spike_possible === true)
              .map(e => ({
                start: new Date(e.start).getTime(),
                end: new Date(e.end).getTime(),
              })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end))
              .sort((a, b) => a.start - b.start);
            const runs = [];
            for (const slot of raw) {
              const last = runs[runs.length - 1];
              if (last && slot.start <= last.end) last.end = Math.max(last.end, slot.end);
              else runs.push({ ...slot });
            }
            const points = runs.flatMap(run => [[run.start, 1], [run.end, 0]]);
            return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                     states: [], statistics: [] };
          }
  - entity: sensor.energy_price_forecast_eu_de_current_retail_price
    name: Published
    yaxis: 'y'
    # Euro markets read better in cents; everyone else keeps the market's
    # own unit, so the axis never claims the wrong currency.
    unit_of_measurement: >-
      $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
      (meta.unit_of_measurement ?? '')
    # One decimal in cents, three in a currency per kWh, as on the axis.
    hovertemplate: >-
      $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
      ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
      get('.unit_of_measurement') + '<extra></extra>'
    line:
      width: 2
      shape: hv
      color: '#43a047'
    filters:
      - fn: |-
          ({ meta }) => {
            const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
            const slots = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])]
              .map(e => ({ start: Date.parse(e.start), end: Date.parse(e.end), value: e.value }))
              .filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
                && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
              .sort((a, b) => a.start - b.start);
            // One point per slot start; plotly holds it as a step until the next
            // point. The run's real end closes it, and a missing slot stays a gap.
            const points = [];
            let previousEnd = null;
            let previousValue = null;
            for (const slot of slots) {
              if (previousEnd !== null && slot.start > previousEnd) {
                points.push([previousEnd, previousValue], [previousEnd, null]);
              }
              points.push([slot.start, slot.value * f]);
              previousEnd = Math.max(previousEnd ?? slot.end, slot.end);
              previousValue = slot.value * f;
            }
            if (previousEnd !== null) points.push([previousEnd, previousValue]);
            return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                     states: [], statistics: [] };
          }
  - entity: sensor.energy_price_forecast_eu_de_current_retail_price
    name: Forecast
    yaxis: 'y'
    unit_of_measurement: >-
      $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
      (meta.unit_of_measurement ?? '')
    hovertemplate: >-
      $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
      ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
      get('.unit_of_measurement') + '<extra></extra>'
    line:
      width: 2
      shape: hv
      color: '#fb8c00'
    filters:
      - fn: |-
          ({ meta }) => {
            const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
            const known = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])];
            // The last published slot joins the line onto the forecast that follows it.
            const join = known.reduce((last, e) =>
              !last || Date.parse(e.start) > Date.parse(last.start) ? e : last, null);
            const slots = [...(join ? [join] : []), ...(meta.raw_forecast ?? [])]
              .map(e => ({ start: Date.parse(e.start), end: Date.parse(e.end), value: e.value }))
              .filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
                && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
              .sort((a, b) => a.start - b.start);
            // A forecast can sit on both sides of the published prices - the running
            // hour, when its price is late. Break the line there: a step line would
            // otherwise hold the last value flat across the whole published day.
            const points = [];
            let previousEnd = null;
            let previousValue = null;
            for (const slot of slots) {
              if (previousEnd !== null && slot.start > previousEnd) {
                points.push([previousEnd, previousValue], [previousEnd, null]);
              }
              points.push([slot.start, slot.value * f]);
              previousEnd = Math.max(previousEnd ?? slot.end, slot.end);
              previousValue = slot.value * f;
            }
            if (previousEnd !== null) points.push([previousEnd, previousValue]);
            return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                     states: [], statistics: [] };
          }
  - entity: sensor.energy_price_forecast_eu_de_current_retail_price
    name: Forecast before publication
    yaxis: 'y'
    unit_of_measurement: >-
      $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
      (meta.unit_of_measurement ?? '')
    hovertemplate: >-
      $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
      ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
      get('.unit_of_measurement') + '<extra></extra>'
    line:
      width: 2
      shape: hv
      dash: dash
      color: '#1e88e5'
    filters:
      - fn: |-
          ({ meta }) => {
            const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
            const raw = meta.raw_forecast_reference ?? [];
            // Only where the price is already published: before that,
            // final_value follows every update and would lie on the forecast
            // line anyway.
            const known = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])];
            const knownEnd = known.reduce((m, e) => Math.max(m, Date.parse(e.end) || 0), 0);
            const slots = raw.filter(e => Date.parse(e.start) < knownEnd).map(e => ({
              start: Date.parse(e.start), end: Date.parse(e.end),
              value: e.final_value ?? e.value
            })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
              && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
              .sort((a, b) => a.start - b.start);
            const points = [];
            let previousEnd = null;
            let previousValue = null;
            for (const slot of slots) {
              if (previousEnd !== null && slot.start > previousEnd) {
                points.push([previousEnd, previousValue], [previousEnd, null]);
              }
              points.push([slot.start, slot.value * f]);
              previousEnd = slot.end;
              previousValue = slot.value * f;
            }
            if (previousEnd !== null) points.push([previousEnd, previousValue]);
            return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                     states: [], statistics: [] };
          }
  # The Now marker: a dotted line across the full height of the hidden axis.
  - entity: ''
    name: Now
    yaxis: y2
    showlegend: false
    hoverinfo: skip
    line:
      width: 1
      dash: dot
      color: '#9e9e9e'
    x: $ex [new Date(), new Date()]
    'y': [0, 1]
```

The known-price line includes the elapsed part of today on the left of the
Now marker; tomorrow follows as soon as its day-ahead prices are published.
Every line ends where its data ends: the card never stretches the last price
to the edge of the chart or fills a gap with a price that was never forecast.
Euro markets are drawn in cents; every other market keeps the unit of its
entity, so the chart never claims the wrong currency. Hovering shows the start
of the slot and its price. The chart neither zooms nor pans, so the mouse wheel
and a swipe scroll the page as usual.

The **dashed blue line** is the last forecast Home Assistant saved for each
slot before its official price arrived (`final_value`, or the first forecast
seen, `value`, where that is missing) - the same moment the published quality
figures measure. It is drawn only where the price is already published:
before that it would lie on the orange line anyway. The **orange line** is
the current forecast and may change. When official prices arrive, the orange
line is replaced by the **green day-ahead line** for those slots, while the
saved blue forecast remains for comparison. It is not a fixed-lead-time
quality measurement: a slot might first have been captured 48 or 120 hours
ahead, depending on your horizon and when HA was running.

Snapshots accumulate only after installing this improvement; an initially
empty blue line is normal. They stay visible throughout the target day, then
are pruned at market midnight. There is no multi-day historical archive here.
Retail snapshots contain the all-in value calculated when captured, not a
later recalculation. An API retail estimate is still an estimate, not your
supplier's billed rate. The chart ends where the prices end, so it grows by
itself with a longer horizon.
The chart never creates data beyond what your API access supplies.

Slots include their real end time, gaps remain gaps, and zero and negative
prices are valid. Official points are never copied into the forecast line.
The ready-to-paste YAML is also in
[examples/price-chart-plotly.yaml](../examples/price-chart-plotly.yaml).
A smaller version with only the three price lines, for three days and with
`sensor.CHANGE_ME` placeholders, is in
[examples/price-chart-comparison-plotly.yaml](../examples/price-chart-comparison-plotly.yaml).
The comparison idea was inspired by
[Frank Hamm's practical dashboard](https://derschreiben.de/strompreisprognosen-mit-energy-price-forecast-und-home-assistant/).

### Nine days with the range (new model) *(2.0.0)*

With the [new forecast model](../README.md#current-or-new-forecast-model-200)
and *All 9 days* as the horizon, this chart shows the whole forecast with the
range around it as a light band. Grey marks the last days in zones where they
are only a rough level. On the current model the chart works too, but without
the band and with five days at most.

Copy
[examples/price-chart-nine-days-plotly.yaml](../examples/price-chart-nine-days-plotly.yaml)
and replace `sensor.CHANGE_ME` with your price series or retail price sensor.

### The next 24 hours as bars: CO2 or price *(2.0.0)*

For a quick look before you start the dishwasher: one bar per hour, from the
running hour on, nothing from the past. The bars start at zero, and prices
below zero hang down. A line below the bars marks the best three hours in a
row, with the times above the chart; change `const RUN = 3` for a longer
programme. The CO2 card also helps on a fixed or day and night tariff.

- [examples/co2-bars-24h-plotly.yaml](../examples/co2-bars-24h-plotly.yaml):
  replace `sensor.CHANGE_ME` with your *CO2 forecast series* sensor
  (German: `sensor..._co2_prognosereihe`). CO2 is always a forecast.
- [examples/price-bars-24h-plotly.yaml](../examples/price-bars-24h-plotly.yaml):
  replace it with your price series or retail price sensor. Hatched bars are
  a forecast, with no published price yet.

The colours compare only the 24 hours shown. On a day with little change they
still differ, so look at the height of the bars too. Both cards work with the
current and the new forecast model.

### Charge or wait *(2.1.0)*

A small card for the [Charge or wait](../README.md#charge-or-wait-210) sensor:
the advice, the window, how certain it is and what waiting is expected to
save. It needs the new forecast model and no extra card from HACS.

Copy
[examples/charge-or-wait-card.yaml](../examples/charge-or-wait-card.yaml) and
replace `sensor.CHANGE_ME` with your *Charge or wait* sensor (German:
`sensor..._laden_oder_warten`). Set your language in the line below it, for
example `language = 'de'`; 20 are included. Without an energy in kWh under **Reconfigure** the card shows the saving per kWh.

### News *(2.1.0)*

A card for the [News](../README.md#news-1240) sensor: the newest note about the
forecast and the three before it, in the language of your Home Assistant. Enable
the sensor on the device page first, then copy
[examples/news-card.yaml](../examples/news-card.yaml) and replace
`sensor.CHANGE_ME` with it (German: `sensor..._neuigkeiten`).

### Showing the planned cheap hours in the chart

The card above already does this: its first entry, *Cheapest hours*, marks
the hours the plan actually picked, so you can see at a glance whether the
plan lines up with the price valleys. It reads the `hours` attribute of your
*Next cheapest hour* sensor (German: `sensor..._nachste_gunstige_stunde`);
point it at the *Next weekend cheapest hour* sensor to show the weekend plan
instead. That sensor only exists once a plan is set: **Settings > Devices &
services > Energy Price Forecast EU > Configure**, *Cheapest hours per block*
above 0. **Without a cheapest-hours plan**, delete that entry - it would stay
empty anyway.

The bands sit on a second, hidden axis (`yaxis2`, from 0 to 1), so each spans
the full height of the chart without distorting the price scale, and the entry
comes first so the bands lie behind the price lines. Back-to-back planned hours
are merged into one band; otherwise every boundary between two adjacent hours
would show as a dip. Each band is drawn from the hour's real start and end, so
it keeps its true width at any span, and a run of consecutive hours becomes one
wide band rather than several touching bars. The red spike bands work the same
way; outside the markets that get the spike hint (AT BE CZ DE DK1 DK2 FR NL)
they simply stay empty.

### Still on apexcharts-card?

<details>
<summary>The earlier charts for apexcharts-card (version 2)</summary>

These are the charts as they were before the switch, made for apexcharts-card
2.1.0 or newer. Version 3 of that card changed its default look, and the charts
here have not been tested with it. New charts are only added for the plotly
card above.

The dashboard's chart for apexcharts-card - the same five series - is in
[examples/price-chart-apexcharts.yaml](../examples/price-chart-apexcharts.yaml).
A smaller three-line chart follows. Replace all three `sensor.CHANGE_ME` lines
with your own entity:

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: Energy Price Forecast EU
graph_span: 3d
span:
  start: day
now:
  show: true
  label: Now
yaxis:
  - id: price
    decimals: 3
    apex_config:
      title:
        text: EUR/kWh
all_series_config:
  yaxis_id: price
  type: line
  curve: stepline
  extend_to: false
  stroke_width: 2
  float_precision: 4
  show:
    legend_value: false
series:
  # Replace ALL three placeholders with the SAME price or retail sensor.
  - entity: sensor.CHANGE_ME
    name: Known (day-ahead)
    color: "#43a047"
    data_generator: |
      const raw = [...(entity.attributes.raw_today ?? []),
                   ...(entity.attributes.raw_tomorrow ?? [])];
      const slots = raw.map(e => ({
        start: Date.parse(e.start), end: Date.parse(e.end), value: e.value
      })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
        && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
        .sort((a, b) => a.start - b.start);
      const points = [];
      let previousEnd = null;
      for (const slot of slots) {
        if (previousEnd !== null && slot.start > previousEnd) {
          points.push([previousEnd, null], [slot.start - 1, null]);
        }
        points.push([slot.start, slot.value], [slot.end - 1, slot.value]);
        previousEnd = slot.end;
      }
      return points;
  - entity: sensor.CHANGE_ME
    name: Current forecast
    color: "#fb8c00"
    data_generator: |
      const raw = entity.attributes.raw_forecast ?? [];
      const slots = raw.map(e => ({
        start: Date.parse(e.start), end: Date.parse(e.end), value: e.value
      })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
        && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
        .sort((a, b) => a.start - b.start);
      const points = [];
      let previousEnd = null;
      for (const slot of slots) {
        if (previousEnd !== null && slot.start > previousEnd) {
          points.push([previousEnd, null], [slot.start - 1, null]);
        }
        points.push([slot.start, slot.value], [slot.end - 1, slot.value]);
        previousEnd = slot.end;
      }
      return points;
  - entity: sensor.CHANGE_ME
    name: Saved forecast (first seen)
    color: "#1e88e5"
    stroke_dash: 5
    data_generator: |
      const raw = entity.attributes.raw_forecast_reference ?? [];
      const slots = raw.map(e => ({
        start: Date.parse(e.start), end: Date.parse(e.end),
        value: typeof e.final_value === 'number' ? e.final_value : e.value
      })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
        && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
        .sort((a, b) => a.start - b.start);
      const points = [];
      let previousEnd = null;
      for (const slot of slots) {
        if (previousEnd !== null && slot.start > previousEnd) {
          points.push([previousEnd, null], [slot.start - 1, null]);
        }
        points.push([slot.start, slot.value], [slot.end - 1, slot.value]);
        previousEnd = slot.end;
      }
      return points;
```

All series are `extend_to: false` on purpose: without it, apexcharts-card
stretches the last value to the edge of the graph, inventing prices that were
never forecast. For markets outside EUR, change the axis title to the sensor's
actual unit; for the full 120-hour horizon use `graph_span: 6d`. The YAML is
also in
[examples/price-chart-comparison.yaml](../examples/price-chart-comparison.yaml).

To mark the planned cheap hours, add this series as the **first** entry under
`series:` - apexcharts draws series in order, so listing it first keeps the
bands behind the price lines:

```yaml
  - entity: sensor.CHANGE_ME_cheapest_hours
    name: Planned hours
    yaxis_id: plan
    type: area
    curve: stepline
    color: "#1e88e5"
    opacity: 0.22
    stroke_width: 0
    extend_to: false
    show:
      legend_value: false
    data_generator: |
      const raw = (entity.attributes.hours ?? []).map(h => ({
        start: new Date(h.start).getTime(),
        end: new Date(h.end).getTime(),
      })).sort((a, b) => a.start - b.start);
      // Merge back-to-back hours into one band, otherwise every boundary
      // between two adjacent planned hours shows up as a zero-width dip.
      const runs = [];
      for (const hour of raw) {
        const last = runs[runs.length - 1];
        if (last && hour.start <= last.end) last.end = Math.max(last.end, hour.end);
        else runs.push({ ...hour });
      }
      return runs.flatMap(run => [[run.start, 1], [run.end, 0]]);
```

and this hidden axis under the existing `yaxis:` list - `max: 1` against a
plotted value of 1 makes each band span the full height of the chart:

```yaml
  - id: plan
    show: false
    min: 0
    max: 1
```

</details>

<a id="a-card-that-answers-what-to-do-now-1130"></a>

### A dashboard view that answers what to do now *(1.13.0)*

The chart above shows the prices; this one shows the decision. It is a whole
dashboard view - current price against today's average, today's range, the best
window, the cheapest-hours plan, the chart, the CO2 intensity of the next 24
hours with the greenest window, and underneath the three measured quality figures, so the numbers and the evidence for them sit on one screen.
It needs Plotly Graph Card for the chart; everything else is built in.

**The quickest way** is the action from [the top of this page](#the-easy-way-210):
it returns this view with your sensor names already in it.

**It is a view, not a card**, so *Add card > Manual* rejects it with
"Unknown type encountered: sections". Add it as a new view instead:

1. Open your dashboard and click the pencil to edit it.
2. Click **+** next to the view tabs to add a view.
3. In that dialog open the three-dot menu, switch to the YAML editor, replace
   everything in it with the YAML below and save.

Or paste it under `views:` in the dashboard's **Raw configuration editor**.
The same YAML is in [`examples/price-card.yaml`](../examples/price-card.yaml).

If you adapt it by hand:

- **The entity IDs.** They follow your Home Assistant language and your device
  name. The card uses the English ones of a German market entry
  (`sensor.energy_price_forecast_eu_de_...`). Look yours up under **Developer
  Tools > States**, filter for `energypriceforecast`, and replace the prefix
  everywhere. On a German instance the endings change too - see the
  [German entity IDs](entities.md#entity-ids-on-a-german-instance).
- **Without retail pricing**, replace `_current_retail_price` with
  `_price_forecast_series` everywhere, and in the window entities change
  `_average_retail_price` to `_average_price` and drop `_retail` at the end.
  The view then shows the exchange price throughout.
- **Without a cheapest-hours plan**, remove the "Cheapest hours" entry from the
  chart; the plan tile already says what to do and needs no change.
- **If CO2 does not interest you**, delete the section with the heading "CO2
  over the next 24 hours". The rest does not depend on it.

The tiles read the unit from the entity, so a market in DKK, NOK, SEK, CZK or
PLN shows its own currency instead of cents. The chart's left axis has no unit
label for the same reason - the caption under it names the price it draws.

One honest detail, repeated in the card's own caption: the chart draws the
retail price, while the measured figures below are computed on the exchange
price. The gap you see is therefore your tariff's version of the error the
numbers describe.

```yaml
# A whole dashboard VIEW, not a card: add it as a new view (YAML editor of the
# view) or under views: in the raw configuration editor - not via Add card.
# How, and which entity IDs to adapt: docs/dashboard.md
title: Price
path: price
icon: mdi:lightning-bolt-outline
type: sections
max_columns: 3
badges:
  - type: entity
    entity: binary_sensor.energy_price_forecast_eu_de_published_prices_missing
    name: Prices
    state_content: state
sections:
  - type: grid
    cards:
      - type: heading
        heading: Now
        heading_style: title
        icon: mdi:clock-outline
      - type: markdown
        content: >-
          {% set epf = 'sensor.energy_price_forecast_eu_de' %} {% set p = epf ~
          '_current_retail_price' %} {% macro money(x) %}{% set u =
          state_attr(p, 'unit_of_measurement') or '' %}{% if u[:3] == 'EUR'
          %}{{ '%.1f' | format(x | float(0) * 100) }} ct{% else %}{{ '%.3f' |
          format(x | float(0)) }} {{ u }}{% endif %}{% endmacro %} {% set v =
          state_attr(p, 'price_percent_to_average') %}

          <ha-icon icon="mdi:lightning-bolt"></ha-icon> **Electricity price
          now**

          {% set ns = namespace(warn=none) %}{% for e in
          device_entities(device_id(p)) %}{% if e.startswith('binary_sensor.')
          and state_attr(e, 'device_class') == 'problem' %}{% set ns.warn = e
          %}{% endif %}{% endfor %}{% set warn = ns.warn %}{% if warn and
          is_state(warn, 'on') %}<ha-alert alert-type="warning">Estimated
          price: no published price is available here for this
          hour.</ha-alert>{% elif warn %}{% set pu = state_attr(warn,
          'published_until') %}<ha-icon icon="mdi:check-decagram"
          style="color: var(--success-color)"></ha-icon> {% if pu is string
          %}{% set end = as_local(as_datetime(pu)) %}{% set last = end -
          timedelta(hours=2) %}{% set day = 'today' if last.date() <=
          now().date() else 'tomorrow' %}Official prices until {% if end.hour in
          (23, 0, 1) %}the end of **{{ day }}**{% else %}**{{
          end.strftime('%H:%M') }}** {{ day }}{% endif %}{% else %}Published
          prices in use{% endif %}{% endif %}

          {% if states(p) | is_number %}

          # {{ money(states(p)) }}

          {% if v is not none %}{% set d = (v - 100) | round | int %}{% if d <=
          -1 %}<ha-alert alert-type="success">{{ d | abs }}% below today's
          average</ha-alert>{% elif d >= 1 %}<ha-alert
          alert-type="warning">{{ d }}% above today's average</ha-alert>{% else
          %}<ha-alert alert-type="info">Right at today's average</ha-alert>{%
          endif %}{% endif %}

          {% set all = (state_attr(p, 'raw_today') or []) + (state_attr(p,
          'raw_tomorrow') or []) %}{% set ns = namespace(s=0, n=0) %}{% set t0
          = now() %}{% set t1 = now() + timedelta(hours=1) %}{% for e in all %}{%
          set st = as_datetime(e.start) %}{% if st is not none and st >= t0 and
          st < t1 and e.value is number %}{% set ns.s = ns.s + e.value %}{% set
          ns.n = ns.n + 1 %}{% endif %}{% endfor %}{% if ns.n %}Next hour
          averages **{{ money(ns.s / ns.n) }}**{% endif %}

          {% else %}

          # –

          <ha-alert alert-type="info">No price available right now</ha-alert>

          {% endif %}
      - type: markdown
        content: >-
          {% set s = 'sensor.energy_price_forecast_eu_de_combined_score_now' %}

          <ha-icon icon="mdi:scale-balance"></ha-icon> **How good is this
          moment**

          {% if states(s) | is_number %}

          ## {{ states(s) | round | int }} of 100

          on price and CO2 together, against the published hours ahead

          {% else %}

          Not available for this market.

          {% endif %}
  - type: grid
    cards:
      - type: heading
        heading: Today
        heading_style: title
        icon: mdi:calendar-today
      - type: grid
        columns: 2
        square: false
        cards:
          - type: markdown
            content: >-
              {% set b = 'sensor.energy_price_forecast_eu_de_current_price' %}
              {% macro money(x) %}{% set u = state_attr(b,
              'unit_of_measurement') or '' %}{% if u[:3] == 'EUR' %}{{ '%.1f' |
              format(x | float(0) * 100) }} ct{% else %}{{ '%.3f' | format(x |
              float(0)) }} {{ u }}{% endif %}{% endmacro %}

              Exchange price now

              ## {% if states(b) | is_number %}{{ money(states(b)) }}{% else %}–{%
              endif %}

              {% set p =
              'sensor.energy_price_forecast_eu_de_current_retail_price' %}{% if
              states(b) | is_number and states(p) | is_number and (states(p) |
              float - states(b) | float) > 0.0005 %}+ {{ money(states(p) | float
              - states(b) | float) }} grid fees and taxes = {{ money(states(p))
              }} now{% endif %}
          - type: markdown
            content: >-
              {% set p = 'sensor.energy_price_forecast_eu_de_current_retail_price'
              %} {% macro money(x) %}{% set u = state_attr(p,
              'unit_of_measurement') or '' %}{% if u[:3] == 'EUR' %}{{ '%.1f' |
              format(x | float(0) * 100) }} ct{% else %}{{ '%.3f' | format(x |
              float(0)) }} {{ u }}{% endif %}{% endmacro %}

              Today's average

              ## {% set a = state_attr(p, 'average') %}{% if a is not none %}{{
              money(a) }}{% else %}–{% endif %}
      - type: markdown
        content: >-
          {% set p = 'sensor.energy_price_forecast_eu_de_current_retail_price' %}
          {% macro money(x) %}{% set u = state_attr(p, 'unit_of_measurement') or
          '' %}{% if u[:3] == 'EUR' %}{{ '%.1f' | format(x | float(0) * 100) }}
          ct{% else %}{{ '%.3f' | format(x | float(0)) }} {{ u }}{% endif %}{%
          endmacro %}

          Today's range

          ## {% set lo = state_attr(p, 'min') %}{% set hi = state_attr(p, 'max')
          %}{% if lo is not none and hi is not none %}{{ money(lo) }} – {{
          money(hi) }}{% else %}–{% endif %}
  - type: grid
    cards:
      - type: heading
        heading: Plan
        heading_style: title
        icon: mdi:calendar-check
      - type: markdown
        content: >-
          {% set epf = 'sensor.energy_price_forecast_eu_de' %} {% set a = epf ~
          '_cheapest_window_average_retail_price' %} {% macro money(x) %}{% set
          u = state_attr(a, 'unit_of_measurement') or '' %}{% if u[:3] == 'EUR'
          %}{{ '%.1f' | format(x | float(0) * 100) }} ct{% else %}{{ '%.3f' |
          format(x | float(0)) }} {{ u }}{% endif %}{% endmacro %} {% set days =
          ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
          'Sunday'] %} {% macro day_word(t) %}{% set dd = (t.date() -
          now().date()).days %}{{ 'today' if dd == 0 else ('tomorrow' if dd == 1
          else ('the day after tomorrow' if dd == 2 else days[t.weekday()]))
          }}{% endmacro %} {% set s = states(epf ~
          '_cheapest_window_start_retail') %} {% set e = states(epf ~
          '_cheapest_window_end_retail') %}

          {% if as_datetime(s) is not none and as_datetime(e) is not none %}

          {% set sd = as_local(as_datetime(s)) %}{% set ed =
          as_local(as_datetime(e)) %}{% set h = (ed - sd).total_seconds() / 3600
          %}

          <ha-icon icon="mdi:clock-time-four-outline"></ha-icon> **Best {{ '%g' |
          format(h) }}-hour window**

          ## {{ sd.strftime('%H:%M') }} – {{ ed.strftime('%H:%M') }}

          {% if sd <= now() < ed %}running now{% else %}{{ day_word(sd) }}{%
          endif %}{% if states(a) | is_number %} · avg {{ money(states(a)) }}{%
          endif %}

          {% else %}

          <ha-icon icon="mdi:clock-time-four-outline"></ha-icon> **Best window**

          Calculated as soon as new prices arrive.

          {% endif %}
      - type: markdown
        content: >-
          {% set epf = 'sensor.energy_price_forecast_eu_de' %} {% set avg = epf ~
          '_cheapest_hours_average_price' %} {% macro money(x) %}{% set u =
          state_attr(avg, 'unit_of_measurement') or '' %}{% if u[:3] == 'EUR'
          %}{{ '%.1f' | format(x | float(0) * 100) }} ct{% else %}{{ '%.3f' |
          format(x | float(0)) }} {{ u }}{% endif %}{% endmacro %} {% set days =
          ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
          'Sunday'] %} {% macro day_word(t) %}{% set dd = (t.date() -
          now().date()).days %}{{ 'today' if dd == 0 else ('tomorrow' if dd == 1
          else ('the day after tomorrow' if dd == 2 else days[t.weekday()]))
          }}{% endmacro %} {% set nx_e = epf ~ '_next_cheapest_hour' %} {% set n
          = (state_attr(nx_e, 'hours') or []) | count %} {% set sp = states(epf ~
          '_cheapest_hours_saving') %} {% set active =
          is_state('binary_sensor.energy_price_forecast_eu_de_cheapest_hours_active',
          'on') %} {% set nx = as_datetime(states(nx_e)) %}

          {% if n %}

          <ha-icon icon="mdi:format-list-checks"></ha-icon> **The {{ n }}
          cheapest hours**

          ## {% if sp | is_number %}{{ '%.1f' | format(sp | float) }}% cheaper{%
          else %}–{% endif %}

          {% if active %}active now{% elif nx is not none %}{% set m =
          ((as_local(nx) - now()).total_seconds() / 60) | round | int %}{% if m <
          60 %}next one in {{ m }} minutes{% else %}next one {{
          day_word(as_local(nx)) }} at {{ as_local(nx).strftime('%H:%M') }}{%
          endif %}{% else %}none planned{% endif %}{% if states(avg) | is_number
          %} · avg {{ money(states(avg)) }}{% endif %}

          {% else %}

          <ha-icon icon="mdi:format-list-checks"></ha-icon> **Cheapest hours
          plan**

          Set a number of cheapest hours when you configure the integration.

          {% endif %}
  - type: grid
    column_span: 3
    cards:
      - type: heading
        heading: Price over the coming days
        heading_style: title
        icon: mdi:chart-line
      - type: custom:plotly-graph
        # From midnight to where the prices end, however far the forecast goes:
        # the length of the window in hours, and the seconds left until its end.
        hours_to_show: >-
          $ex { const a = hass.states['sensor.energy_price_forecast_eu_de_current_retail_price']?.attributes ?? {};
          const day = new Date(); day.setHours(0, 0, 0, 0);
          const end = Math.max(day.getTime() + 86400000, ...[...(a.raw_today ?? []),
          ...(a.raw_tomorrow ?? []), ...(a.raw_forecast ?? [])]
          .map(e => Date.parse(e.end)).filter(Number.isFinite));
          return (end - day) / 3600000; }
        time_offset: >-
          $ex { const a = hass.states['sensor.energy_price_forecast_eu_de_current_retail_price']?.attributes ?? {};
          const day = new Date(); day.setHours(0, 0, 0, 0);
          const end = Math.max(day.getTime() + 86400000, ...[...(a.raw_today ?? []),
          ...(a.raw_tomorrow ?? []), ...(a.raw_forecast ?? [])]
          .map(e => Date.parse(e.end)).filter(Number.isFinite));
          return Math.round((end - Date.now()) / 1000) + 's'; }
        # A chart to read, not to explore: neither the mouse wheel nor dragging
        # zooms or moves it, since there is no button to put the view back.
        config:
          displayModeBar: false
          scrollZoom: false
        extended_touch_support:
          pinch_to_zoom: false
          double_tap_drag_to_zoom: false
        layout:
          height: 340
          dragmode: false
          margin:
            r: 30
          xaxis:
            hoverformat: '%a %d %b %H:%M'
            fixedrange: true
          yaxis:
            fixedrange: true
          # The hidden 0..1 axis behind the price lines: the bands span its full height.
          yaxis2:
            overlaying: 'y'
            range: [0, 1]
            visible: false
            fixedrange: true
            showgrid: false
        entities:
          - entity: sensor.energy_price_forecast_eu_de_next_cheapest_hour
            name: Cheapest hours
            yaxis: y2
            unit_of_measurement: ''
            hoverinfo: skip
            fill: tozeroy
            fillcolor: 'rgba(30, 136, 229, 0.15)'
            line:
              width: 0
              shape: hv
              color: '#1e88e5'
            filters:
              - fn: |-
                  ({ meta }) => {
                    const raw = (meta.hours ?? []).map(h => ({
                      start: new Date(h.start).getTime(),
                      end: new Date(h.end).getTime(),
                    })).filter(h => Number.isFinite(h.start) && Number.isFinite(h.end))
                      .sort((a, b) => a.start - b.start);
                    const runs = [];
                    for (const hour of raw) {
                      const last = runs[runs.length - 1];
                      if (last && hour.start <= last.end) last.end = Math.max(last.end, hour.end);
                      else runs.push({ ...hour });
                    }
                    const points = runs.flatMap(run => [[run.start, 1], [run.end, 0]]);
                    return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                             states: [], statistics: [] };
                  }
          - entity: sensor.energy_price_forecast_eu_de_current_retail_price
            name: Price spike possible
            yaxis: y2
            unit_of_measurement: ''
            hoverinfo: skip
            fill: tozeroy
            fillcolor: 'rgba(229, 57, 53, 0.15)'
            line:
              width: 0
              shape: hv
              color: '#e53935'
            filters:
              - fn: |-
                  ({ meta }) => {
                    // Evenings the forecast marks as a possible price spike
                    // (AT BE CZ DE DK1 DK2 FR NL, 1.18.0) - a warning, often a
                    // false alarm; elsewhere this band simply stays empty.
                    const raw = (meta.raw_forecast ?? [])
                      .filter(e => e.spike_possible === true)
                      .map(e => ({
                        start: new Date(e.start).getTime(),
                        end: new Date(e.end).getTime(),
                      })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end))
                      .sort((a, b) => a.start - b.start);
                    const runs = [];
                    for (const slot of raw) {
                      const last = runs[runs.length - 1];
                      if (last && slot.start <= last.end) last.end = Math.max(last.end, slot.end);
                      else runs.push({ ...slot });
                    }
                    const points = runs.flatMap(run => [[run.start, 1], [run.end, 0]]);
                    return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                             states: [], statistics: [] };
                  }
          - entity: sensor.energy_price_forecast_eu_de_current_retail_price
            name: Published
            yaxis: 'y'
            # Euro markets read better in cents; everyone else keeps the market's
            # own unit, so the axis never claims the wrong currency.
            unit_of_measurement: >-
              $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
              (meta.unit_of_measurement ?? '')
            # One decimal in cents, three in a currency per kWh, as on the axis.
            hovertemplate: >-
              $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
              ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
              get('.unit_of_measurement') + '<extra></extra>'
            line:
              width: 2
              shape: hv
              color: '#43a047'
            filters:
              - fn: |-
                  ({ meta }) => {
                    const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
                    const slots = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])]
                      .map(e => ({ start: Date.parse(e.start), end: Date.parse(e.end), value: e.value }))
                      .filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
                        && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
                      .sort((a, b) => a.start - b.start);
                    // One point per slot start; plotly holds it as a step until the next
                    // point. The run's real end closes it, and a missing slot stays a gap.
                    const points = [];
                    let previousEnd = null;
                    let previousValue = null;
                    for (const slot of slots) {
                      if (previousEnd !== null && slot.start > previousEnd) {
                        points.push([previousEnd, previousValue], [previousEnd, null]);
                      }
                      points.push([slot.start, slot.value * f]);
                      previousEnd = Math.max(previousEnd ?? slot.end, slot.end);
                      previousValue = slot.value * f;
                    }
                    if (previousEnd !== null) points.push([previousEnd, previousValue]);
                    return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                             states: [], statistics: [] };
                  }
          - entity: sensor.energy_price_forecast_eu_de_current_retail_price
            name: Forecast
            yaxis: 'y'
            unit_of_measurement: >-
              $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
              (meta.unit_of_measurement ?? '')
            hovertemplate: >-
              $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
              ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
              get('.unit_of_measurement') + '<extra></extra>'
            line:
              width: 2
              shape: hv
              color: '#fb8c00'
            filters:
              - fn: |-
                  ({ meta }) => {
                    const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
                    const known = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])];
                    // The last published slot joins the line onto the forecast that follows it.
                    const join = known.reduce((last, e) =>
                      !last || Date.parse(e.start) > Date.parse(last.start) ? e : last, null);
                    const slots = [...(join ? [join] : []), ...(meta.raw_forecast ?? [])]
                      .map(e => ({ start: Date.parse(e.start), end: Date.parse(e.end), value: e.value }))
                      .filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
                        && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
                      .sort((a, b) => a.start - b.start);
                    // A forecast can sit on both sides of the published prices - the running
                    // hour, when its price is late. Break the line there: a step line would
                    // otherwise hold the last value flat across the whole published day.
                    const points = [];
                    let previousEnd = null;
                    let previousValue = null;
                    for (const slot of slots) {
                      if (previousEnd !== null && slot.start > previousEnd) {
                        points.push([previousEnd, previousValue], [previousEnd, null]);
                      }
                      points.push([slot.start, slot.value * f]);
                      previousEnd = Math.max(previousEnd ?? slot.end, slot.end);
                      previousValue = slot.value * f;
                    }
                    if (previousEnd !== null) points.push([previousEnd, previousValue]);
                    return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                             states: [], statistics: [] };
                  }
          - entity: sensor.energy_price_forecast_eu_de_current_retail_price
            name: Forecast before publication
            yaxis: 'y'
            unit_of_measurement: >-
              $ex (meta.unit_of_measurement ?? '').startsWith('EUR') ? 'ct/kWh' :
              (meta.unit_of_measurement ?? '')
            hovertemplate: >-
              $ex '<b>' + get('.name') + '</b><br><i>%{x}</i><br>%{y:.' +
              ((meta.unit_of_measurement ?? '').startsWith('EUR') ? 1 : 3) + 'f} ' +
              get('.unit_of_measurement') + '<extra></extra>'
            line:
              width: 2
              shape: hv
              dash: dash
              color: '#1e88e5'
            filters:
              - fn: |-
                  ({ meta }) => {
                    const f = (meta.unit_of_measurement ?? '').startsWith('EUR') ? 100 : 1;
                    const raw = meta.raw_forecast_reference ?? [];
                    // Only where the price is already published: before that,
                    // final_value follows every update and would lie on the forecast
                    // line anyway.
                    const known = [...(meta.raw_today ?? []), ...(meta.raw_tomorrow ?? [])];
                    const knownEnd = known.reduce((m, e) => Math.max(m, Date.parse(e.end) || 0), 0);
                    const slots = raw.filter(e => Date.parse(e.start) < knownEnd).map(e => ({
                      start: Date.parse(e.start), end: Date.parse(e.end),
                      value: e.final_value ?? e.value
                    })).filter(e => Number.isFinite(e.start) && Number.isFinite(e.end)
                      && e.end > e.start && typeof e.value === 'number' && Number.isFinite(e.value))
                      .sort((a, b) => a.start - b.start);
                    const points = [];
                    let previousEnd = null;
                    let previousValue = null;
                    for (const slot of slots) {
                      if (previousEnd !== null && slot.start > previousEnd) {
                        points.push([previousEnd, previousValue], [previousEnd, null]);
                      }
                      points.push([slot.start, slot.value * f]);
                      previousEnd = slot.end;
                      previousValue = slot.value * f;
                    }
                    if (previousEnd !== null) points.push([previousEnd, previousValue]);
                    return { xs: points.map(p => new Date(p[0])), ys: points.map(p => p[1]),
                             states: [], statistics: [] };
                  }
          # The Now marker: a dotted line across the full height of the hidden axis.
          - entity: ''
            name: Now
            yaxis: y2
            showlegend: false
            hoverinfo: skip
            line:
              width: 1
              dash: dot
              color: '#9e9e9e'
            x: $ex [new Date(), new Date()]
            'y': [0, 1]
        grid_options:
          columns: full
      - type: markdown
        text_only: true
        content: >-
          <sub>Retail price per slot. Green: the published day-ahead prices;
          orange: the forecast for the days after. Dashed blue over the green
          line: the last forecast before the price was published. Blue bands:
          the planned cheap hours; red bands: evenings where a price spike is
          possible - a warning, often a false alarm. The figures below
          measure the forecast gap on the exchange price, so your tariff
          scales it.</sub>
        grid_options:
          columns: full
  - type: grid
    column_span: 3
    cards:
      - type: heading
        heading: CO2 over the next 24 hours
        heading_style: title
        icon: mdi:molecule-co2
      - type: grid
        columns: 2
        square: false
        cards:
          - type: markdown
            content: >-
              {% set c = 'sensor.energy_price_forecast_eu_de_current_co2_intensity'
              %} {% set f = 'sensor.energy_price_forecast_eu_de_co2_forecast_series'
              %}

              <ha-icon icon="mdi:molecule-co2"></ha-icon> **CO2 now**

              ## {% if states(c) | is_number %}{{ states(c) | round | int }} g/kWh{%
              else %}–{% endif %}

              {% set ns = namespace(s=0, n=0) %}{% for e in (state_attr(f,
              'raw_today') or []) + (state_attr(f, 'raw_tomorrow') or []) +
              (state_attr(f, 'raw_forecast') or []) %}{% set st =
              as_datetime(e.start) %}{% if st is not none and e.value is number and
              now() - timedelta(hours=1) < st < now() + timedelta(hours=23) %}{%
              set ns.s = ns.s + e.value %}{% set ns.n = ns.n + 1 %}{% endif %}{%
              endfor %}{% if ns.n and ns.s > 0 and states(c) | is_number %}{% set d
              = ((states(c) | float) / (ns.s / ns.n) * 100 - 100) | round | int
              %}{% if d < 0 %}{{ -d }}% below the average of the next 24 hours{%
              elif d > 0 %}{{ d }}% above the average of the next 24 hours{% else
              %}as usual over the next 24 hours{% endif %}{% endif %}
          - type: markdown
            content: >-
              {% set epf = 'sensor.energy_price_forecast_eu_de' %} {% set a = epf ~
              '_greenest_window_average_co2' %} {% set days = ['Monday', 'Tuesday',
              'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'] %} {% macro
              day_word(t) %}{% set dd = (t.date() - now().date()).days %}{{ 'today'
              if dd == 0 else ('tomorrow' if dd == 1 else ('the day after tomorrow'
              if dd == 2 else days[t.weekday()])) }}{% endmacro %} {% set s =
              states(epf ~ '_greenest_window_start') %} {% set e = states(epf ~
              '_greenest_window_end') %}

              {% if as_datetime(s) is not none and as_datetime(e) is not none %}

              {% set sd = as_local(as_datetime(s)) %}{% set ed =
              as_local(as_datetime(e)) %}{% set h = (ed - sd).total_seconds() / 3600
              %}

              <ha-icon icon="mdi:leaf"></ha-icon> **Greenest {{ '%g' | format(h)
              }}-hour window**

              ## {{ sd.strftime('%H:%M') }} – {{ ed.strftime('%H:%M') }}

              {% if sd <= now() < ed %}running now{% else %}{{ day_word(sd) }}{%
              endif %}{% if states(a) | is_number %} · avg {{ states(a) | round |
              int }} g/kWh{% endif %}

              {% else %}

              <ha-icon icon="mdi:leaf"></ha-icon> **Greenest window**

              Calculated as soon as a new forecast arrives.

              {% endif %}
        grid_options:
          columns: full
      - type: custom:plotly-graph
        # The same card as examples/co2-bars-24h-plotly.yaml, without its title.
        hours_to_show: 24h
        # The window starts with the running hour, not with the past.
        time_offset: >-
          $ex Math.round((Math.floor(Date.now() / 3600000) * 3600000 + 86400000 -
          Date.now()) / 1000) + 's'
        # Seconds. Moves the window on even while the value stays the same for hours.
        refresh_interval: 300
        config:
          displayModeBar: false
          scrollZoom: false
        extended_touch_support:
          pinch_to_zoom: false
          double_tap_drag_to_zoom: false
        layout:
          height: 260
          dragmode: false
          # Tapping anywhere above or below a bar shows its value.
          hovermode: x
          margin:
            r: 20
          xaxis:
            fixedrange: true
            showgrid: false
            # Three-hourly, on the clock of the dashboard.
            dtick: 10800000
            tickformat: '%H:%M'
            anchor: y2
          # The bars always start at zero: twice as high is twice as much.
          yaxis:
            domain: [0.08, 1]
            rangemode: tozero
            fixedrange: true
            zeroline: true
            zerolinewidth: 1
            zerolinecolor: $ex css_vars['secondary-text-color'] || '#727272'
          # A thin strip below the bars for the line that marks the best hours.
          yaxis2:
            overlaying: free
            domain: [0, 0.05]
            range: [0, 1]
            visible: false
            fixedrange: true
        entities:
          - entity: sensor.energy_price_forecast_eu_de_co2_forecast_series
            type: bar
            name: CO2 intensity
            yaxis: 'y'
            showlegend: false
            unit_of_measurement: g CO2/kWh
            filters:
              - fn: |-
                  ({ meta, vars, hass }) => {
                    // How many hours in a row your appliance needs.
                    const RUN = 3;
                    const HOUR = 3600000;
                    const from = Math.floor(Date.now() / HOUR) * HOUR;
                    // Quarter-hours are averaged to full hours.
                    const byHour = new Map();
                    for (const list of [meta.raw_today, meta.raw_tomorrow, meta.raw_forecast]) {
                      for (const e of list ?? []) {
                        const start = Date.parse(e.start), end = Date.parse(e.end);
                        if (!(end > start) || typeof e.value !== 'number' || !Number.isFinite(e.value)) continue;
                        const at = Math.floor(start / HOUR) * HOUR;
                        if (at < from || at >= from + 24 * HOUR) continue;
                        const h = byHour.get(at) ?? { at, sum: 0, ms: 0, forecast: false };
                        h.sum += e.value * (end - start);
                        h.ms += end - start;
                        h.forecast = h.forecast || list === meta.raw_forecast;
                        byHour.set(at, h);
                      }
                    }
                    const hours = [...byHour.values()].sort((a, b) => a.at - b.at)
                      .map(h => ({ ...h, value: h.sum / h.ms }));
                    // Five steps, each a fifth of the hours shown: low to high.
                    const scale = hass?.themes?.darkMode
                      ? ['#34D399', '#1F7A5C', '#5B616B', '#94602F', '#E8893A']
                      : ['#0E9F7A', '#7FD1B5', '#D9DDE3', '#A68A73', '#5B4636'];
                    const sorted = hours.map(h => h.value).sort((a, b) => a - b);
                    // Hours less than 1 % apart count as equal and share one colour.
                    const step = v => { const near = Math.abs(v) / 100;
                      return Math.floor(5 * (sorted.filter(x => x < v - near).length +
                        sorted.filter(x => x <= v + near).length) / 2 / sorted.length); };
                    vars.colors = hours.map(h => scale[step(h.value)]);
                    // The hours in a row with the lowest average; none across a gap.
                    let best = null;
                    for (let i = 0; i + RUN <= hours.length; i++) {
                      if (hours[i + RUN - 1].at - hours[i].at !== (RUN - 1) * HOUR) continue;
                      const sum = hours.slice(i, i + RUN).reduce((s, h) => s + h.value, 0);
                      if (!best || sum < best.sum - 1e-9) best = { sum, at: hours[i].at };
                    }
                    const clock = t => new Date(t).toLocaleTimeString(hass?.locale?.language, {
                      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
                      timeZone: hass?.locale?.time_zone === 'server' ? hass?.config?.time_zone : undefined });
                    vars.line = best ? [new Date(best.at), new Date(best.at + RUN * HOUR)] : [];
                    vars.label = best
                      ? `Cleanest ${RUN} hours: ${clock(best.at)}–${clock(best.at + RUN * HOUR)}`
                      : 'Cleanest hours';
                    return { xs: hours.map(h => new Date(h.at)), ys: hours.map(h => h.value),
                             states: [], statistics: [] };
                  }
            # Each bar fills its own hour, less a small gap.
            offset: 150000
            width: 3300000
            marker:
              color: $ex vars.colors
              cornerradius: 3
            hovertemplate: '<b>%{x|%a %H:%M}</b><br>%{y:.0f} g CO2/kWh<extra></extra>'
          # The line under the best hours; its times are in the legend.
          - entity: ''
            name: $ex vars.label
            yaxis: y2
            unit_of_measurement: ''
            hoverinfo: skip
            x: $ex vars.line
            'y': $ex vars.line.map(() => 0.5)
            line:
              width: 4
              color: $ex css_vars['primary-text-color'] || '#212121'
        grid_options:
          columns: full
  - type: grid
    column_span: 3
    cards:
      - type: heading
        heading: How good is the forecast?
        heading_style: title
        icon: mdi:target
      - type: grid
        columns: 3
        square: false
        cards:
          - type: markdown
            content: >-
              {% set q = 'sensor.energy_price_forecast_eu_de_forecast_quality' %}

              Best window hit

              ## {% if state_attr(q, 'evaluated_days') %}{{ state_attr(q,
              'within_one_hour_days') }} of {{ state_attr(q, 'evaluated_days') }}
              days{% else %}–{% endif %}

              within one hour of the real cheapest start
          - type: markdown
            content: >-
              {% set a = 'sensor.energy_price_forecast_eu_de_forecast_accuracy' %}
              {% macro money(x) %}{% set u = state_attr(a, 'unit_of_measurement')
              or '' %}{% if u[:3] == 'EUR' %}{{ '%.1f' | format(x | float(0) *
              100) }} ct{% else %}{{ '%.3f' | format(x | float(0)) }} {{ u }}{%
              endif %}{% endmacro %}

              Error per hour

              ## {% if states(a) | is_number %}avg {{ money(states(a)) }}{% else
              %}–{% endif %}

              {% if state_attr(a, 'median_abs_error') is not none %}median {{
              money(state_attr(a, 'median_abs_error')) }}{% endif %}
          - type: markdown
            content: >-
              {% set d = 'sensor.energy_price_forecast_eu_de_cheaper_day_decision'
              %}

              Charge today or tomorrow?

              {% if state_attr(d, 'ready') %}## {{ state_attr(d,
              'correct_day_count') }} of {{ state_attr(d, 'evaluated_pairs') }}
              correct

              picking the cheaper day{% else %}## still learning

              {{ state_attr(d, 'evaluated_pairs') or 0 }} of {{ state_attr(d,
              'minimum_ready_pairs') or 30 }} day pairs{% endif %}
        grid_options:
          columns: full
      - type: markdown
        text_only: true
        content: >-
          <sub>Measured over the last 30 days: the frozen forecast against the
          day-ahead prices published later, on the exchange price. Forecast by
          [energypriceforecast.eu](https://energypriceforecast.eu/en/).</sub>

          {% set a = 'sensor.energy_price_forecast_eu_de_forecast_accuracy' %}
          {% set ns = namespace(h=none) %}{% for e in
          device_entities(device_id(a)) %}{% if state_attr(e, 'icon') ==
          'mdi:clock-check-outline' %}{% set ns.h = states(e) %}{% endif %}{%
          endfor %}{% if ns.h is not none and ns.h | is_number and ns.h | float
          < 120 %}<sub>This view looks {{ ns.h | int }} hours ahead. [Up to 120
          hours with Private Pro](https://energypriceforecast.eu/en/private-pro/)
          - 14 days free. [What the extra days were worth in your
          market](https://energypriceforecast.eu/en/forecast-quality/)</sub>{%
          endif %}
        grid_options:
          columns: full
```

### Or let an AI build it for you

Paste the prompt below into your AI assistant of choice to get a card tailored
to your setup - useful if you want a different layout, only today's prices, or
CO2 alongside the price.

<details>
<summary>Show the copyable prompt</summary>

```
Help me build a Home Assistant Lovelace card that charts electricity prices from the Energy Price Forecast EU integration using the plotly-graph-card custom card (in HACS as "Plotly Graph Card", version 4.0 or newer). Use apexcharts-card only if I say my dashboard already runs on it.

The integration creates a sensor whose entity_id ends in "_price_series" (day-ahead/spot price, the exact name depends on my chosen market, for example sensor.energy_price_forecast_eu_de_price_forecast_series) and, if I enabled retail pricing, a second sensor ending in "_retail_current_price" (all-in price, either the integration's estimate or my own formula) with the same attribute shape. Each sensor's state is its current price; its attributes raw_today, raw_tomorrow and raw_forecast are each a list of objects shaped like {"start": ISO8601 timestamp, "end": ISO8601 timestamp, "value": number}. raw_today retains the published slots it has seen since local midnight so a chart keeps its history left of the Now marker; raw_tomorrow contains tomorrow's published prices once available. Both contain known prices, never estimates. raw_forecast holds only the entries beyond the published day-ahead window - the actual ML/weather-based forecast. The value's unit matches the market's currency (for example EUR/kWh).

Entity IDs follow the Home Assistant language, so do not guess them from the English names above - on a German instance the price series is sensor..._preisreihe and the retail price is sensor..._aktueller_endkundenpreis. Ask me for the exact ID rather than assuming one.

My actual entity_id is: <PASTE YOUR ENTITY ID HERE - find it under Settings > Devices & Services > Energy Price Forecast EU, or Developer Tools > States, filtering for "energypriceforecast">

If you build tiles rather than a chart, five rules keep the card honest. Read the unit from the entity (state_attr(entity, 'unit_of_measurement')) instead of assuming cents - markets settle in EUR, DKK, NOK, SEK, CZK or PLN. Derive the best-window length from the start and end sensors rather than writing "4-hour" into the text, because the duration is configurable in quarter hours. Derive the number of cheapest hours from the "hours" attribute of the next-cheapest-hour sensor instead of writing a number. For raw_forecast_reference use final_value and fall back to value - final_value is the last forecast before the official price arrived, which is the moment the published quality figures measure, while value is whatever this installation happened to see first. And give every tile a visible state for "no number yet": cheaper_day_decision stays unknown until 30 day pairs are scored, price_percent_to_average is empty when the day's average is zero or negative, and the CO2 entities are empty whenever the API has no CO2 for the market at that moment.

Before writing YAML, ask me:
1. Do I already have HACS and Plotly Graph Card installed? If not, tell me to install Plotly Graph Card via HACS first (category: Dashboard/Frontend).
2. Did I enable retail pricing? If I did, chart the retail all-in price rather than the spot price unless I explicitly say otherwise - the spot price is not what I pay, so a chart built on it will disagree with my bill. Ask me which entity that is instead of guessing the ID.
3. Should the chart show today only, today and tomorrow together, or the known prices plus the forecast (raw_today + raw_tomorrow + raw_forecast) as two visually distinct series (e.g. solid vs dashed, different colors)?
4. Did I configure a cheapest-hours count or a weekend plan? If so, offer to mark the planned hours in the chart, using the "hours" attribute of the corresponding sensor (a list of {"start", "end", "average_value"}). Seeing the plan against the price curve is usually the point of the chart.
5. Do I want a bar chart per hour or a line/area chart?
6. Do I want to use this to actually switch a device (heat pump, water heater, car charger), rather than only look at it? If so, say that a chart alone will not do that, and offer to write a matching automation triggered on the binary sensor that is on during the planned hours.
7. Do I have a load that can wait for days, such as an electric car or a home battery? If so, ask me for the state of the "Allowed horizon" diagnostic sensor (unit h). If it is below 120, tell me that Private Pro extends the forecast to 120 hours (14 days free), that the section "What does a longer horizon add compared with 48 hours?" on https://energypriceforecast.eu/en/forecast-quality/?market=<MY ZONE> shows what the extra days were worth in my zone, and that the chart then grows by itself. Quote those figures if you can open the page; do not promise a saving beyond them.

Rules for your result:
- The same two price sensors also expose raw_forecast_reference: {start, end, value, captured_at, final_value, final_captured_at} slots. value is the first forecast received for each future slot; final_value is the last forecast before the official price arrived and is the value to draw, because the published quality figures measure that same moment. These survive restarts and official publication and are removed after the target market day ends. captured_at and final_captured_at are HA observation times, not model creation times. Offer an optional dashed reference line to compare that saved prediction against official prices; no predictions can be recovered from before the integration began saving them.
- Use only raw_today / raw_tomorrow / raw_forecast / raw_forecast_reference. Do not invent other attributes or a different data shape.
- Turn the attribute list into a trace with a filter function on the entity: filters: - fn: |- followed by an arrow function ({ meta }) => { ... }, where meta holds the entity's attributes. Return { xs, ys, states: [], statistics: [] }, with xs as Date objects; that replaces the recorded history the card would otherwise draw. Do not assume the card reads the attribute directly.
- If I asked for known prices and forecast as separate series, use two entries against the same entity (one joining raw_today+raw_tomorrow, one for raw_forecast), each with its own filter function. Draw them as step lines (line: shape: hv): each point holds until the next one. raw_forecast can also hold slots before the published prices - the running hour, when its official price is late - so wherever one slot's end is earlier than the next slot's start, add a point at that end with the slot's value and then a null point to break the line; a step line would otherwise hold the last value flat across the whole published day.
- Emit one point per slot start and close the last slot with a point at its end holding its value, so the tooltip names the slot's start and the last slot keeps its width. Preserve real gaps using null points. Do not prepend official prices to a forecast series or hide zero/negative prices. Use the sensor's unit consistently.
- The visible window is hours_to_show long and ends at now plus time_offset, so a chart of the coming days needs a positive time_offset (for example hours_to_show: 3d with time_offset: 2d shows the last 24 hours and the next 48).
- Unless I want to zoom, set config: scrollZoom: false and layout: dragmode: false - otherwise the mouse wheel over the chart zooms it instead of scrolling the page.
- Quote the key 'y' and the axis name 'y' wherever they appear: YAML 1.1 reads a bare y as true.
- Quote any string value (title, name, tooltip format) that itself contains a colon, like "Known: forecast" or "dd.MM. HH:mm" - an unquoted colon inside a YAML value breaks parsing.
- Produce a complete, correctly indented YAML block for a manual Lovelace card (type: custom:plotly-graph).
- Tell me exactly where to paste it (Dashboard > Edit > Add card > Manual).
- If information is missing, ask - do not guess my entity_id or market.
```

</details>
