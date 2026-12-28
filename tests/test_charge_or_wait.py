"""Charge soon or wait: the rule itself. Needs no Home Assistant."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import random

import pytest

from custom_components.energypriceforecast.charge_or_wait import (
    ADVICE_CHARGE,
    ADVICE_WAIT,
    Slots,
    State,
    advise,
    look_up,
    usable_table,
)

NOW = datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def _view(from_hours: int, *steps: tuple[float, float, float]) -> dict:
    names = ("forecast_saving_from", "hit_rate", "mean_saving")
    return {"from_hours": from_hours, "steps": [dict(zip(names, s)) for s in steps]}


TABLE = {
    "available": True,
    "unit": "EUR/kWh",
    "minimum_hit_rate": 0.7,
    "views": [
        _view(0, (0, 0.47, -0.002), (0.02, 0.67, 0.008), (0.04, 0.81, 0.026)),
        _view(72, (0, 0.52, -0.001), (0.02, 0.76, 0.015), (0.04, 0.87, 0.035)),
        _view(120, (0, 0.57, 0.001), (0.02, 0.8, 0.019), (0.04, 0.88, 0.04)),
    ],
}


def _entries(prices: list[float], published: int = 0, start: datetime = NOW) -> list:
    return [
        {
            "start": (start + i * HOUR).isoformat().replace("+00:00", "Z"),
            "end": (start + (i + 1) * HOUR).isoformat().replace("+00:00", "Z"),
            "value": price,
            "source": "day_ahead" if i < published else "forecast",
        }
        for i, price in enumerate(prices)
    ]


def _prices(hours: int = 120, cheap: dict[int, float] | None = None) -> list[float]:
    prices = [0.20] * hours
    for hour, price in (cheap or {}).items():
        prices[hour] = price
    return prices


def _advise(prices, now=NOW, state=State(), published=0, **settings):
    return advise(
        Slots(_entries(prices, published)),
        TABLE,
        now,
        state=state,
        **{"window_hours": 2, "max_wait_days": 5, "factor": 1.0, **settings},
    )


def test_a_clearly_cheaper_later_window_is_worth_waiting_for() -> None:
    advice, state = _advise(_prices(cheap={90: 0.15, 91: 0.15}))
    assert advice.advice == ADVICE_WAIT
    assert advice.window.start == NOW + 90 * HOUR
    assert (advice.hit_rate, advice.saving) == (0.88, 0.04)
    assert advice.deadline == NOW + timedelta(days=5)
    assert state.waiting_since == NOW


@pytest.mark.parametrize(
    ("cheap", "reason", "hit_rate"),
    [
        ({3: 0.1, 4: 0.1}, "cheaper_now", None),
        ({}, "cheaper_now", None),
        ({90: 0.19, 91: 0.19}, "not_sure_enough", 0.57),
    ],
)
def test_otherwise_charge_soon_and_say_why(cheap, reason, hit_rate) -> None:
    advice, state = _advise(_prices(cheap=cheap))
    assert (advice.advice, advice.reason) == (ADVICE_CHARGE, reason)
    assert (advice.hit_rate, advice.saving) == (hit_rate, None)
    assert advice.window.start < NOW + 24 * HOUR
    assert state.waiting_since is None


def test_the_saving_is_looked_up_without_and_shown_with_vat() -> None:
    # 0.045 at the socket is 0.0375 on the exchange with 20 % VAT: a step lower.
    prices = _prices(cheap={90: 0.155, 91: 0.155})
    assert _advise(prices)[0].saving == 0.04
    advice, _ = _advise(prices, factor=1.2)
    assert advice.hit_rate == 0.8
    assert advice.saving == pytest.approx(0.019 * 1.2)


def test_published_prices_are_certain_however_small_the_difference() -> None:
    advice, _ = _advise(_prices(30, {26: 0.199, 27: 0.199}), published=30)
    assert (advice.advice, advice.hit_rate) == (ADVICE_WAIT, 1.0)
    assert advice.saving == pytest.approx(0.001)


def test_the_view_is_the_shorter_of_forecast_and_patience() -> None:
    cheap = {40: 0.175, 41: 0.175}
    assert _advise(_prices(48, cheap))[0].hit_rate == 0.67
    assert _advise(_prices(80, cheap))[0].hit_rate == 0.76
    assert _advise(_prices(120, cheap))[0].hit_rate == 0.8
    assert _advise(_prices(120, cheap), max_wait_days=2)[0].hit_rate == 0.67


def test_a_window_that_is_waited_for_never_vanishes_on_its_way_in() -> None:
    """Around the 24-hour mark it must be in one of the two ranges, every hour."""
    prices = _prices(cheap={h: 0.15 for h in range(50, 54)})
    state = State()
    for minutes in range(0, 50 * 60, 15):
        now = NOW + timedelta(minutes=minutes)
        advice, state = _advise(prices, now, state, window_hours=4)
        assert advice.window.start == NOW + 50 * HOUR, now
    assert advice.advice == ADVICE_CHARGE


def test_a_wait_goes_on_at_a_lower_rate_than_it_takes_to_begin_one() -> None:
    clear = _prices(cheap={90: 0.15, 91: 0.15})
    faded = _prices(cheap={90: 0.19, 91: 0.19})
    _, waiting = _advise(clear)
    later = NOW + HOUR
    assert _advise(faded, later, waiting)[0].advice == ADVICE_WAIT
    assert _advise(faded, later)[0].advice == ADVICE_CHARGE
    # Below one in two it ends: 47 % with less than three days in view.
    assert _advise(faded[:70] + [0.19, 0.19], later, waiting)[0].reason == (
        "not_sure_enough"
    )


def test_a_cheaper_window_every_day_does_not_put_the_charge_off_forever() -> None:
    state = State()
    for hours in range(0, 24 * 7):
        now = NOW + hours * HOUR
        prices = [5 - 0.02 * h for h in range(hours + 120)]
        advice, state = _advise(prices, now, state)
        if advice.advice == ADVICE_CHARGE:
            break
    deadline = NOW + timedelta(days=5)
    assert deadline - 3 * HOUR <= advice.window.end <= deadline


def test_at_the_end_of_the_patience_the_cheapest_window_left_is_named() -> None:
    now = NOW + timedelta(days=4)
    advice, _ = _advise(_prices(240, {200: 0.0, 201: 0.0, 100: 0.1, 101: 0.1}), now,
                        State(waiting_since=NOW - HOUR))
    assert (advice.advice, advice.reason) == (ADVICE_CHARGE, "deadline")
    assert advice.window.start == NOW + 100 * HOUR


def test_an_advice_to_charge_stays_until_its_window_is_over() -> None:
    advice, state = _advise(_prices(cheap={3: 0.1, 4: 0.1}))
    assert advice.window.start == NOW + 3 * HOUR
    # A later window has become much cheaper, but the car is charging.
    changed = _prices(cheap={3: 0.1, 4: 0.1, 90: 0.0, 91: 0.0})
    for hours in (1, 3, 4):
        advice, state = _advise(changed, NOW + hours * HOUR, state)
        assert (advice.advice, advice.reason) == (ADVICE_CHARGE, "advice_kept")
        assert advice.window.start == NOW + 3 * HOUR
    advice, _ = _advise(changed, NOW + 5 * HOUR, state)
    assert advice.advice == ADVICE_WAIT


def test_new_prices_move_a_window_that_has_not_begun() -> None:
    _, state = _advise(_prices(cheap={10: 0.1, 11: 0.1}))
    advice, state = _advise(_prices(cheap={15: 0.1, 16: 0.1}), NOW + HOUR, state)
    assert advice.reason == "advice_kept"
    assert advice.window.start == NOW + 15 * HOUR


def test_the_state_survives_a_restart_and_a_broken_file() -> None:
    for prices in (_prices(cheap={90: 0.15, 91: 0.15}), _prices(cheap={3: 0.1, 4: 0.1})):
        _, state = _advise(prices)
        assert State.from_dict(state.as_dict()) == state
    for broken in (None, {}, [], {"waiting_since": "x", "charge_until": 1}):
        assert State.from_dict(broken) == State()


def test_windows_match_a_plain_search_over_uneven_slots() -> None:
    rng = random.Random(1)
    for _ in range(60):
        entries, at = [], NOW
        for _ in range(60):
            if rng.random() < 0.05:
                at += HOUR  # a gap
            end = at + timedelta(minutes=rng.choice((15, 60)))
            entries.append(
                {
                    "start": at.isoformat(),
                    "end": end.isoformat(),
                    "value": round(rng.uniform(-0.1, 0.4), 4),
                    "source": rng.choice(("day_ahead", "forecast")),
                }
            )
            at = end
        length = timedelta(minutes=rng.choice((60, 105, 240)))
        first = NOW + timedelta(minutes=rng.choice((0, 7, 200)))
        last = first + timedelta(hours=rng.choice((5, 24)))
        minutes = {}
        for e in entries:
            t = datetime.fromisoformat(e["start"])
            while t < datetime.fromisoformat(e["end"]):
                minutes[t] = (e["value"], e["source"] != "forecast")
                t += timedelta(minutes=1)
        starts = {datetime.fromisoformat(e["start"]) for e in entries} | {first}
        best = None
        for start in sorted(s for s in starts if first <= s and s + length <= last):
            span = [start + timedelta(minutes=m) for m in range(int(length.total_seconds() // 60))]
            if any(t not in minutes for t in span):
                continue
            mean = sum(minutes[t][0] for t in span) / len(span)
            if best is None or mean < best[1] - 1e-9:
                best = (start, mean, all(minutes[t][1] for t in span))
        found = Slots(entries).cheapest(length, first, last)
        if best is None:
            assert found is None
        else:
            assert (found.start, found.known) == (best[0], best[2])
            assert found.average == pytest.approx(best[1])


def test_unusable_prices_give_no_advice() -> None:
    assert _advise([])[0] is None
    assert _advise([0.2])[0] is None
    entries = [{"start": None, "end": "x", "value": 1}, {"value": None}, {"value": True}]
    assert Slots(entries).end is None


def test_look_up_takes_the_last_step_that_is_reached() -> None:
    assert look_up(TABLE, 71.9, 0.0399) == (0.67, 0.008)
    assert look_up(TABLE, 72, 0.04) == (0.87, 0.035)


@pytest.mark.parametrize(
    "table",
    [
        None,
        {},
        {**TABLE, "available": False},
        {**TABLE, "views": []},
        {**TABLE, "minimum_hit_rate": None},
        {**TABLE, "views": [_view(0)]},
        {**TABLE, "views": [_view(48, (0, 0.5, 0.0))]},
    ],
)
def test_a_missing_or_broken_table_is_no_table(table) -> None:
    assert usable_table({"wait_or_charge": table}) is None
    assert usable_table({"wait_or_charge": TABLE}) == TABLE
    assert usable_table(None) is None
