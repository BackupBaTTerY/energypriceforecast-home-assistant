"""Sensor entities for Energy Price Forecast EU."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .charge_or_wait import ADVICE_CHARGE, ADVICE_WAIT, Window
from .const import (
    COMBINED_SCORE_SCALE,
    DOMAIN,
    FORECAST_MODEL_NEW,
    RETAIL_SOURCE_FORMULA,
)
from .coordinator import EnergyPriceForecastCoordinator
from .entity import EnergyPriceForecastEntity, QuarterHourStateRefreshMixin
from .news import (
    NEWS_INTERVAL,
    NewsError,
    NewsFeed,
    async_fetch_feed,
    attributes_of,
    feed_language,
    parse_feed,
    state_of,
)
from .planning import duration_weighted_mean
from .scoring import (
    CombinedScore,
    CombinedScoreSeries,
    combined_score_now,
    combined_score_series,
)


_LOGGER = logging.getLogger(__name__)


def _path(data: dict[str, Any], *parts: str) -> Any:
    value: Any = data
    for part in parts:
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _current_entry(
    series_data: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return the price entry covering now, then the nearest usable fallback.

    Works for any {"entries": [...]} payload from the prices endpoint,
    whether that's the retail series or the base price series.
    """
    entries = _path(series_data or {}, "entries") if series_data else None
    if not isinstance(entries, list) or not entries:
        return None
    now = datetime.now(timezone.utc)
    for entry in entries:
        start = _timestamp(entry.get("start"))
        end = _timestamp(entry.get("end"))
        if start is not None and end is not None and start <= now < end:
            return entry
    # raw_today now retains earlier slots. Falling back to entries[0] would
    # therefore report midnight when a response has a short gap around now.
    # Prefer the first upcoming slot; if the whole series is past, keep the
    # most recent value rather than the oldest one.
    upcoming = [
        (start, entry)
        for entry in entries
        if (start := _timestamp(entry.get("start"))) is not None and start > now
    ]
    if upcoming:
        return min(upcoming, key=lambda item: item[0])[1]
    return entries[-1]


def _live_price(coordinator: EnergyPriceForecastCoordinator) -> Any:
    """The price of the slot covering now, read from the cached series.

    The summary's own ``current_price`` was true when the API answered. By
    the next poll it describes a slot that has passed, which is what made
    this sensor lag behind the price series beside it. The series carries
    the same numbers and is cached anyway, so the value is simply read again
    at every slot boundary. The summary stays the fallback for a market
    whose series did not arrive.
    """
    value = (_current_entry(coordinator.price_series) or {}).get("value")
    if value is None:
        return _path(coordinator.data or {}, "flat", "current_price")
    return value


def _live_price_source(coordinator: EnergyPriceForecastCoordinator) -> Any:
    """Whether the price of this slot is published or still a forecast."""
    source = (_current_entry(coordinator.price_series) or {}).get("source")
    if not source:
        return _path(coordinator.data or {}, "flat", "current_price_source")
    return source


def _live_co2(coordinator: EnergyPriceForecastCoordinator) -> Any:
    """The CO2 intensity of the slot covering now.

    CO2 is published hourly where prices can be quarter-hourly, so this
    number changes on the hour - but it changes *on* the hour now, instead
    of whenever the next poll happens to fall.
    """
    value = (_current_entry(coordinator.co2_series) or {}).get("value")
    if value is None:
        return _path(coordinator.data or {}, "flat", "current_co2_g_kwh")
    return value


def _window_remaining(start_key: str, end_key: str, fallback_key: str):
    """Minutes left of a window, counted from the window's own end.

    The summary reports the remaining minutes as they stood when the API
    answered, and reports none at all while the window is not running. Both
    are reproduced here from the window's timestamps, which do not move
    between polls - so the countdown falls in quarter hours instead of
    jumping by whole poll intervals.

    Mind which window: the API counts down its *best* window, which is not
    always the one the start and end sensors beside it show.
    """

    def _value(data: dict[str, Any] | None) -> Any:
        flat = _path(data or {}, "flat") or {}
        start = _timestamp(flat.get(start_key))
        end = _timestamp(flat.get(end_key))
        if start is None or end is None:
            return flat.get(fallback_key)
        now = datetime.now(timezone.utc)
        if not start <= now < end:
            return None
        return round((end - now).total_seconds() / 60, 1)

    return _value


