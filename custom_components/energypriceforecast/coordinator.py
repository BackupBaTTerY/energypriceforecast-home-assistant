"""Data coordinator for Energy Price Forecast EU."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .api import (
    EnergyPriceForecastApi,
    EnergyPriceForecastApiError,
    EnergyPriceForecastAuthError,
)
from .charge_or_wait import Advice, Slots, State, advise, usable_table
from .const import (
    DEFAULT_CHARGE_ENERGY_KWH,
    DEFAULT_FORECAST_MODEL,
    DEFAULT_MAX_WAIT_DAYS,
    DEFAULT_RETAIL_FACTOR,
    DEFAULT_PRICE_RESOLUTION,
    DEFAULT_RETAIL_SURCHARGE,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DEFAULT_WINDOW_HOURS,
    DOMAIN,
    FORECAST_MODEL_NEW,
    NAME,
    PRICE_RESOLUTION_HOURLY,
    RETAIL_SOURCE_ESTIMATE,
    RETAIL_SOURCE_FORMULA,
    RETAIL_SOURCE_OFF,
)
from .forecast_reference import reference_entries, update_reference
from .health import SourceHealth
from .own_price_source import OwnPriceSource
from .own_prices import merge as merge_own_prices
from .own_prices import series_currency, signature
from .planning import (
    fixed_repeating_window,
    fixed_weekend_window,
    select_cheapest_hours,
    select_most_expensive_hours,
    window_is_settled,
)
from .formula_dates import FormulaChange, FormulaDates
from .retail_formula import apply_to_series, apply_to_summary
from .retail_formula import plan_basis as formula_plan_basis
from .time_of_use import TariffSource

_LOGGER = logging.getLogger(__name__)

_PLAN_STORAGE_VERSION = 1
_MAX_CACHED_PLANS = 50
_SERIES_STORAGE_VERSION = 1


def _series_timestamp(entry: dict[str, Any], field: str) -> datetime | None:
    """Parse one series boundary without trusting an API entry blindly."""
    value = entry.get(field)
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _series_entry_key(entry: dict[str, Any]) -> str:
    """Give equivalent ISO spellings of one slot the same merge key."""
    start = _series_timestamp(entry, "start")
    if start is not None and start.tzinfo is not None:
        return start.astimezone(timezone.utc).isoformat()
    return f"{entry.get('start')}|{entry.get('end')}"


def _series_sort_key(entry: dict[str, Any]) -> tuple[int, float]:
    """Keep valid slots chronological and malformed entries at the end."""
    start = _series_timestamp(entry, "start")
    return (0, start.timestamp()) if start is not None else (1, 0.0)


class EnergyPriceForecastCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Share one API request between every entity of one market."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: EnergyPriceForecastApi,
        entry: ConfigEntry,
        retail_source: str = RETAIL_SOURCE_OFF,
        retail_factor: float = DEFAULT_RETAIL_FACTOR,
        retail_surcharge: float = DEFAULT_RETAIL_SURCHARGE,
        retail_changes: tuple[FormulaChange, ...] = (),
        postal_code: str | None = None,
        update_interval_minutes: int = DEFAULT_UPDATE_INTERVAL_MINUTES,
        cheapest_hours_count: int = 0,
        cheapest_hours_window_hours: int = 24,
        cheapest_hours_start_hour: int = 0,
        weekend_hours_count: int = 0,
        expensive_hours_count: int = 0,
        greenest_hours_count: int = 0,
        window_hours: float = DEFAULT_WINDOW_HOURS,
        charge_energy_kwh: float = DEFAULT_CHARGE_ENERGY_KWH,
        max_wait_days: int = DEFAULT_MAX_WAIT_DAYS,
        currency: str | None = None,
        price_resolution: str = DEFAULT_PRICE_RESOLUTION,
        tariff: TariffSource | None = None,
        tariff_loader: Callable[[date], Awaitable[TariffSource | None]] | None = None,
        zone: tzinfo = timezone.utc,
        own_price_entity: str | None = None,
        forecast_model: str = DEFAULT_FORECAST_MODEL,
    ) -> None:
        super().__init__(
            hass,
            logger=_LOGGER,
            config_entry=entry,
            name=NAME,
            update_interval=timedelta(minutes=update_interval_minutes),
        )
        self.api = api
        # Which of the two models answers. Deliberately not part of a plan's
        # key: a plan keeps its hours once published, and changing the model
        # in the middle of a block must not make a device run twice.
        self.forecast_model = forecast_model
        self.retail_source = retail_source
        self.retail_factor = retail_factor
        self.retail_surcharge = retail_surcharge
        self.retail_changes = retail_changes
        self.postal_code = postal_code
        self.cheapest_hours_count = cheapest_hours_count
        self.cheapest_hours_window_hours = cheapest_hours_window_hours
        self.cheapest_hours_start_hour = cheapest_hours_start_hour
        self.weekend_hours_count = weekend_hours_count
        self.expensive_hours_count = expensive_hours_count
        self.greenest_hours_count = greenest_hours_count
        self.window_hours = window_hours
        self.charge_energy_kwh = charge_energy_kwh
        self.max_wait_days = max_wait_days
        self.currency = currency
        # Read by the entities: a contract that settles by the hour has one
        # price per hour, so its entities move on the hour and not four times
        # within it.
        self.price_resolution = price_resolution
        # A grid charge that changes with the time of day: either the
        # user's own schedule, which never changes on its own, or a
        # published table reloaded once a market day - see time_of_use.py.
        self.tariff = tariff
        self._tariff_loader = tariff_loader
        self._tariff_day: date | None = None
        self.zone = zone
        self.retail_data: dict[str, Any] | None = None
        self.retail_summary: dict[str, Any] | None = None
        self.price_series: dict[str, Any] | None = None
        self.co2_series: dict[str, Any] | None = None
        self.cheapest_hours: list[dict[str, Any]] | None = None
        self.weekend_hours: list[dict[str, Any]] | None = None
        self.expensive_hours: list[dict[str, Any]] | None = None
        self.greenest_hours: list[dict[str, Any]] | None = None
        # What the whole block averages, locked together with its plan - the
        # baseline the plan's own average is compared against.
        self.cheapest_hours_window_average: float | None = None
        self.weekend_hours_window_average: float | None = None
        self.expensive_hours_window_average: float | None = None
        self.greenest_hours_window_average: float | None = None
        self._plan_store = Store[dict[str, Any]](
            hass, _PLAN_STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_plans"
        )
        # One entry per block, keyed by plan and block start. Values are
        # the stored plan; a bare list is the shape an older version wrote.
        self._plan_cache: dict[str, Any] | None = None
        # The API returns a rolling window from now onward. Keep the published
        # slots already seen today so raw_today can still draw the part of the
        # day left of a chart's Now marker. The small Store makes that survive
        # a Home Assistant restart; a new market day starts a fresh cache.
        self._series_store = Store[dict[str, Any]](
            hass, _SERIES_STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_series"
        )
        self._series_cache: dict[str, Any] | None = None
        self._series_cache_dirty = False
        self._reference_store = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}_{entry.entry_id}_forecast_reference"
        )
        self._reference_cache: dict[str, Any] | None = None
        self.price_forecast_reference: list[dict[str, Any]] = []
        self.retail_forecast_reference: list[dict[str, Any]] = []
        # "Charge or wait", and what has to survive a restart of it: see
        # charge_or_wait.py. Kept with the settings it was given for.
        self.charge_advice: Advice | None = None
        self._advice_store = Store[dict[str, Any]](
            hass, 1, f"{DOMAIN}_{entry.entry_id}_charge_or_wait"
        )
        self._advice_state: dict[str, Any] | None = None
        # Which request last succeeded and which failed. A failed series
        # keeps its previous data on purpose; this is how the diagnostics
        # and the series attributes can still say that it is old.
        self.health = SourceHealth()
        # The user's own price source (1.21.0), see own_prices.py. The API's
        # series is kept as it came, so the source can be mixed in afresh
        # whenever either of the two changes; price_series is the mix.
        self.own_source = (
            OwnPriceSource(hass, own_price_entity, zone) if own_price_entity else None
        )
        self.api_price_series: dict[str, Any] | None = None
        self.own_price_report: dict[str, Any] | None = None
        self._own_signature: tuple[Any, ...] = ()
        # A change of the source rebuilds plans outside the regular update;
        # the two must not interleave at an await.
        self._derive_lock = asyncio.Lock()

    @property
    def retail_pricing(self) -> bool:
        """Whether there is a retail price at all, estimated or from a formula."""
        return self.retail_source != RETAIL_SOURCE_OFF

    @property
    def formula_dates(self) -> FormulaDates:
        """The own formula and the later ones that replace it (1.25.0)."""
        return FormulaDates(
            self.retail_factor, self.retail_surcharge, self.retail_changes, self.zone
        )

    @property
    def tariff_expected(self) -> bool:
        """Whether a network tariff was configured and must be priced in."""
        return self.tariff is not None or self._tariff_loader is not None

    async def _async_refresh_tariff(self, now: datetime) -> None:
        """Reload a published tariff table once per market day.

        A table covers the days ahead, so a failed reload is not urgent:
        the previous one keeps pricing them, and a day it does not cover
        has no rate at all rather than one from last week.
        """
        if self._tariff_loader is None:
            return
        today = now.astimezone(self.zone).date()
        if self._tariff_day == today and self.tariff is not None:
            return
        loaded = await self._tariff_loader(today)
        if loaded is None:
            return
        self.tariff = loaded
        self._tariff_day = today

    @property
    def plan_series(self) -> dict[str, Any] | None:
        """The price series the plans are built on, and priced in.

        With retail pricing enabled that is the retail series - the API's
        estimate, or the user's formula applied to the base series: it is
        what a planned hour actually costs the user. The estimate's markup
        is not a flat offset, so it can reorder the hours as well as change
        the saving; a formula keeps the order and changes the saving.
        """
        return self.retail_data if self.retail_pricing else self.price_series

    async def _async_load_plan_cache(self) -> dict[str, Any]:
        if self._plan_cache is None:
            stored = await self._plan_store.async_load()
            self._plan_cache = stored if isinstance(stored, dict) else {}
        return self._plan_cache

    async def _async_load_series_cache(self, now: datetime) -> dict[str, Any]:
        """Load today's retained price slots, discarding an earlier day."""
        if self._series_cache is None:
            stored = await self._series_store.async_load()
            self._series_cache = stored if isinstance(stored, dict) else {}

        local_day = now.astimezone(self.zone).date().isoformat()
        if self._series_cache.get("date") != local_day:
            self._series_cache = {"date": local_day, "series": {}}
            self._series_cache_dirty = True
        if not isinstance(self._series_cache.get("series"), dict):
            self._series_cache["series"] = {}
            self._series_cache_dirty = True
        return self._series_cache

    async def _async_retain_today(
        self, cache_key: str, fresh: dict[str, Any], now: datetime
    ) -> dict[str, Any]:
        """Prepend published slots that fell out of the API's rolling window.

        Only finished slots from the cache are retained. Current and future
        values always come from the fresh response, so a corrected price or a
        forecast replaced by day-ahead data cannot stay stale.
        """
        fresh_entries = fresh.get("entries")
        if not isinstance(fresh_entries, list):
            return fresh

        cache = await self._async_load_series_cache(now)
        series_cache = cache["series"]
        stored = series_cache.get(cache_key)
        retained: list[dict[str, Any]] = []
        if (
            isinstance(stored, dict)
            and stored.get("unit") == fresh.get("unit")
            and isinstance(stored.get("entries"), list)
        ):
            local_today = now.astimezone(self.zone).date()
            for entry in stored["entries"]:
                if not isinstance(entry, dict) or entry.get("source") == "forecast":
                    continue
                start = _series_timestamp(entry, "start")
                end = _series_timestamp(entry, "end")
                if (
                    start is not None
                    and end is not None
                    and start.astimezone(self.zone).date() == local_today
                    and end <= now
                ):
                    retained.append(entry)

        # Cached entries go first and fresh entries overwrite the same slot.
        # That makes the live API authoritative while preserving older slots
        # it no longer returns.
        merged = {
            _series_entry_key(entry): entry
            for entry in [*retained, *fresh_entries]
            if isinstance(entry, dict)
        }
        entries = sorted(merged.values(), key=_series_sort_key)
        result = {**fresh, "entries": entries}

        local_today = now.astimezone(self.zone).date()
        known_today = []
        for entry in entries:
            start = _series_timestamp(entry, "start")
            if (
                start is not None
                and start.astimezone(self.zone).date() == local_today
                and entry.get("source") != "forecast"
            ):
                known_today.append(entry)
        series_cache[cache_key] = {
            "unit": fresh.get("unit"),
            "entries": known_today,
        }
        self._series_cache_dirty = True
        return result

    async def _async_save_series_cache(self) -> None:
        """Persist retained slots only after this update changed the cache."""
        if self._series_cache_dirty and self._series_cache is not None:
            await self._series_store.async_save(self._series_cache)
            self._series_cache_dirty = False

    def _reference_basis(self, basis: str) -> str:
        """What the comparison was predicted with: prices and model.

        Without the model, a chart would show what the old model predicted
        as if the new one had. The current model adds nothing, so comparisons
        stored before the choice existed stay valid.
        """
        if self.forecast_model == FORECAST_MODEL_NEW:
            return f"{basis}|{FORECAST_MODEL_NEW}"
        return basis

    async def _async_capture_reference(
        self, cache_key: str, fresh: dict[str, Any], basis: str
    ) -> list[dict[str, Any]]:
        """Store a comparison separately from live prices and automation plans."""
        observed_at = dt_util.utcnow()
        if self._reference_cache is None:
            stored = await self._reference_store.async_load()
            self._reference_cache = stored if isinstance(stored, dict) else {}
        previous = self._reference_cache.get(cache_key)
        updated = update_reference(
            previous,
            fresh,
            now=observed_at,
            zone=self.zone,
            basis=self._reference_basis(basis),
            resolution=self.price_resolution,
        )
        if updated != previous:
            self._reference_cache[cache_key] = updated
            await self._reference_store.async_save(self._reference_cache)
        return reference_entries(updated)

    async def _async_get_plan(
        self,
        plan_key: str,
        window_start: datetime,
        window_end: datetime,
        count: int,
        entries: list[dict[str, Any]],
        available_from: datetime,
        now: datetime,
        dearest: bool = False,
    ) -> dict[str, Any] | None:
        """Return the plan for one block, computing and locking it once.

        Every subsequent call for the same block (same plan_key and window
        start) returns the exact hours picked the first time, even if the
        forecast has since changed - see planning.py for why that matters.

        The single exception is the day-ahead auction. A block that reached
        past the published prices was planned on a forecast, and the picks
        are only as good as that guess was; the integration's own quality
        figures put the cheapest window exactly right on 17 of 30 days. So
        once day-ahead prices cover the rest of the block, the hours that
        have not started yet are picked once more from the settled prices
        and the plan is marked settled, after which nothing moves it again.
        """
        cache = await self._async_load_plan_cache()
        cache_key = f"{plan_key}|{window_start.isoformat()}"
        cached = cache.get(cache_key)
        # Only the part of the block that is still ahead can be settled: the
        # price series starts at the present, so the hours a block has
        # already run through are simply not in it any more.
        settled = window_is_settled(entries, max(window_start, now), window_end)

        if cached is not None:
            plan = self._plan_from_cache(cached)
            if self._plan_is_settled(cached) or not settled:
                return plan
            resettled = self._resettle_plan(
                plan, count, window_start, window_end, entries, now, dearest
            )
            if resettled is None:
                return plan
            plan = resettled
        else:
            picker = select_most_expensive_hours if dearest else select_cheapest_hours
            plan = picker(
                entries, count, window_start, window_end, available_from
            )
            if plan is None:
                return None

        await self._async_store_plan(cache, cache_key, plan, settled=settled)
        return plan

    @staticmethod
    def _plan_from_cache(cached: Any) -> dict[str, Any]:
        # Plans cached before the block average was stored are a bare list.
        # They stay valid as plans - only the baseline is missing, and
        # recomputing it now could contradict the picks it would be shown
        # next to, so it stays absent for that block.
        if isinstance(cached, list):
            cached = {"hours": cached, "window_average_value": None}
        return {
            "hours": [
                {
                    "start": datetime.fromisoformat(hour["start"]),
                    "end": datetime.fromisoformat(hour["end"]),
                    "average_value": hour["average_value"],
                }
                for hour in cached.get("hours", [])
            ],
            "window_average_value": cached.get("window_average_value"),
        }

    @staticmethod
    def _plan_is_settled(cached: Any) -> bool:
        # A plan stored by a version that did not track this is left alone.
        # It was locked under the old rule, and re-picking it now would move
        # hours a running automation is already counting on.
        if not isinstance(cached, dict):
            return True
        return bool(cached.get("settled", True))

    @staticmethod
    def _resettle_plan(
        plan: dict[str, Any],
        count: int,
        window_start: datetime,
        window_end: datetime,
        entries: list[dict[str, Any]],
        now: datetime,
        dearest: bool = False,
    ) -> dict[str, Any] | None:
        """Re-pick the hours of a forecast-planned block that are still ahead.

        Hours that have already started stay exactly where they are, and
        they keep their slot in the count - an automation that is running
        right now must not be pulled out from under itself.

        The block baseline is recomputed along with the picks. It was built
        from the same forecast, so leaving it in place would compare settled
        picks against a guessed average.
        """
        kept = [hour for hour in plan["hours"] if hour["start"] <= now]
        remaining = count - len(kept)
        if remaining < 1:
            # Nothing left to move: the whole plan is already under way.
            return plan
        # Start the re-pick after the last kept hour so a running hour cannot
        # be picked a second time.
        pick_from = max([now] + [hour["end"] for hour in kept])
        picker = select_most_expensive_hours if dearest else select_cheapest_hours
        replan = picker(entries, remaining, window_start, window_end, pick_from)
        if replan is None:
            return None
        return {
            "hours": sorted(
                kept + replan["hours"], key=lambda hour: hour["start"]
            ),
            "window_average_value": replan["window_average_value"],
        }

    async def _async_store_plan(
        self,
        cache: dict[str, Any],
        cache_key: str,
        plan: dict[str, Any],
        settled: bool,
    ) -> None:
        cache[cache_key] = {
            "hours": [
                {
                    "start": hour["start"].isoformat(),
                    "end": hour["end"].isoformat(),
                    "average_value": hour["average_value"],
                }
                for hour in plan["hours"]
            ],
            "window_average_value": plan["window_average_value"],
            "settled": settled,
        }
        if len(cache) > _MAX_CACHED_PLANS:
            for stale_key in list(cache)[: len(cache) - _MAX_CACHED_PLANS]:
                del cache[stale_key]
        await self._plan_store.async_save(cache)

    @staticmethod
    def _co2_series_from(summary: dict[str, Any]) -> dict[str, Any] | None:
        """Lift the summary's CO2 slots into the same shape as a price series.

        Everything downstream - the series sensor, the planner - already
        speaks that shape, so CO2 needs no parallel code path.
        """
        entries = (summary.get("series") or {}).get("co2")
        if not isinstance(entries, list) or not entries:
            return None
        unit = (summary.get("co2") or {}).get("unit") or "gCO2/kWh"
        return {"unit": unit, "entries": entries}

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.utcnow()
        try:
            summary = await self.api.async_get_summary(include_series=True)
        except EnergyPriceForecastAuthError as err:
            # The key itself was refused - expired, revoked or mistyped. No
            # retry will change that, so Home Assistant asks the user for a
            # new one instead of showing unavailable entities.
            self.health.failure("summary", now, err)
            raise ConfigEntryAuthFailed(str(err)) from err
        except EnergyPriceForecastApiError as err:
            self.health.failure("summary", now, err)
            raise UpdateFailed(str(err)) from err
        self.health.success("summary", now)

        # A market without CO2 coverage returns no slots. Keeping the last
        # ones would be worse than showing nothing, so this clears.
        self.co2_series = self._co2_series_from(summary)

        if self.retail_source == RETAIL_SOURCE_ESTIMATE:
            # Retail pricing is a supplementary feature: a temporary failure
            # (for example the API not offering it for this market right
            # now) should not take the core price/CO2 sensors down with it.
            try:
                fresh_retail = await self.api.async_get_prices(
                    price_mode="retail", postal_code=self.postal_code
                )
                self.retail_data = await self._async_retain_today(
                    "retail", fresh_retail, now
                )
                self.retail_forecast_reference = await self._async_capture_reference(
                    "retail", fresh_retail, f"estimate|{self.postal_code}"
                )
                self.health.success("retail_series", now)
            except EnergyPriceForecastApiError as err:
                self.health.failure("retail_series", now, err)
                _LOGGER.warning("Retail price update failed: %s", err)
            try:
                self.retail_summary = await self.api.async_get_summary(
                    price_mode="retail", postal_code=self.postal_code
                )
                self.health.success("retail_summary", now)
            except EnergyPriceForecastApiError as err:
                self.health.failure("retail_summary", now, err)
                _LOGGER.warning("Retail summary update failed: %s", err)

        # The raw price series backs the price-series sensor (for charting,
        # e.g. with apexcharts-card), and the plans too unless retail
        # pricing is on. Fetched unconditionally: it is the forecast data
        # this integration exists to expose, not a niche add-on.
        fresh_prices = None
        try:
            fresh_prices = await self.api.async_get_prices(price_mode="base")
            self.api_price_series = await self._async_retain_today(
                "base", fresh_prices, now
            )
            self.price_series = self.api_price_series
            self.price_forecast_reference = await self._async_capture_reference(
                "base", fresh_prices, "base"
            )
            self.health.success("price_series", now)
        except EnergyPriceForecastApiError as err:
            self.health.failure("price_series", now, err)
            _LOGGER.warning("Price series update failed: %s", err)

        await self._async_save_series_cache()

        async with self._derive_lock:
            await self._async_apply_own_prices(now)
            await self._async_derive(summary, now, fresh_prices)
        return summary

    async def _async_apply_own_prices(self, now: datetime) -> None:
        """Mix the user's own price source into the API's series.

        Only forecast slots are replaced, and only where the source covers
        them fully; published slots of the API stay. Without a source, or
        when it cannot be read, the series is the API's unchanged - the
        status in the diagnostics says why.
        """
        if self.own_source is None or self.api_price_series is None:
            return
        unit = self.api_price_series.get("unit")
        slots = await self.own_source.async_read(unit, now)
        self._own_signature = signature(slots)
        merged, report = merge_own_prices(
            self.api_price_series,
            slots,
            now=now,
            zone=self.zone,
            step_minutes=60 if self.price_resolution == PRICE_RESOLUTION_HOURLY else 15,
            currency=series_currency(unit),
        )
        self.price_series = merged
        self.own_price_report = report.as_dict()

    @callback
    def async_listen_own_source(self) -> Callable[[], None] | None:
        """Mix new prices in as soon as the source has them.

        Tomorrow's prices arrive at the source around midday; waiting for
        the next API poll could cost half an hour. Only the mix and what is
        built on it are redone - no request goes to the API.
        """
        if self.own_source is None:
            return None
        return async_track_state_change_event(
            self.hass, [self.own_source.entity_id], self._async_own_source_changed
        )

    async def _async_own_source_changed(
        self, event: Event[EventStateChangedData]
    ) -> None:
        if self.data is None or self.api_price_series is None:
            return
        now = dt_util.utcnow()
        async with self._derive_lock:
            before = self._own_signature
            await self._async_apply_own_prices(now)
            if self._own_signature == before:
                return
            await self._async_derive(self.data, now, None)
        self.async_update_listeners()

    def _exchange_price_factor(self, now: datetime) -> float | None:
        """What one unit of the exchange price adds to the user's price.

        The factor of the own formula, or the VAT of the estimate. None when
        the estimate does not say: guessing would show a wrong certainty.
        """
        if self.retail_source == RETAIL_SOURCE_FORMULA:
            return self.formula_dates.at(now)[0]
        if self.retail_source == RETAIL_SOURCE_ESTIMATE:
            vat = ((self.retail_data or {}).get("assumptions") or {}).get("vat_percent")
            if isinstance(vat, bool) or not isinstance(vat, (int, float)):
                return None
            return 1 + vat / 100
        return 1.0

    async def _async_update_charge_advice(
        self, summary: dict[str, Any], now: datetime, plan_basis: str
    ) -> None:
        """Charge soon or wait, in the prices the plans are built on.

        A network charge that changes with the time of day is part of the
        difference between two windows but not of the forecast's error, so
        with one the certainty shown is on the careful side.
        """
        self.charge_advice = None
        series = self.plan_series
        table = usable_table(summary)
        factor = self._exchange_price_factor(now)
        if (
            self.forecast_model != FORECAST_MODEL_NEW
            or not series
            or table is None
            or table.get("unit") != series.get("unit")
            or not factor
            or factor <= 0
        ):
            return
        if self._advice_state is None:
            stored = await self._advice_store.async_load()
            self._advice_state = stored if isinstance(stored, dict) else {}
        # Other settings are another question: nothing is carried over.
        basis = f"{plan_basis}|{self.window_hours:g}|{self.max_wait_days}"
        state = State()
        if self._advice_state.get("basis") == basis:
            state = State.from_dict(self._advice_state)
        self.charge_advice, state = advise(
            Slots(series["entries"]),
            table,
            now.replace(second=0, microsecond=0),
            window_hours=self.window_hours,
            max_wait_days=self.max_wait_days,
            factor=factor,
            state=state,
        )
        fresh = {"basis": basis, **state.as_dict()}
        if fresh != self._advice_state:
            self._advice_state = fresh
            await self._advice_store.async_save(fresh)

    async def _async_derive(
        self,
        summary: dict[str, Any],
        now: datetime,
        fresh_prices: dict[str, Any] | None,
    ) -> None:
        """The retail formula and the plans, from the series as it stands."""
        if self.retail_source == RETAIL_SOURCE_FORMULA:
            # The formula needs no request of its own: it is applied to the
            # base series and summary this update already fetched. A failed
            # base series leaves the previous one in place, and with it the
            # previous retail series - the same as a failed estimate.
            await self._async_refresh_tariff(now)
            dates = self.formula_dates
            if self.tariff_expected and self.tariff is None:
                # A retail price without its network charge would be too
                # low in every hour, and the plans would be priced on it.
                # None says "not available", which the entities show.
                self.retail_data = None
                self.retail_summary = None
            else:
                self.retail_data = apply_to_series(
                    self.price_series,
                    self.retail_factor,
                    self.retail_surcharge,
                    self.tariff,
                    dates,
                )
                self.retail_summary = apply_to_summary(
                    summary,
                    self.retail_factor,
                    self.retail_surcharge,
                    self.tariff,
                    now,
                    dates,
                )
                if fresh_prices is not None:
                    fresh_formula = apply_to_series(
                        fresh_prices,
                        self.retail_factor,
                        self.retail_surcharge,
                        self.tariff,
                        dates,
                    )
                    self.retail_forecast_reference = await self._async_capture_reference(
                        "retail",
                        fresh_formula,
                        formula_plan_basis(
                            self.retail_factor,
                            self.retail_surcharge,
                            self.tariff,
                            dates,
                        ),
                    )

        # Plans are built on the series the user actually pays. With retail
        # pricing on, the spot price is neither what a planned hour costs nor
        # what it saves: the retail markup is not a flat offset, so it can in
        # principle reorder the hours, and it always compresses the saving -
        # against real data a 43% retail saving showed as 100% on spot.
        # Falling back to spot when a retail update failed would silently mix
        # the two, so the plan simply keeps its previous value until retail
        # data is back.
        plan_series = self.plan_series
        if self.retail_source == RETAIL_SOURCE_FORMULA:
            plan_price_mode = formula_plan_basis(
                self.retail_factor,
                self.retail_surcharge,
                self.tariff,
                self.formula_dates,
            )
        elif self.retail_source == RETAIL_SOURCE_ESTIMATE:
            # Every plan priced on the estimate was stored under "retail"
            # before the formula existed; keeping the word keeps those plans.
            plan_price_mode = "retail"
        else:
            plan_price_mode = "base"
        # A stored plan keeps its averages in the currency it was priced in,
        # so the currency belongs in its key: switching from EUR to CZK must
        # start a fresh plan rather than show a euro average next to koruna
        # prices. It is only added when a currency was actually asked for,
        # which keeps every key written before this option existed exactly
        # as it was - a changed key would re-pick a plan halfway through its
        # block. The picked hours do not move either way: the API converts a
        # whole response with one rate, and that keeps their order.
        plan_basis = (
            f"{plan_price_mode}|{self.currency}" if self.currency else plan_price_mode
        )

        await self._async_update_charge_advice(summary, now, plan_basis)

        if self.cheapest_hours_count > 0 and plan_series:
            window_start, window_end = fixed_repeating_window(
                now, self.cheapest_hours_start_hour, self.cheapest_hours_window_hours
            )
            plan = await self._async_get_plan(
                f"block|{plan_basis}|{self.cheapest_hours_count}|"
                f"{self.cheapest_hours_window_hours}|{self.cheapest_hours_start_hour}",
                window_start,
                window_end,
                self.cheapest_hours_count,
                plan_series["entries"],
                # Past hours of the current block need no coverage - only
                # gaps from now onward would make the plan unreliable.
                max(window_start, now),
                now,
            )
            self.cheapest_hours = plan["hours"] if plan else None
            self.cheapest_hours_window_average = (
                plan["window_average_value"] if plan else None
            )

        if self.weekend_hours_count > 0 and plan_series:
            window_start, window_end = fixed_weekend_window(now)
            plan = await self._async_get_plan(
                f"weekend|{plan_basis}|{self.weekend_hours_count}",
                window_start,
                window_end,
                self.weekend_hours_count,
                plan_series["entries"],
                # The weekend plan requires the *entire* Sat-Mon window to
                # be covered before it locks in, even hours before "now" -
                # so a plan built after a late reload is never partial.
                window_start,
                now,
            )
            self.weekend_hours = plan["hours"] if plan else None
            self.weekend_hours_window_average = (
                plan["window_average_value"] if plan else None
            )

        # The dearest hours are the same plan read from the other end: the
        # hours to keep a load out of, or to discharge a battery into. Same
        # block, same locking, same one-off correction when the prices settle.
        if self.expensive_hours_count > 0 and plan_series:
            window_start, window_end = fixed_repeating_window(
                now, self.cheapest_hours_start_hour, self.cheapest_hours_window_hours
            )
            plan = await self._async_get_plan(
                f"expensive|{plan_basis}|{self.expensive_hours_count}|"
                f"{self.cheapest_hours_window_hours}|{self.cheapest_hours_start_hour}",
                window_start,
                window_end,
                self.expensive_hours_count,
                plan_series["entries"],
                max(window_start, now),
                now,
                dearest=True,
            )
            self.expensive_hours = plan["hours"] if plan else None
            self.expensive_hours_window_average = (
                plan["window_average_value"] if plan else None
            )

        # The greenest hours share the block geometry with the cheapest ones -
        # same length, same anchor - but are picked on CO2 intensity. The
        # planner ranks whatever "value" it is handed, so this is the same
        # locking, the same coverage rule and the same one-off correction when
        # the numbers settle, applied to a different series.
        if self.greenest_hours_count > 0 and self.co2_series:
            window_start, window_end = fixed_repeating_window(
                now, self.cheapest_hours_start_hour, self.cheapest_hours_window_hours
            )
            plan = await self._async_get_plan(
                f"greenest|co2|{self.greenest_hours_count}|"
                f"{self.cheapest_hours_window_hours}|{self.cheapest_hours_start_hour}",
                window_start,
                window_end,
                self.greenest_hours_count,
                self.co2_series["entries"],
                max(window_start, now),
                now,
            )
            self.greenest_hours = plan["hours"] if plan else None
            self.greenest_hours_window_average = (
                plan["window_average_value"] if plan else None
            )
