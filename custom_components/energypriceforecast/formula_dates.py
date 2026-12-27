"""Formulas with a "valid from" date, and the net way to type one (1.25.0).

Taxes and grid charges change on known days, often announced weeks ahead. A
forecast that reaches past such a day needs both formulas at once: the one in
force today, and the one that applies to the hours after the change. With a
single formula every hour of the new year would still carry the old levies,
and charging on New Year's Day would look dearer than it is.

So an entry may hold later formulas next to its first one, each with the
local day it starts on. Every slot is priced with the formula of its own day;
the latest one that has started applies.

A formula is always stored as factor and surcharge including VAT. Typing it
as a VAT rate and a net amount - the way a bill lists its items - is the same
formula read differently, because

    (day-ahead + net) x (1 + VAT) = day-ahead x factor + net x factor

so nothing about the prices depends on how it was typed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .const import (
    CONF_RETAIL_CHANGES,
    CONF_RETAIL_FACTOR,
    CONF_RETAIL_SURCHARGE,
    DEFAULT_RETAIL_FACTOR,
    DEFAULT_RETAIL_SURCHARGE,
)

_STEP = timedelta(minutes=15)
# Enough to give back exactly what was typed, without 18.999999999999996.
_TYPED_DIGITS = 8


def to_net(factor: float, surcharge: float) -> tuple[float, float]:
    """Factor and gross surcharge as a VAT rate in percent and a net amount."""
    return (
        round((factor - 1) * 100, _TYPED_DIGITS),
        round(surcharge / factor, _TYPED_DIGITS),
    )


def from_net(vat_percent: float, net: float) -> tuple[float, float]:
    """A VAT rate in percent and a net amount as factor and gross surcharge."""
    factor = round(1 + vat_percent / 100, 10)
    return factor, round(net * factor, 10)


@dataclass(frozen=True)
class FormulaChange:
    """A formula that starts to apply at local midnight of ``start``."""

    start: date
    factor: float
    surcharge: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "from": self.start.isoformat(),
            "factor": self.factor,
            "surcharge": self.surcharge,
        }


def stored_changes(data: Mapping[str, Any]) -> tuple[FormulaChange, ...]:
    """The later formulas of an entry, in order. Unreadable ones are skipped."""
    changes: dict[date, FormulaChange] = {}
    for item in data.get(CONF_RETAIL_CHANGES) or ():
        try:
            change = FormulaChange(
                date.fromisoformat(item["from"]),
                float(item["factor"]),
                float(item["surcharge"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if change.factor > 0:
            changes[change.start] = change
    return tuple(changes[start] for start in sorted(changes))


@dataclass(frozen=True)
class FormulaDates:
    """Which formula applies when."""

    factor: float
    surcharge: float
    changes: tuple[FormulaChange, ...]
    zone: tzinfo

    def on(self, day: date) -> tuple[float, float]:
        """Factor and surcharge of one local day."""
        current = (self.factor, self.surcharge)
        for change in self.changes:
            if change.start > day:
                break
            current = (change.factor, change.surcharge)
        return current

    def at(self, moment: datetime) -> tuple[float, float]:
        return self.on(moment.astimezone(self.zone).date())

    def mean(self, start: datetime, end: datetime) -> tuple[float, float]:
        """The average over a window, which may reach across a change.

        Only for the window averages of the summary, where a single price
        stands for several hours. Almost always both ends lie on the same
        side of a change and this is simply that formula.
        """
        first = self.at(start)
        if end <= start or self.at(end - timedelta(microseconds=1)) == first:
            return first
        pairs = []
        moment = start
        while moment < end:
            pairs.append(self.at(moment))
            moment += _STEP
        return (
            sum(factor for factor, _ in pairs) / len(pairs),
            sum(surcharge for _, surcharge in pairs) / len(pairs),
        )

    def upcoming(self, day: date) -> tuple[FormulaChange, ...]:
        """The changes that have not started yet."""
        return tuple(change for change in self.changes if change.start > day)

    def key(self) -> str:
        """The dated part of a stored plan's key."""
        return "|".join(
            f"{change.start.isoformat()}:{change.factor:g}:{change.surcharge:g}"
            for change in self.changes
        )


def formula_dates(data: Mapping[str, Any], zone: tzinfo) -> FormulaDates:
    """The formulas of a config entry."""
    return FormulaDates(
        float(data.get(CONF_RETAIL_FACTOR, DEFAULT_RETAIL_FACTOR)),
        float(data.get(CONF_RETAIL_SURCHARGE, DEFAULT_RETAIL_SURCHARGE)),
        stored_changes(data),
        zone,
    )


def store_changes(changes: Iterable[FormulaChange]) -> list[dict[str, Any]]:
    return [
        change.as_dict() for change in sorted(changes, key=lambda item: item.start)
    ]


def next_start(today: date, changes: Iterable[FormulaChange]) -> date:
    """The day to suggest for another change.

    1 January is when most levies change; after a change that is already
    there, the first of the following month is the likeliest next one.
    """
    last = max((change.start for change in changes), default=None)
    if last is None:
        return date(today.year + 1, 1, 1)
    return (last.replace(day=1) + timedelta(days=32)).replace(day=1)