def _split_today_tomorrow(
    entries: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split published day-ahead entries into today's and tomorrow's, locally.

    Matches the raw_today/raw_tomorrow attribute convention used by the
    Nordpool integration, so existing apexcharts-card templates work
    with minimal changes. The API itself returns a rolling window starting
    at "now"; the coordinator retains today's published slots as they fall
    out of that window, so charts can keep drawing from local midnight.

    Forecast entries are left out on purpose, which also follows that
    convention: tomorrow stays empty until its day-ahead prices are
    published, rather than being filled with estimates. Including them
    would present modelled values as known prices, and would also make
    them appear twice on a chart - once here and once in raw_forecast,
    the second time starting before this series ends.
    """
    if not isinstance(entries, list):
        return [], []
    local_today = dt_util.now().date()
    local_tomorrow = local_today + timedelta(days=1)
    today: list[dict[str, Any]] = []
    tomorrow: list[dict[str, Any]] = []
    for entry in entries:
        start = _timestamp(entry.get("start"))
        if start is None:
            continue
        # Anything not explicitly forecast counts as known: an entry
        # without a source is treated the way it always has been.
        if entry.get("source") == "forecast":
            continue
        item = {
            "start": entry.get("start"),
            "end": entry.get("end"),
            "value": entry.get("value"),
        }
        local_date = dt_util.as_local(start).date()
        if local_date == local_today:
            today.append(item)
        elif local_date == local_tomorrow:
            tomorrow.append(item)
    return today, tomorrow


def _forecast_only(entries: Any) -> list[dict[str, Any]]:
    """Return only the entries beyond the published day-ahead window.

    The API marks each entry with source "day_ahead" or "forecast".
    raw_today/raw_tomorrow only ever cover the published day-ahead
    window (like Nordpool's convention), so they can never show the
    ML/weather-based forecast that starts once day-ahead coverage
    ends - typically from the day after tomorrow, with a longer
    horizon config or API key. This attribute exists to make that
    forecast portion chartable on its own.
    """
    if not isinstance(entries, list):
        return []
    return [
        {
            "start": entry.get("start"),
            "end": entry.get("end"),
            "value": entry.get("value"),
            # The range of the new model, so a card can draw it as a band.
            # The current model has none, and its slots stay as they were.
            **{
                field: entry[field]
                for field in ("value_low", "value_high")
                if entry.get(field) is not None
            },
            # Only on marked slots, so a card can colour them (1.18.0).
            **({"spike_possible": True} if entry.get("spike_possible") is True else {}),
        }
        for entry in entries
        if entry.get("source") == "forecast"
    ]


# The raw series attributes hold one entry per 15-minute slot across the
# whole horizon - at 120 hours that is far past the recorder's 16 KB per-state
# attribute limit, which makes it drop the attributes and log a warning on
# every update. They are meant to be read live (charts, templates), never
# from history, so keep them out of the database entirely.
_SERIES_ATTRIBUTES = frozenset({"raw_today", "raw_tomorrow", "raw_forecast"})
# data_updated moves with every successful request; recording it would add a
# history row per update for nothing a graph could show.
_PRICE_SERIES_ATTRIBUTES = _SERIES_ATTRIBUTES | {
    "raw_forecast_reference",
    "data_updated",
}


def _freshness_attributes(
    coordinator: EnergyPriceForecastCoordinator, source: str
) -> dict[str, Any]:
    """Whether this series is current, or the last good one kept after a failure.

    A failed request keeps the previous series on purpose - an hour-old
    forecast is still a forecast - so the entity stays available. These two
    attributes are how a card or an automation can still tell that it is old.
    """
    updated = coordinator.health.last_success(source)
    return {
        "data_status": coordinator.health.status(source),
        "data_updated": updated.isoformat() if updated is not None else None,
    }


def _forecast_attributes(
    coordinator: EnergyPriceForecastCoordinator, source: Any
) -> dict[str, Any]:
    """What the new model says about its own forecast, next to the series.

    ``forecast_stale`` is not ``data_status``: that one is about our last
    request, this one about the forecast behind it, which can be days old
    while every request succeeds. From ``limited_from`` on the forecast is
    only a rough price level. Nothing at all for the current model, whose
    answers carry none of this.
    """
    if coordinator.forecast_model != FORECAST_MODEL_NEW:
        return {}
    source = source if isinstance(source, dict) else {}
    return {
        "forecast_model": FORECAST_MODEL_NEW,
        "forecast_issued_at": source.get("issued_at"),
        "forecast_stale": source.get("stale"),
        "forecast_notice": source.get("notice"),
        "limited_from": source.get("limited_from"),
        "limited_notice": source.get("limited_notice"),
    }


def _price_attribution(series: dict[str, Any] | None) -> str | None:
    """Who published the prices in this series, as their licence asks for.

    The new model names the source in one field; without it nothing is shown.
    """
    value = _path(series or {}, "source", "day_ahead", "attribution")
    return value if isinstance(value, str) and value else None


# The emission assumptions are static for a model profile: the same ~1 KB
# would be written to the database on every single update, describing a
# value rather than being one.
_CO2_SERIES_ATTRIBUTES = _SERIES_ATTRIBUTES | {"assumptions"}


class _StickyUnitMixin:
    """Keep the last known unit when an update leaves the payload empty.

    Units are read out of the API payload, so a failed or partial update
    would otherwise flip them to None. Home Assistant reads that as a unit
    change and then permanently suppresses long-term statistics for the
    entity ("cannot be converted to the unit of previously compiled
    statistics") - a lasting consequence for a momentary outage.
    """

    _last_unit: str | None = None

    def _sticky_unit(self, unit: Any) -> str | None:
        if isinstance(unit, str) and unit:
            self._last_unit = unit
        return self._last_unit


def _share_percent(share: Any) -> float | None:
    """A share the API reports as 0..1, as a percentage for display."""
    if not isinstance(share, (int, float)) or isinstance(share, bool):
        return None
    return round(share * 100, 1)


def _day_statistics(
    today: list[dict[str, Any]], current: float | None
) -> dict[str, Any]:
    """Nordpool-style average/min/max over today's published prices.

    Named to match the Nordpool integration so its templates port over, but
    the scope genuinely differs and callers need to know it: the API does
    not look back past "now", so this covers today's *remaining* published
    hours, not the calendar day. Late in the evening that is a handful of
    hours, and once tomorrow's prices are out it says nothing about them.

    price_percent_to_average follows from that same window, so it answers
    "how does this hour compare with the rest of today" - which is the
    question worth asking anyway, since the past is not actionable.
    """
    values = [
        entry["value"]
        for entry in today
        if isinstance(entry.get("value"), (int, float))
    ]
    if not values:
        return {
            "average": None,
            "min": None,
            "max": None,
            "price_percent_to_average": None,
        }
    average = sum(values) / len(values)
    percent = None
    # Same reasoning as the plan saving sensor: a percentage of a zero or
    # negative baseline conveys nothing, and negative prices are routine.
    if current is not None and average > 0:
        percent = current / average * 100
    return {
        "average": round(average, 6),
        "min": min(values),
        "max": max(values),
        "price_percent_to_average": None if percent is None else round(percent, 1),
    }


def _combined_score(data: dict[str, Any]) -> float | None:
    """Rescale the combined window's ranking key into a readable score.

    The API ranks candidate windows by normalising price and CO2 across the
    horizon and averaging them, which yields 0 for the best window and 1 for
    the worst. Exposed unchanged, that number was read backwards by everyone
    who saw it: it is called a score, and a smaller score looked worse. This
    turns it the right way up and onto a 0-100 scale, so 100 is the best
    combination of price and CO2 on offer in the horizon.
    """
    raw = _path(data, "flat", "combined_window_score")
    if not isinstance(raw, (int, float)):
        return None
    return (1 - float(raw)) * COMBINED_SCORE_SCALE


def _next_planned_start(hours: list[dict[str, Any]] | None) -> datetime | None:
    """Start of the first planned hour that has not begun yet.

    A plan is a fixed list covering its whole block, so the first entry stays
    the first entry all block long. Reporting it as the "next" hour leaves the
    sensor pointing further and further into the past once that hour is over,
    which is both wrong and useless to an automation asking when the next
    cheap hour begins. Returns None once every planned hour has started - the
    plan for this block is then simply done.
    """
    if not hours:
        return None
    now = datetime.now(timezone.utc)
    # Plans are stored sorted by start, so the first future entry is the next.
    return next((hour["start"] for hour in hours if hour["start"] > now), None)


@dataclass(frozen=True, kw_only=True)
class EnergyPriceForecastSensorDescription(SensorEntityDescription):
    """Describe how a value is read from the summary."""

    value_fn: Callable[[dict[str, Any]], Any]
    unit_fn: Callable[[dict[str, Any]], str | None] | None = None
    # True for the values that describe this moment: they are re-read at
    # every slot boundary instead of only when the API is polled.
    follows_slots: bool = False
    # Set when the value comes from the cached series rather than from the
    # summary: the series knows which slot covers now, the summary only knew
    # which one covered the moment it was fetched.
    live_fn: Callable[[EnergyPriceForecastCoordinator], Any] | None = None


SENSORS: tuple[EnergyPriceForecastSensorDescription, ...] = (
    EnergyPriceForecastSensorDescription(
        key="current_price",
        translation_key="current_price",
        icon="mdi:cash",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=lambda data: _path(data, "flat", "current_price"),
        unit_fn=lambda data: _path(data, "flat", "current_price_unit"),
        follows_slots=True,
        live_fn=_live_price,
    ),
    EnergyPriceForecastSensorDescription(
        key="current_co2",
        translation_key="current_co2",
        icon="mdi:molecule-co2",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="gCO2/kWh",
        suggested_display_precision=1,
        value_fn=lambda data: _path(data, "flat", "current_co2_g_kwh"),
        follows_slots=True,
        live_fn=_live_co2,
    ),
    EnergyPriceForecastSensorDescription(
        key="cheapest_window_average_price",
        translation_key="cheapest_window_average_price",
        icon="mdi:cash-clock",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=lambda data: _path(data, "flat", "best_price_window_avg_price"),
        unit_fn=lambda data: _path(data, "flat", "current_price_unit"),
    ),
    EnergyPriceForecastSensorDescription(
        key="cheapest_window_start",
        translation_key="cheapest_window_start",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(
            _path(data, "flat", "best_price_window_start")
        ),
    ),
    EnergyPriceForecastSensorDescription(
        key="cheapest_window_end",
        translation_key="cheapest_window_end",
        icon="mdi:clock-end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "best_price_window_end")),
    ),
    EnergyPriceForecastSensorDescription(
        key="greenest_window_average_co2",
        translation_key="greenest_window_average_co2",
        icon="mdi:leaf-clock",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="gCO2/kWh",
        suggested_display_precision=1,
        value_fn=lambda data: _path(data, "flat", "best_co2_window_avg_g_co2_kwh"),
    ),
    EnergyPriceForecastSensorDescription(
        key="greenest_window_start",
        translation_key="greenest_window_start",
        icon="mdi:leaf-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "best_co2_window_start")),
    ),
    EnergyPriceForecastSensorDescription(
        key="greenest_window_end",
        translation_key="greenest_window_end",
        icon="mdi:leaf-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "best_co2_window_end")),
    ),
    EnergyPriceForecastSensorDescription(
        key="combined_window_start",
        translation_key="combined_window_start",
        icon="mdi:scale-balance",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "combined_window_start")),
    ),
    EnergyPriceForecastSensorDescription(
        key="combined_window_end",
        translation_key="combined_window_end",
        icon="mdi:scale-balance",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "combined_window_end")),
    ),
    EnergyPriceForecastSensorDescription(
        key="cheapest_window_remaining",
        translation_key="cheapest_window_remaining",
        icon="mdi:timer-sand",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        follows_slots=True,
        value_fn=_window_remaining(
            "best_price_window_start",
            "best_price_window_end",
            "cheapest_window_remaining_minutes",
        ),
    ),
    EnergyPriceForecastSensorDescription(
        key="greenest_window_remaining",
        translation_key="greenest_window_remaining",
        icon="mdi:timer-sand",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        follows_slots=True,
        value_fn=_window_remaining(
            "best_co2_window_start",
            "best_co2_window_end",
            "greenest_window_remaining_minutes",
        ),
    ),
    EnergyPriceForecastSensorDescription(
        key="price_source",
        translation_key="price_source",
        icon="mdi:database-check",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _path(data, "flat", "current_price_source"),
        follows_slots=True,
        live_fn=_live_price_source,
    ),
    EnergyPriceForecastSensorDescription(
        key="allowed_horizon",
        translation_key="allowed_horizon",
        icon="mdi:clock-check-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda data: _path(data, "meta", "allowed_horizon_hours"),
    ),
    EnergyPriceForecastSensorDescription(
        key="used_horizon",
        translation_key="used_horizon",
        icon="mdi:clock-fast",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda data: _path(data, "meta", "used_horizon_hours"),
    ),
    EnergyPriceForecastSensorDescription(
        key="api_key_state",
        translation_key="api_key_state",
        icon="mdi:key-check",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _path(data, "meta", "api_key_state"),
    ),
    EnergyPriceForecastSensorDescription(
        key="last_update",
        translation_key="last_update",
        icon="mdi:update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: _timestamp(data.get("generated_at")),
    ),
)


RETAIL_WINDOW_SENSORS: tuple[EnergyPriceForecastSensorDescription, ...] = (
    EnergyPriceForecastSensorDescription(
        key="retail_cheapest_window_average_price",
        translation_key="retail_cheapest_window_average_price",
        icon="mdi:cash-clock",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=lambda data: _path(data, "flat", "best_price_window_avg_price"),
        unit_fn=lambda data: _path(data, "flat", "current_price_unit"),
    ),
    EnergyPriceForecastSensorDescription(
        key="retail_cheapest_window_start",
        translation_key="retail_cheapest_window_start",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(
            _path(data, "flat", "best_price_window_start")
        ),
    ),
    EnergyPriceForecastSensorDescription(
        key="retail_cheapest_window_end",
        translation_key="retail_cheapest_window_end",
        icon="mdi:clock-end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _timestamp(_path(data, "flat", "best_price_window_end")),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors from one config entry."""
    coordinator: EnergyPriceForecastCoordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        EnergyPriceForecastSensor(coordinator, entry, description)
        for description in SENSORS
    ]
    entities.append(EnergyPriceForecastPriceSeriesSensor(coordinator, entry))
    entities.append(EnergyPriceForecastCo2SeriesSensor(coordinator, entry))
    entities.append(EnergyPriceForecastCombinedScoreSensor(coordinator, entry))
    entities.append(EnergyPriceForecastCombinedScoreNowSensor(coordinator, entry))
    entities.append(EnergyPriceForecastQualitySensor(coordinator, entry))
    entities.append(EnergyPriceForecastAccuracySensor(coordinator, entry))
    entities.append(EnergyPriceForecastCheaperDaySensor(coordinator, entry))
    entities.append(EnergyPriceForecastNewsSensor(coordinator, entry))
    # The hit rates behind it were measured for the new model only.
    if coordinator.forecast_model == FORECAST_MODEL_NEW:
        entities.append(EnergyPriceForecastChargeOrWaitSensor(coordinator, entry))
    else:
        # Switched back: do not leave a dead entity behind.
        registry = er.async_get(hass)
        if entity_id := registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_charge_or_wait"
        ):
            registry.async_remove(entity_id)
    if coordinator.retail_pricing:
        entities.append(EnergyPriceForecastRetailPriceSensor(coordinator, entry))
        entities.extend(
            EnergyPriceForecastRetailWindowSensor(coordinator, entry, description)
            for description in RETAIL_WINDOW_SENSORS
        )
    if coordinator.cheapest_hours_count > 0:
        entities.append(EnergyPriceForecastCheapestHoursSensor(coordinator, entry))
        entities.append(EnergyPriceForecastPlanAveragePriceSensor(coordinator, entry))
        entities.append(EnergyPriceForecastPlanSavingSensor(coordinator, entry))
    if coordinator.weekend_hours_count > 0:
        entities.append(EnergyPriceForecastWeekendHoursSensor(coordinator, entry))
        entities.append(
            EnergyPriceForecastWeekendPlanAveragePriceSensor(coordinator, entry)
        )
        entities.append(EnergyPriceForecastWeekendPlanSavingSensor(coordinator, entry))
    if coordinator.expensive_hours_count > 0:
        entities.append(EnergyPriceForecastExpensiveHoursSensor(coordinator, entry))
        entities.append(
            EnergyPriceForecastExpensivePlanAveragePriceSensor(coordinator, entry)
        )
        entities.append(
            EnergyPriceForecastExpensivePlanSurchargeSensor(coordinator, entry)
        )
    if coordinator.greenest_hours_count > 0:
        entities.append(EnergyPriceForecastGreenestHoursSensor(coordinator, entry))
        entities.append(
            EnergyPriceForecastGreenestPlanAverageCo2Sensor(coordinator, entry)
        )
        entities.append(
            EnergyPriceForecastGreenestPlanSavingSensor(coordinator, entry)
        )
    async_add_entities(entities)


class EnergyPriceForecastSensor(
    QuarterHourStateRefreshMixin,
    _StickyUnitMixin,
    EnergyPriceForecastEntity,
    SensorEntity,
):
    """One sensor backed by the shared summary response."""

    entity_description: EnergyPriceForecastSensorDescription

    def __init__(
        self,
        coordinator: EnergyPriceForecastCoordinator,
        entry: ConfigEntry,
        description: EnergyPriceForecastSensorDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    def _follows_slot_boundaries(self) -> bool:
        return self.entity_description.follows_slots

    @property
    def native_value(self) -> Any:
        description = self.entity_description
        if description.live_fn is not None:
            return description.live_fn(self.coordinator)
        return description.value_fn(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.unit_fn is not None:
            return self._sticky_unit(self.entity_description.unit_fn(self.coordinator.data))
        return self.entity_description.native_unit_of_measurement


class EnergyPriceForecastRetailWindowSensor(
    _StickyUnitMixin, EnergyPriceForecastEntity, SensorEntity
):
    """One cheapest-window value read from the retail-mode summary.

    Only created when retail pricing was enabled. The base window
    sensors (EnergyPriceForecastSensor with the SENSORS descriptions)
    always reflect spot prices, because coordinator.data is always a
    base-mode summary - this mirrors those, but backed by
    coordinator.retail_summary, so "cheapest window" reflects what the
    window actually costs on the configured retail tariff, not the
    underlying spot price.
    """

    entity_description: EnergyPriceForecastSensorDescription

    def __init__(
        self,
        coordinator: EnergyPriceForecastCoordinator,
        entry: ConfigEntry,
        description: EnergyPriceForecastSensorDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.retail_summary is not None

    @property
    def native_value(self) -> Any:
        if self.coordinator.retail_summary is None:
            return None
        return self.entity_description.value_fn(self.coordinator.retail_summary)

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.coordinator.retail_summary is None:
            return self._sticky_unit(None)
        if self.entity_description.unit_fn is not None:
            return self._sticky_unit(
                self.entity_description.unit_fn(self.coordinator.retail_summary)
            )
        return self.entity_description.native_unit_of_measurement


class EnergyPriceForecastRetailPriceSensor(
    QuarterHourStateRefreshMixin,
    _StickyUnitMixin,
    EnergyPriceForecastEntity,
    SensorEntity,
):
    """Current retail (all-in) electricity price.

    Only created when a retail source was chosen during setup: the API's
    assumption-based estimate, or the user's own formula applied to the base
    series. Backed by coordinator.retail_data rather than the shared summary
    response, and it says in its attributes which of the two it shows.
    State mirrors the current retail price; raw_today/raw_tomorrow
    attributes carry the full retail series, same shape as
    EnergyPriceForecastPriceSeriesSensor but with retail values.
    raw_forecast carries the entries beyond published day-ahead
    coverage, i.e. the actual ML/weather-based forecast.
    """

    _attr_translation_key = "retail_current_price"
    _attr_icon = "mdi:cash-multiple"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = _PRICE_SERIES_ATTRIBUTES

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "retail_current_price")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.retail_data is not None

    @property
    def native_value(self) -> Any:
        current = _current_entry(self.coordinator.retail_data)
        return current.get("value") if current else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._sticky_unit(_path(self.coordinator.retail_data or {}, "unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        entries = _path(self.coordinator.retail_data or {}, "entries")
        today, tomorrow = _split_today_tomorrow(entries)
        return {
            "raw_today": today,
            "raw_tomorrow": tomorrow,
            "raw_forecast": _forecast_only(entries),
            "raw_forecast_reference": self.coordinator.retail_forecast_reference,
            **_day_statistics(today, self.native_value),
            **self._source_attributes(),
            # A formula is computed from the base series, so it is exactly as
            # fresh as that; the estimate is a request of its own.
            **_freshness_attributes(
                self.coordinator,
                "price_series"
                if self.coordinator.retail_source == RETAIL_SOURCE_FORMULA
                else "retail_series",
            ),
            **_forecast_attributes(
                self.coordinator, _path(self.coordinator.retail_data or {}, "source")
            ),
        }

    @property
    def attribution(self) -> str | None:
        return _price_attribution(self.coordinator.retail_data)

    def _source_attributes(self) -> dict[str, Any]:
        """Where the price comes from, and with a formula, which one."""
        coordinator = self.coordinator
        if coordinator.retail_source == RETAIL_SOURCE_FORMULA:
            # The formula of today, not the first one ever entered: with a
            # "valid from" date the numbers in use change by themselves.
            dates = coordinator.formula_dates
            now = dt_util.utcnow()
            factor, surcharge = dates.at(now)
            attributes: dict[str, Any] = {
                "retail_source": RETAIL_SOURCE_FORMULA,
                "formula_factor": factor,
                "formula_surcharge": surcharge,
            }
            upcoming = dates.upcoming(now.astimezone(dates.zone).date())
            if upcoming:
                attributes["formula_changes"] = [
                    change.as_dict() for change in upcoming
                ]
            if coordinator.tariff_expected:
                # What the network costs right now, without VAT - the number
                # to hold against the price sheet when the retail price looks
                # off. None while a published table could not be loaded.
                tariff = coordinator.tariff
                attributes["network_charge_now"] = (
                    tariff.rate_at(dt_util.utcnow()) if tariff is not None else None
                )
            return attributes
        return {"retail_source": coordinator.retail_source}


class EnergyPriceForecastPriceSeriesSensor(
    QuarterHourStateRefreshMixin,
    _StickyUnitMixin,
    EnergyPriceForecastEntity,
    SensorEntity,
):
    """Raw price forecast series for charting and custom automations.

    Always created (unlike the other optional sensors): forecasting the
    price series is this integration's core purpose, not a niche
    add-on. State mirrors the current market price; raw_today/
    raw_tomorrow attributes carry the full series, and raw_forecast
    carries the entries beyond published day-ahead coverage - the
    actual ML/weather-based forecast, richer with a longer configured
    horizon. Backed by coordinator.price_series rather than the shared
    summary response.
    """

    _attr_translation_key = "price_series"
    _attr_icon = "mdi:chart-line"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = _PRICE_SERIES_ATTRIBUTES

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "price_series")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.price_series is not None

    @property
    def native_value(self) -> Any:
        current = _current_entry(self.coordinator.price_series)
        return current.get("value") if current else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._sticky_unit(_path(self.coordinator.price_series or {}, "unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        entries = _path(self.coordinator.price_series or {}, "entries")
        today, tomorrow = _split_today_tomorrow(entries)
        return {
            "raw_today": today,
            "raw_tomorrow": tomorrow,
            "raw_forecast": _forecast_only(entries),
            "raw_forecast_reference": self.coordinator.price_forecast_reference,
            **_day_statistics(today, self.native_value),
            **_freshness_attributes(self.coordinator, "price_series"),
            **_forecast_attributes(
                self.coordinator, _path(self.coordinator.price_series or {}, "source")
            ),
        }

    @property
    def attribution(self) -> str | None:
        return _price_attribution(self.coordinator.price_series)


class EnergyPriceForecastCheapestHoursSensor(
    QuarterHourStateRefreshMixin, EnergyPriceForecastEntity, SensorEntity
):
    """Start of the next of the N cheapest upcoming hours.

    The hours may be non-contiguous, unlike the API's single best
    continuous window. Only created when a positive hour count was
    configured. Backed by coordinator.cheapest_hours.
    """

    _attr_translation_key = "cheapest_hours_next_start"
    _attr_icon = "mdi:sort-clock-ascending"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"hours"})

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "cheapest_hours_next_start")

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.cheapest_hours)

    @property
    def native_value(self) -> Any:
        return _next_planned_start(self.coordinator.cheapest_hours)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hours = self.coordinator.cheapest_hours or []
        return {
            "hours": [
                {
                    "start": hour["start"].isoformat(),
                    "end": hour["end"].isoformat(),
                    "average_value": round(hour["average_value"], 4),
                }
                for hour in hours
            ],
        }


class EnergyPriceForecastChargeOrWaitSensor(EnergyPriceForecastEntity, SensorEntity):
    """Charge within the next 24 hours, or wait for a cheaper window (2.1.0).

    Only with the new forecast model. The rule is in charge_or_wait.py. The
    saving shown is what waiting really brought in similar cases, not the
    larger difference the forecast promises.
    """

    _attr_translation_key = "charge_or_wait"
    _attr_icon = "mdi:ev-station"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [ADVICE_CHARGE, ADVICE_WAIT]

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "charge_or_wait")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.charge_advice is not None

    @property
    def native_value(self) -> Any:
        advice = self.coordinator.charge_advice
        return advice.advice if advice else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        advice = self.coordinator.charge_advice
        if advice is None:
            return {}
        unit = (self.coordinator.plan_series or {}).get("unit")
        energy = self.coordinator.charge_energy_kwh

        def window(prefix: str, value: Window | None) -> dict[str, Any]:
            return {
                f"{prefix}start": value.start.isoformat() if value else None,
                f"{prefix}end": value.end.isoformat() if value else None,
                f"{prefix}average_price": round(value.average, 4) if value else None,
            }

        return {
            **window("", advice.window),
            "certainty_percent": (
                round(advice.hit_rate * 100) if advice.hit_rate is not None else None
            ),
            "expected_saving": (
                round(advice.saving, 4) if advice.saving is not None else None
            ),
            "unit": unit,
            "expected_saving_total": (
                round(advice.saving * energy, 2)
                if advice.saving is not None and energy
                else None
            ),
            "currency": str(unit).split("/")[0] if unit else None,
            "energy_kwh": energy or None,
            "wait_until_at_most": (
                advice.deadline.isoformat() if advice.deadline else None
            ),
            "reason": advice.reason,
        }


class EnergyPriceForecastQualitySensor(
    _StickyUnitMixin, EnergyPriceForecastEntity, SensorEntity
):
    """How far off the cheapest-window forecast has been lately.

    The API replays its own frozen forecast against the day-ahead prices
    that were later published, for the same window length this entry
    requests, and reports what picking the forecast's window cost over
    picking the one that turned out cheapest. The state is that extra cost,
    so it is a number in the market's own currency that can be followed over
    weeks - a rising line means the forecast is getting worse.

    It covers the single contiguous price window only: not the
    cheapest-hours plan, not the CO2 windows, and not retail pricing - the
    API reports price_basis "base" even for a retail request, because the
    replay runs on spot prices.
    """

    _attr_translation_key = "forecast_quality"
    _attr_icon = "mdi:target"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "forecast_quality")

    @property
    def _quality(self) -> dict[str, Any] | None:
        """The price-window block, or None when the API reports none."""
        quality = _path(self.coordinator.data, "forecast_quality")
        if not isinstance(quality, dict) or not quality.get("available"):
            return None
        window = quality.get("price_window")
        return window if isinstance(window, dict) else None

    @property
    def available(self) -> bool:
        return super().available and self._quality is not None

    @property
    def native_value(self) -> Any:
        window = self._quality
        return window.get("mean_extra_cost") if window else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        window = self._quality or {}
        return self._sticky_unit(window.get("mean_extra_cost_unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        window = self._quality
        if window is None:
            # Surface why there is no figure, so a card can say so rather
            # than looking broken.
            quality = _path(self.coordinator.data, "forecast_quality")
            reason = quality.get("error") if isinstance(quality, dict) else None
            return {"error": reason}

        days = window.get("evaluated_days")
        def _percent(count: Any) -> float | None:
            if not isinstance(count, int) or not isinstance(days, int) or days <= 0:
                return None
            return round(count / days * 100, 1)

        return {
            "window_hours": window.get("window_hours"),
            "price_basis": window.get("price_basis"),
            "evaluated_days": days,
            "exact_hit_days": window.get("exact_hit_days"),
            "within_one_hour_days": window.get("within_one_hour_days"),
            # Precomputed so a template card does not have to divide, and
            # cannot divide by zero on a market with no evaluated days.
            "exact_hit_percent": _percent(window.get("exact_hit_days")),
            "within_one_hour_percent": _percent(window.get("within_one_hour_days")),
            "period_start": window.get("period_start"),
            "period_end": window.get("period_end"),
            "error": None,
        }


class EnergyPriceForecastAccuracySensor(
    _StickyUnitMixin, EnergyPriceForecastEntity, SensorEntity
):
    """By how much each hour of the frozen forecast missed the real price.

    The forecast-quality sensor next to this one asks about a decision: did
    the forecast point at the window that turned out cheapest. This one asks
    about the numbers themselves, hour by hour, over the last 30 days. The
    two can disagree in both directions - a window can be picked correctly
    from prices that are all too high, and every price can be close while
    the cheapest window is still missed - so neither replaces the other.

    The state is the mean absolute error in the market's own currency.
    """

    _unrecorded_attributes = frozenset({"by_day"})
    _attr_translation_key = "forecast_accuracy"
    _attr_icon = "mdi:chart-bell-curve"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "forecast_accuracy")

    @property
    def _accuracy(self) -> dict[str, Any] | None:
        block = _path(self.coordinator.data, "hourly_accuracy")
        if not isinstance(block, dict) or not block.get("available"):
            return None
        return block

    @property
    def available(self) -> bool:
        return super().available and self._accuracy is not None

    @property
    def native_value(self) -> Any:
        block = self._accuracy
        return block.get("mean_abs_error") if block else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._sticky_unit((self._accuracy or {}).get("unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        block = self._accuracy
        if block is None:
            raw = _path(self.coordinator.data, "hourly_accuracy")
            return {"error": raw.get("error") if isinstance(raw, dict) else None}
        return {
            **self._by_day(),
            "median_abs_error": block.get("median_abs_error"),
            "p90_abs_error": block.get("p90_abs_error"),
            # The API decides what "close" means; a card should print the
            # threshold rather than assume it stays at two and four cents.
            "primary_threshold": block.get("primary_threshold"),
            "within_primary_percent": _share_percent(
                block.get("within_primary_share")
            ),
            "secondary_threshold": block.get("secondary_threshold"),
            "within_secondary_percent": _share_percent(
                block.get("within_secondary_share")
            ),
            "pearson_r": block.get("pearson_r"),
            "sample_count": block.get("sample_count"),
            "period_start": block.get("period_start"),
            "period_end": block.get("period_end"),
            "error": None,
        }

    def _by_day(self) -> dict[str, Any]:
        """The error one to nine days ahead, which only the new model reports.

        ``by_day_preliminary`` stays true until the API has seen enough days
        to stand by the figures.
        """
        report = _path(self.coordinator.data, "accuracy_by_day")
        if not isinstance(report, dict) or not report.get("available"):
            return {}
        days = report.get("days")
        return {
            "by_day": [
                {
                    "day": day.get("day"),
                    "mean_abs_error": day.get("mean_abs_error"),
                    "same_hour_last_week": day.get(
                        "mean_abs_error_same_hour_last_week"
                    ),
                    "rough_level_only": day.get("rough_level_only"),
                }
                for day in (days if isinstance(days, list) else [])
                if isinstance(day, dict)
            ],
            "by_day_preliminary": not report.get("ready"),
        }


class EnergyPriceForecastCheaperDaySensor(EnergyPriceForecastEntity, SensorEntity):
    """How often "today or tomorrow" pointed at the cheaper of the two days.

    For loads that can wait a day - the washing machine, the car on a long
    weekend - this is the question the forecast really answers. The API
    replays each pair of days and checks whether the day it recommended held
    the cheaper window. The state is that share in percent.

    Until the API's own ``ready`` flag turns true - thirty pairs, about a
    month - the state stays unknown while the attributes count the pairs so
    far. A share out of a handful of days moves by tens of points with a
    single wrong day, and an automation reading it would act on noise.
    """

    _attr_translation_key = "cheaper_day_decision"
    _attr_icon = "mdi:calendar-check"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "cheaper_day_decision")

    @property
    def _decision(self) -> dict[str, Any] | None:
        block = _path(self.coordinator.data, "cheaper_day_decision")
        if not isinstance(block, dict) or not block.get("available"):
            return None
        return block

    @property
    def available(self) -> bool:
        return super().available and self._decision is not None

    @property
    def native_value(self) -> Any:
        block = self._decision
        if not block or not block.get("ready"):
            return None
        return _share_percent(block.get("correct_day_share"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        block = self._decision
        if block is None:
            raw = _path(self.coordinator.data, "cheaper_day_decision")
            return {"error": raw.get("error") if isinstance(raw, dict) else None}
        return {
            "ready": bool(block.get("ready")),
            "evaluated_pairs": block.get("evaluated_pairs"),
            "minimum_ready_pairs": block.get("minimum_ready_pairs"),
            "correct_day_count": block.get("correct_day_count"),
            "wrong_day_count": block.get("wrong_day_count"),
            # "Near optimal" counts the days the other day would have been
            # cheaper by so little that choosing it hardly mattered.
            "near_optimal_percent": _share_percent(block.get("near_optimal_share")),
            "mean_regret": block.get("mean_regret"),
            "mean_regret_when_wrong": block.get("mean_regret_when_wrong"),
            "median_regret_when_wrong": block.get("median_regret_when_wrong"),
            # What waiting was worth, counting the times it backfired.
            "wait_decision_count": block.get("wait_decision_count"),
            "wait_paid_off_count": block.get("wait_paid_off_count"),
            "wait_backfired_count": block.get("wait_backfired_count"),
            "mean_saving_when_waiting": block.get("mean_saving_when_waiting"),
            "median_saving_when_waiting": block.get("median_saving_when_waiting"),
            "unit": block.get("unit"),
            "comparison_horizon_hours": block.get("comparison_horizon_hours"),
            "window_hours": block.get("window_hours"),
            "period_start": block.get("period_start"),
            "period_end": block.get("period_end"),
            "error": None,
        }


class _PlanStatisticSensor(_StickyUnitMixin, EnergyPriceForecastEntity, SensorEntity):
    """Base for the numbers that say what a locked plan is worth.

    Both values come from the plan itself, so they are as fixed as the plan
    is: they are computed once when the block's hours are picked and do not
    move afterwards. A figure that drifted while the plan stayed put would
    be worse than none at all.
    """

    _hours_attribute = "cheapest_hours"
    _window_average_attribute = "cheapest_hours_window_average"
    # Which series the plan was picked from, so the unit can never describe a
    # different series than the value.
    _series_attribute = "plan_series"

    @property
    def _hours(self) -> list[dict[str, Any]] | None:
        return getattr(self.coordinator, self._hours_attribute)

    @property
    def _window_average(self) -> float | None:
        return getattr(self.coordinator, self._window_average_attribute)

    @property
    def _plan_average(self) -> float | None:
        return duration_weighted_mean(self._hours or [])

    @property
    def available(self) -> bool:
        return super().available and bool(self._hours)


class EnergyPriceForecastPlanAveragePriceSensor(_PlanStatisticSensor):
    """What the hours this plan picked cost on average."""

    _attr_translation_key = "cheapest_hours_average_price"
    _attr_icon = "mdi:cash-check"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, self._attr_translation_key)

    @property
    def native_value(self) -> Any:
        return self._plan_average

    @property
    def native_unit_of_measurement(self) -> str | None:
        series = getattr(self.coordinator, self._series_attribute) or {}
        return self._sticky_unit(_path(series, "unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"window_average_value": self._window_average}


class EnergyPriceForecastPlanSavingSensor(_PlanStatisticSensor):
    """How far below the block's own average the plan lands, in percent.

    The comparison is against the whole block, not against some notional
    tariff: it answers "what did picking these hours gain over running at an
    arbitrary time in the same period", which is the only saving this
    integration can state without knowing anything about consumption.
    """

    _attr_translation_key = "cheapest_hours_saving"
    _attr_icon = "mdi:piggy-bank"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, self._attr_translation_key)

    @property
    def native_value(self) -> Any:
        window_average = self._window_average
        plan_average = self._plan_average
        if window_average is None or plan_average is None:
            return None
        # Percentages of a zero or negative baseline are not wrong so much
        # as meaningless - "40% cheaper than -0.001 EUR/kWh" tells nobody
        # anything. Negative prices are normal here, so this is not a
        # theoretical case.
        if window_average <= 0:
            return None
        return (window_average - plan_average) / window_average * 100

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "plan_average_value": self._plan_average,
            "window_average_value": self._window_average,
        }


class EnergyPriceForecastWeekendPlanAveragePriceSensor(
    EnergyPriceForecastPlanAveragePriceSensor
):
    """Average price of the weekend plan's picked hours."""

    _attr_translation_key = "weekend_hours_average_price"
    _hours_attribute = "weekend_hours"
    _window_average_attribute = "weekend_hours_window_average"


class EnergyPriceForecastWeekendPlanSavingSensor(EnergyPriceForecastPlanSavingSensor):
    """How far below the weekend block's average its plan lands."""

    _attr_translation_key = "weekend_hours_saving"
    _hours_attribute = "weekend_hours"
    _window_average_attribute = "weekend_hours_window_average"


class EnergyPriceForecastExpensivePlanAveragePriceSensor(
    EnergyPriceForecastPlanAveragePriceSensor
):
    """Average price of the hours the dearest plan picked."""

    _attr_translation_key = "expensive_hours_average_price"
    _attr_icon = "mdi:cash-remove"
    _hours_attribute = "expensive_hours"
    _window_average_attribute = "expensive_hours_window_average"


class EnergyPriceForecastExpensivePlanSurchargeSensor(_PlanStatisticSensor):
    """How far above the block's own average the dearest hours land.

    The mirror of the saving: it says what staying out of these hours is
    worth, measured against running at an arbitrary time in the same block.
    Withheld on a zero or negative block average for the same reason - a
    percentage of nothing describes nothing.
    """

    _attr_translation_key = "expensive_hours_surcharge"
    _attr_icon = "mdi:trending-up"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 1
    _hours_attribute = "expensive_hours"
    _window_average_attribute = "expensive_hours_window_average"

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, self._attr_translation_key)

    @property
    def native_value(self) -> Any:
        window_average = self._window_average
        plan_average = self._plan_average
        if window_average is None or plan_average is None or window_average <= 0:
            return None
        return (plan_average - window_average) / window_average * 100

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "plan_average_value": self._plan_average,
            "window_average_value": self._window_average,
        }


class EnergyPriceForecastWeekendHoursSensor(
    QuarterHourStateRefreshMixin, EnergyPriceForecastEntity, SensorEntity
):
    """Start of the next of the N cheapest hours in this weekend's plan.

    A separate, independently-locked plan for the fixed Saturday 00:00 -
    Monday 00:00 block (see planning.fixed_weekend_window), for loads
    that are specifically flexible on weekends, e.g. EV charging. Only
    created when a positive weekend hour count was configured. Backed by
    coordinator.weekend_hours.
    """

    _attr_translation_key = "weekend_hours_next_start"
    _attr_icon = "mdi:calendar-weekend"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"hours"})

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "weekend_hours_next_start")

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.weekend_hours)

    @property
    def native_value(self) -> Any:
        return _next_planned_start(self.coordinator.weekend_hours)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hours = self.coordinator.weekend_hours or []
        return {
            "hours": [
                {
                    "start": hour["start"].isoformat(),
                    "end": hour["end"].isoformat(),
                    "average_value": round(hour["average_value"], 4),
                }
                for hour in hours
            ],
        }


