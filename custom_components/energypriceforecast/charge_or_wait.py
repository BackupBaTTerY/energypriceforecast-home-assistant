"""Charge soon or wait: is a later, cheaper window worth waiting for?

Two windows of the same length are compared in the price the user pays: the
cheapest one that starts in the next 24 hours, and the cheapest one that
starts after that and ends before the forecast or the user's patience does.
The two ranges meet without a gap, or a window that is being waited for
would vanish from both on its way in. How
often waiting for such a saving paid off, and what it really brought, comes
as a table from the API: measured once for everybody over a year of real
prices, for the new forecast model only.

The saving the forecast promises is never shown. Picking the lowest of many
uncertain prices picks the luckiest guess as well, so on average less
arrives: over 48 hours about half. The table's mean saving is shown instead.
Where both windows consist of published prices nothing is uncertain, and
the difference itself is the saving.

Two things are remembered between updates (``State``):

- Since when the advice has been to wait. The user's patience counts from
  there. Without it a new, even cheaper window comes into view every day,
  and in the measurement one charge in eleven was put off for more than
  five days.
- An advice to charge, until its window is over. A price that moves by a
  tenth of a cent must not take back what a charger is already acting on.

Nothing here knows whether the car has been charged. After the window is
over the comparison simply starts again.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from itertools import accumulate
from typing import Any

ADVICE_CHARGE = "charge_soon"
ADVICE_WAIT = "wait"

# Why it says "charge soon".
REASON_CHEAPER_NOW = "cheaper_now"  # no later window is cheaper
REASON_NOT_SURE = "not_sure_enough"  # one is, but too rarely in the end
REASON_DEADLINE = "deadline"  # no later window fits before the deadline
REASON_KEPT = "advice_kept"  # said earlier, and its window is not over yet

SOON = timedelta(hours=24)

# A wait that has begun goes on down to this rate. The advice is looked at
# many times a day; ending a wait at the rate it takes to begin one ended it
# at the first bad moment, and with it half of the saving.
KEEP_WAITING_RATE = 0.5


@dataclass(frozen=True)
class Window:
    """One continuous charging window."""

    start: datetime
    end: datetime
    average: float
    known: bool


@dataclass(frozen=True)
class State:
    """What has to survive until the next update, and a restart."""

    waiting_since: datetime | None = None
    # The advice to charge: the end of the 24 hours it was given for, and
    # the window it names.
    charge_until: datetime | None = None
    window: Window | None = None

    def as_dict(self) -> dict[str, Any]:
        def iso(moment: datetime | None) -> str | None:
            return moment.isoformat() if moment else None

        window = self.window
        return {
            "waiting_since": iso(self.waiting_since),
            "charge_until": iso(self.charge_until),
            "window": window
            and {
                "start": iso(window.start),
                "end": iso(window.end),
                "average": window.average,
                "known": window.known,
            },
        }

    @classmethod
    def from_dict(cls, stored: Any) -> State:
        """An unreadable state is a fresh one."""
        try:
            since, until = (
                datetime.fromisoformat(stored[key]) if stored[key] else None
                for key in ("waiting_since", "charge_until")
            )
            window = stored["window"]
            return cls(
                since,
                until,
                window
                and Window(
                    datetime.fromisoformat(window["start"]),
                    datetime.fromisoformat(window["end"]),
                    float(window["average"]),
                    bool(window["known"]),
                ),
            )
        except (KeyError, TypeError, ValueError):
            return cls()


@dataclass(frozen=True)
class Advice:
    """What the sensor shows. Prices and savings per kWh, in the series' unit."""

    advice: str
    window: Window
    reason: str | None = None
    # Share of similar cases in which waiting was cheaper, 0 to 1. None when
    # there was no cheaper later window to judge.
    hit_rate: float | None = None
    saving: float | None = None
    later: Window | None = None
    deadline: datetime | None = None