class EnergyPriceForecastCombinedScoreSensor(
    EnergyPriceForecastEntity, SensorEntity
):
    """How good the best price-and-CO2 compromise in the horizon is, 0-100.

    Deprecated in 1.5.0. In a solar market the cheapest and the cleanest
    window are nearly always the same midday hours, so this sat at 100: it
    measures whether the two disagree, not how good any moment is. The
    combined score for now replaces it.

    The API searches the horizon for the window that is the best compromise
    between a low price and low CO2 intensity, weighting the two equally. It
    ranks candidates by normalising both against the horizon's own spread and
    averaging them, which produces 0 for the winner and 1 for the worst
    candidate. That raw key used to be the state of this sensor, and it was
    unreadable three times over: smaller was better under the name "score",
    it carried no unit, and being relative to the current horizon's spread it
    could not be compared across days.

    The state is now that key turned the right way up on a 0-100 scale, so
    100 is the best compromise available. It stays relative to the horizon -
    that is what the API computes - so it answers "how good is today's best
    compromise window" and not "is today better than yesterday". The window
    it describes, and what it actually costs and emits, are the attributes,
    and they are the numbers to act on.
    """

    _attr_translation_key = "combined_window_score"
    _attr_icon = "mdi:scale-balance"
    # New installs no longer get it. Existing ones keep it, so no automation
    # breaks before it is removed in 2.0.
    _attr_entity_registry_enabled_default = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "combined_window_score")

    @property
    def native_value(self) -> Any:
        return _combined_score(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        window = _path(
            self.coordinator.data, "combined", "best_window_next_horizon"
        )
        window = window if isinstance(window, dict) else {}
        return {
            "window_start": window.get("start"),
            "window_end": window.get("end"),
            "window_hours": window.get("duration_hours"),
            "average_price_value": window.get("average_price_value"),
            "average_co2_g_kwh": window.get("average_co2_g_kwh"),
            # The 0-1 ranking key the state is derived from, kept so nothing
            # is lost for anyone who was reading the old value.
            "raw_score": window.get("score"),
            "method": window.get("method"),
        }


def _rounded(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


class EnergyPriceForecastCombinedScoreNowSensor(
    QuarterHourStateRefreshMixin, EnergyPriceForecastEntity, SensorEntity
):
    """How good the present is against the published hours ahead, 0-100.

    The number reads as a share: 80 means the current slot stands better than
    80% of the slots ahead, on price and CO2 intensity together. The ranking
    itself lives in scoring.py. This entity asks for it at every quarter hour,
    because the slot being scored changes between polls.

    It scores what the user pays: the retail series when retail pricing is on,
    the same series the plans are built on.
    """

    _attr_translation_key = "combined_score_now"
    _attr_icon = "mdi:scale-balance"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _unrecorded_attributes = frozenset({"score_series"})

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "combined_score_now")

    def _result(self) -> CombinedScore | None:
        prices = self.coordinator.plan_series or {}
        co2 = self.coordinator.co2_series or {}
        return combined_score_now(
            prices.get("entries"), co2.get("entries"), dt_util.utcnow()
        )

    def _series(self) -> CombinedScoreSeries | None:
        prices = self.coordinator.plan_series or {}
        co2 = self.coordinator.co2_series or {}
        return combined_score_series(
            prices.get("entries"), co2.get("entries"), dt_util.utcnow()
        )

    @property
    def available(self) -> bool:
        return super().available and self._result() is not None

    @property
    def native_value(self) -> float | None:
        result = self._result()
        return None if result is None else round(result.score, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        series = self._series()
        if series is None:
            return {}
        present = series.points[0]
        hours = (series.reference_end - series.reference_start).total_seconds() / 3600
        return {
            "price_part": round(present.price_part, 3),
            "co2_part": _rounded(present.co2_part, 3),
            # How much of today's ranking comes from CO2 at all: 0 in a hydro
            # grid whose CO2 barely moves, where this is a price score.
            "co2_share_percent": (
                None if series.co2_share is None else round(100 * series.co2_share)
            ),
            "price_spread": round(series.price_spread, 4),
            "price_unit": (self.coordinator.plan_series or {}).get("unit"),
            "co2_spread_g_kwh": _rounded(series.co2_spread, 1),
            "reference_start": series.reference_start.isoformat(),
            "reference_end": series.reference_end.isoformat(),
            "reference_hours": round(hours, 2),
            "score_series": [
                {
                    "start": point.start.isoformat(),
                    "end": point.end.isoformat(),
                    "value": round(point.score, 1),
                }
                for point in series.points
            ],
        }


class EnergyPriceForecastCo2SeriesSensor(
    QuarterHourStateRefreshMixin,
    _StickyUnitMixin,
    EnergyPriceForecastEntity,
    SensorEntity,
):
    """Raw CO2 intensity series for charting, mirroring the price series.

    Until this existed, CO2 had a current value and a best window but no way
    to draw it, while the price side had a full series - so every dashboard
    built from this integration was a price dashboard. Same attribute names
    as the price series, so an existing apexcharts card only needs its entity
    swapped.

    CO2 is published hourly, where prices can be quarter-hourly. If the API
    does not mark CO2 slots as forecast, everything lands in raw_today and
    raw_tomorrow and raw_forecast stays empty - the same convention the price
    series follows for an entry that does not say what it is.
    """

    _attr_translation_key = "co2_series"
    _attr_icon = "mdi:molecule-co2"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _unrecorded_attributes = _CO2_SERIES_ATTRIBUTES

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "co2_series")

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.co2_series is not None

    @property
    def native_value(self) -> Any:
        current = _current_entry(self.coordinator.co2_series)
        return current.get("value") if current else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._sticky_unit(_path(self.coordinator.co2_series or {}, "unit"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        entries = _path(self.coordinator.co2_series or {}, "entries")
        today, tomorrow = _split_today_tomorrow(entries)
        return {
            "raw_today": today,
            "raw_tomorrow": tomorrow,
            "raw_forecast": _forecast_only(entries),
            # Which emission factors produced these numbers, and for each one
            # whether it is a published median or a project stand-in. Passed
            # through as the API sends it: this integration must not restate
            # figures it does not compute.
            "assumptions": _path(self.coordinator.data, "co2", "assumptions"),
            **_day_statistics(today, self.native_value),
            **_forecast_attributes(
                self.coordinator, _path(self.coordinator.data, "source", "co2")
            ),
        }


class EnergyPriceForecastExpensiveHoursSensor(
    QuarterHourStateRefreshMixin, EnergyPriceForecastEntity, SensorEntity
):
    """Start of the next of the N dearest upcoming hours.

    The cheapest-hours plan read from the other end: the hours to keep a load
    out of, or to discharge a battery into. Same block, same locking, same
    refusal to publish a partial plan. Only created when a positive count was
    configured. Backed by coordinator.expensive_hours.
    """

    _attr_translation_key = "expensive_hours_next_start"
    _attr_icon = "mdi:cash-clock"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"hours"})

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "expensive_hours_next_start")

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.expensive_hours)

    @property
    def native_value(self) -> Any:
        return _next_planned_start(self.coordinator.expensive_hours)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "hours": [
                {
                    "start": hour["start"].isoformat(),
                    "end": hour["end"].isoformat(),
                    "average_value": round(hour["average_value"], 6),
                }
                for hour in self.coordinator.expensive_hours or []
            ],
        }


class EnergyPriceForecastGreenestHoursSensor(
    QuarterHourStateRefreshMixin, EnergyPriceForecastEntity, SensorEntity
):
    """Start of the next of the N cleanest upcoming hours.

    The CO2 counterpart of the cheapest-hours plan: same block, same locking,
    same refusal to publish a partial plan - picked on grid CO2 intensity
    instead of price. Only created when a positive greenest-hour count was
    configured. Backed by coordinator.greenest_hours.
    """

    _attr_translation_key = "greenest_hours_next_start"
    _attr_icon = "mdi:leaf-circle-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"hours"})

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "greenest_hours_next_start")

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.greenest_hours)

    @property
    def native_value(self) -> Any:
        return _next_planned_start(self.coordinator.greenest_hours)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        hours = self.coordinator.greenest_hours or []
        return {
            "hours": [
                {
                    "start": hour["start"].isoformat(),
                    "end": hour["end"].isoformat(),
                    "average_value": round(hour["average_value"], 1),
                }
                for hour in hours
            ],
        }


class EnergyPriceForecastGreenestPlanAverageCo2Sensor(
    EnergyPriceForecastPlanAveragePriceSensor
):
    """Average CO2 intensity of the hours the greenest plan picked."""

    _attr_translation_key = "greenest_hours_average_co2"
    _attr_icon = "mdi:leaf"
    _attr_suggested_display_precision = 1
    _hours_attribute = "greenest_hours"
    _window_average_attribute = "greenest_hours_window_average"
    _series_attribute = "co2_series"