class Slots:
    """The price series, prepared for the average of any stretch of it."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        slots: list[tuple[datetime, datetime, float, bool]] = []
        for entry in entries:
            value = entry.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            try:
                start, end = (
                    datetime.fromisoformat(str(entry.get(key)).replace("Z", "+00:00"))
                    for key in ("start", "end")
                )
            except ValueError:
                continue
            if start.tzinfo is None or end.tzinfo is None or end <= start:
                continue
            source = entry.get("source")
            known = isinstance(source, str) and source != "forecast"
            slots.append((start, end, float(value), known))
        slots.sort(key=lambda slot: slot[0])
        self._slots = slots
        self._price = self._sums(lambda slot: slot[2])
        self._guess = self._sums(lambda slot: 0.0 if slot[3] else 1.0)
        # Where the unbroken stretch each slot belongs to ends.
        self._reach = [slot[1] for slot in slots]
        for i in range(len(slots) - 2, -1, -1):
            if slots[i][1] == slots[i + 1][0]:
                self._reach[i] = self._reach[i + 1]

    def _sums(self, value: Any) -> list[float]:
        return [
            0.0,
            *accumulate(
                value(slot) * (slot[1] - slot[0]).total_seconds()
                for slot in self._slots
            ),
        ]

    @property
    def end(self) -> datetime | None:
        """End of the prices."""
        return self._slots[-1][1] if self._slots else None

    def cheapest(
        self, length: timedelta, first_start: datetime, last_end: datetime
    ) -> Window | None:
        """The cheapest window of ``length`` within [first_start, last_end].

        It starts with a price slot, or at first_start itself when that lies
        inside one. The earliest wins a tie. Windows across a gap in the
        prices are left out.
        """
        best: Window | None = None
        j = 0
        seconds = length.total_seconds()
        for i, slot in enumerate(self._slots):
            if slot[1] <= first_start:
                continue
            start = max(slot[0], first_start)
            end = start + length
            if end > last_end:
                break
            if self._reach[i] < end:
                continue
            j = max(j, i)
            while self._slots[j][1] < end:
                j += 1
            head = (start - slot[0]).total_seconds()
            tail = (self._slots[j][1] - end).total_seconds()

            def total(sums: list[float], first: float, last: float) -> float:
                return sums[j + 1] - sums[i] - head * first - tail * last

            average = total(self._price, slot[2], self._slots[j][2]) / seconds
            if best is None or average < best.average - 1e-9:
                guess = total(
                    self._guess, not slot[3], not self._slots[j][3]
                )
                best = Window(start, end, average, guess < 1)
        return best


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(value)
    return float(value)


def look_up(
    table: dict[str, Any], hours_ahead: float, saving: float
) -> tuple[float, float]:
    """(hit rate, mean real saving) for a promised saving, in exchange prices."""
    view = [v for v in table["views"] if v["from_hours"] <= hours_ahead][-1]
    step = [s for s in view["steps"] if s["forecast_saving_from"] <= saving][-1]
    return _number(step["hit_rate"]), _number(step["mean_saving"])


def usable_table(summary: Any) -> dict[str, Any] | None:
    """The table from the summary, or None when this API has none."""
    table = summary.get("wait_or_charge") if isinstance(summary, dict) else None
    if not isinstance(table, dict) or table.get("available") is not True:
        return None
    try:
        _number(table["minimum_hit_rate"])
        for view in table["views"]:
            look_up({"views": [view]}, _number(view["from_hours"]), 0.0)
        look_up(table, 24, 0.0)
    except (IndexError, KeyError, TypeError):
        return None
    return table


def advise(
    slots: Slots,
    table: dict[str, Any],
    now: datetime,
    *,
    window_hours: float,
    max_wait_days: int,
    factor: float,
    state: State,
) -> tuple[Advice | None, State]:
    """The advice of this moment, and what to remember of it.

    ``factor`` is what one unit of the exchange price adds to the price in
    ``slots``: the user's VAT. The table is in exchange prices, so a saving
    is divided by it on the way in and multiplied on the way out.
    """
    length = timedelta(hours=window_hours)
    kept = state.window
    if kept is not None and state.charge_until is not None and now < kept.end:
        if now < kept.start:
            # Not started yet: the auction may still move it, within the 24
            # hours it was given for.
            kept = slots.cheapest(length, now, state.charge_until) or kept
        return (
            Advice(ADVICE_CHARGE, kept, REASON_KEPT),
            replace(state, window=kept),
        )

    since = state.waiting_since or now
    deadline = since + timedelta(days=max_wait_days)
    soon_end = min(now + SOON + length, max(deadline, now + SOON))
    soon = slots.cheapest(length, now, soon_end)
    if soon is None or slots.end is None:
        return None, state
    until = min(deadline, slots.end)

    def charge(reason: str, **details: Any) -> tuple[Advice, State]:
        return (
            Advice(ADVICE_CHARGE, soon, reason, **details),
            State(charge_until=soon_end, window=soon),
        )

    later = slots.cheapest(length, now + SOON, until)
    if later is None:
        return charge(REASON_DEADLINE)
    promised = soon.average - later.average
    if promised <= 0:
        return charge(REASON_CHEAPER_NOW)
    if soon.known and later.known:
        hit_rate, saving = 1.0, promised
    else:
        hours_ahead = (until - now) / timedelta(hours=1)
        hit_rate, saving = look_up(table, hours_ahead, promised / factor)
        saving *= factor
        minimum = (
            table["minimum_hit_rate"]
            if state.waiting_since is None
            else KEEP_WAITING_RATE
        )
        if hit_rate < minimum:
            return charge(REASON_NOT_SURE, hit_rate=hit_rate, later=later)
    return (
        Advice(
            ADVICE_WAIT,
            later,
            hit_rate=hit_rate,
            saving=saving,
            later=later,
            deadline=deadline,
        ),
        State(waiting_since=since),
    )