class EnergyPriceForecastGreenestPlanSavingSensor(
    EnergyPriceForecastPlanSavingSensor
):
    """How far below the block's average CO2 intensity the plan lands.

    Same comparison as the price saving: against running at an arbitrary time
    in the same block, not against a national average or a claim about
    avoided emissions. CO2 intensity is never negative, so unlike the price
    version this one has no zero-baseline case to withhold.
    """

    _attr_translation_key = "greenest_hours_saving"
    _attr_icon = "mdi:leaf-circle"
    _hours_attribute = "greenest_hours"
    _window_average_attribute = "greenest_hours_window_average"
    _series_attribute = "co2_series"


class EnergyPriceForecastNewsSensor(
    EnergyPriceForecastEntity, RestoreEntity, SensorEntity
):
    """The newest message of the Energy Price Forecast EU news (1.24.0).

    New models and markets, larger outages and their repair: the same notes
    the website shows under Updates, in the language of this Home Assistant
    instance (English where a note has no translation). The state is the
    title of the newest note; the attributes carry its text, its link and the
    five notes before it, so a Markdown card can show them.

    The feed is a static file on the website, read every three hours and
    only re-downloaded when it changed. It has nothing to do with the
    market, so the sensor ignores the forecast's own polling, and it is off
    until someone turns it on: nobody gets messages they did not ask for.
    The last note is restored after a restart, so an automation that sends
    new notes to a phone does not fire again for an old one.
    """

    _attr_translation_key = "news"
    _attr_icon = "mdi:newspaper-variant-outline"
    _attr_entity_registry_enabled_default = False
    # Texts and the list of earlier notes are for cards, not for history.
    _unrecorded_attributes = frozenset(
        {"tag", "summary", "details", "url", "url_label", "language", "source", "items"}
    )

    def __init__(
        self, coordinator: EnergyPriceForecastCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator, entry, "news")
        self._entry = entry
        self._feed: NewsFeed | None = None
        self._etag: str | None = None
        self._etag_language: str | None = None
        self._restored: tuple[str, dict[str, Any]] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.attributes.get("news_id"):
            self._restored = (last.state, dict(last.attributes))
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._async_scheduled_refresh, NEWS_INTERVAL
            )
        )
        self._entry.async_create_background_task(
            self.hass, self.async_refresh_news(), f"{DOMAIN} news feed"
        )

    async def _async_scheduled_refresh(self, _now: datetime) -> None:
        await self.async_refresh_news()

    async def async_refresh_news(self) -> None:
        """Read the feed; on any failure keep the note shown so far."""
        language = feed_language(self.hass.config.language)
        etag = self._etag if language == self._etag_language else None
        try:
            payload, etag = await async_fetch_feed(
                async_get_clientsession(self.hass), language, etag
            )
            if payload is not None:
                self._feed = parse_feed(payload)
        except NewsError as err:
            _LOGGER.debug("News feed not updated: %s", err)
            return
        self._etag, self._etag_language = etag, language
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        if self._feed is not None and self._feed.latest is not None:
            return True
        return self._restored is not None

    @property
    def native_value(self) -> str | None:
        if self._feed is not None and self._feed.latest is not None:
            return state_of(self._feed)
        return self._restored[0] if self._restored else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._feed is not None and self._feed.latest is not None:
            return attributes_of(self._feed)
        return dict(self._restored[1]) if self._restored else {}
