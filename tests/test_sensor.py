"""Integration tests for the sensor/binary_sensor platforms."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.energypriceforecast.sensor import (
    EnergyPriceForecastCombinedScoreNowSensor,
    EnergyPriceForecastCombinedScoreSensor,
    _combined_score,
    _current_entry,
    _day_statistics,
    _next_planned_start,
)

DOMAIN = "energypriceforecast"

SUMMARY_PAYLOAD = {
    "api_version": "v1",
    "format": "home-assistant-summary",
    "generated_at": "2026-08-08T03:00:00Z",
    "country": "DE",
    "flat": {
        "current_price": 0.21,
        "current_price_unit": "EUR/kWh",
        "current_co2_g_kwh": 320.5,
        "best_price_window_avg_price": 0.15,
        "best_price_window_start": "2026-08-08T04:00:00Z",
        "best_price_window_end": "2026-08-08T08:00:00Z",
        "best_co2_window_avg_g_co2_kwh": 250.0,
        "best_co2_window_start": "2026-08-08T04:00:00Z",
        "best_co2_window_end": "2026-08-08T08:00:00Z",
        "combined_window_score": 0.2,
        "is_cheapest_window_now": False,
        "is_greenest_window_now": True,
    },
    "meta": {
        "allowed_horizon_hours": 48,
        "used_horizon_hours": 48,
        "api_key_state": "missing",
    },
}


async def _setup_entry(
    hass,
    extra_data: dict | None = None,
    price_entries: list[dict] | None = None,
    retail_summary_payload: dict | None = None,
    summary_extra: dict | None = None,
    price_series_source: dict | None = None,
    before_setup=None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="DE",
        data={
            "market": "DE",
            "horizon_hours": 48,
            "window_hours": 4,
            "update_interval_minutes": 30,
            "cheapest_hours_count": 0,
            "retail_source": "off",
            **(extra_data or {}),
        },
    )
    entry.add_to_hass(hass)
    if before_setup is not None:
        before_setup(entry)

    prices_payload = {
        "format": "home-assistant-prices",
        "country": "DE",
        "currency": "EUR",
        "unit": "EUR/kWh",
        "entries": price_entries
        if price_entries is not None
        else [
            {"start": "2026-08-08T04:00:00Z", "end": "2026-08-08T05:00:00Z", "value": 0.1}
        ],
    }
    if price_series_source is not None:
        prices_payload["source"] = price_series_source

    summary = {**SUMMARY_PAYLOAD, **(summary_extra or {})}

    async def _summary_side_effect(
        price_mode="base", postal_code=None, include_series=False
    ):
        if price_mode == "retail":
            return retail_summary_payload or summary
        return summary

    with (
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_summary",
            new=AsyncMock(side_effect=_summary_side_effect),
        ),
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_prices",
            new=AsyncMock(return_value=prices_payload),
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    return entry


def _state_for_unique_id(hass, entry: MockConfigEntry, unique_id_suffix: str):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{unique_id_suffix}"
    ) or registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_{unique_id_suffix}"
    )
    assert entity_id is not None, f"no entity registered for {unique_id_suffix}"
    return hass.states.get(entity_id)


def _plan(*hours: int) -> list[dict]:
    return [
        {
            "start": datetime(2026, 8, 29, hour, tzinfo=timezone.utc),
            "end": datetime(2026, 8, 29, hour + 1, tzinfo=timezone.utc),
            "average_value": 0.1,
        }
        for hour in hours
    ]


def test_next_planned_start_skips_hours_that_already_began(freezer) -> None:
    """The sensor must advance through the plan, not stick to its first entry.

    A plan covers its whole block, so returning hours[0] left a "next
    cheapest hour" sensor pointing further into the past with every hour
    that elapsed - it read "9 hours ago" by mid-block.
    """
    freezer.move_to("2026-08-29T12:00:00+00:00")

    assert _next_planned_start(_plan(8, 14, 20)) == datetime(
        2026, 8, 29, 14, tzinfo=timezone.utc
    )


def test_next_planned_start_is_none_once_the_plan_is_done(freezer) -> None:
    """All hours started: there is no next one, so report nothing."""
    freezer.move_to("2026-08-29T22:00:00+00:00")

    assert _next_planned_start(_plan(8, 14, 20)) is None


def test_next_planned_start_without_a_plan() -> None:
    assert _next_planned_start(None) is None
    assert _next_planned_start([]) is None


def test_day_statistics_over_todays_published_hours() -> None:
    today = [{"value": 0.10}, {"value": 0.30}, {"value": 0.20}]

    stats = _day_statistics(today, current=0.30)

    assert stats["average"] == pytest.approx(0.20)
    assert stats["min"] == 0.10
    assert stats["max"] == 0.30
    assert stats["price_percent_to_average"] == pytest.approx(150.0)


def test_day_statistics_skip_the_percentage_on_a_non_positive_average() -> None:
    """Negative prices are routine here, and a percentage of them says nothing."""
    today = [{"value": -0.02}, {"value": 0.01}]

    stats = _day_statistics(today, current=-0.02)

    assert stats["average"] == pytest.approx(-0.005)
    assert stats["price_percent_to_average"] is None


def test_day_statistics_without_data() -> None:
    stats = _day_statistics([], current=0.1)

    assert stats == {
        "average": None,
        "min": None,
        "max": None,
        "price_percent_to_average": None,
    }


def test_current_entry_uses_the_next_slot_when_retained_history_has_a_gap(
    freezer,
) -> None:
    """A missing current slot must not make the sensor jump back to midnight."""
    freezer.move_to("2026-08-08T10:20:00+00:00")
    series = {
        "entries": [
            {
                "start": "2026-08-08T00:00:00Z",
                "end": "2026-08-08T00:15:00Z",
                "value": 0.10,
            },
            {
                "start": "2026-08-08T10:30:00Z",
                "end": "2026-08-08T10:45:00Z",
                "value": 0.30,
            },
        ]
    }

    assert _current_entry(series)["value"] == pytest.approx(0.30)


async def test_core_sensors_are_created_without_optional_features(hass) -> None:
    """Only the always-on entities exist when retail/cheapest-hours are off."""
    entry = await _setup_entry(hass)

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    unique_ids = {e.unique_id for e in entries}

    assert f"{entry.entry_id}_current_price" in unique_ids
    assert f"{entry.entry_id}_cheapest_window_active" in unique_ids
    assert f"{entry.entry_id}_price_series" in unique_ids
    assert f"{entry.entry_id}_retail_current_price" not in unique_ids
    assert f"{entry.entry_id}_cheapest_hours_next_start" not in unique_ids
    assert f"{entry.entry_id}_is_in_cheapest_hours" not in unique_ids
    assert f"{entry.entry_id}_weekend_hours_next_start" not in unique_ids
    assert f"{entry.entry_id}_is_in_weekend_hours" not in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_average_price" not in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_start" not in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_end" not in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_active" not in unique_ids


async def test_plan_saving_sensors_report_what_the_plan_gained(hass, freezer) -> None:
    """The plan's average and its distance from the block average, end to end."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:00:00+00:00")
    # A four-hour block priced 0.10 / 0.20 / 0.30 / 0.40. Picking the two
    # cheapest gives 0.15 against a block average of 0.25 - 40% below it.
    entries = [
        {
            "start": f"2026-08-08T{hour:02d}:00:00Z",
            "end": f"2026-08-08T{hour + 1:02d}:00:00Z",
            "value": value,
            "source": "day_ahead",
        }
        for hour, value in enumerate([0.10, 0.20, 0.30, 0.40])
    ]

    entry = await _setup_entry(
        hass,
        extra_data={"cheapest_hours_count": 2, "cheapest_hours_window_hours": 4},
        price_entries=entries,
    )

    average = _state_for_unique_id(hass, entry, "cheapest_hours_average_price")
    assert float(average.state) == pytest.approx(0.15)
    assert average.attributes["window_average_value"] == pytest.approx(0.25)

    saving = _state_for_unique_id(hass, entry, "cheapest_hours_saving")
    assert float(saving.state) == pytest.approx(40.0)
    assert saving.attributes["unit_of_measurement"] == "%"


async def test_plan_is_priced_on_retail_when_the_estimate_is_on(
    hass, freezer
) -> None:
    """With retail enabled the plan must cost and save in retail terms.

    Pricing the plan on spot while the user pays retail overstates the
    saving badly: the markup is a large, roughly fixed addition, so the same
    hours look far cheaper relative to a spot baseline than to the price
    actually billed. Against live data a real 43% came out as 100%.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:00:00+00:00")

    def series(values):
        return [
            {
                "start": f"2026-08-08T{hour:02d}:00:00Z",
                "end": f"2026-08-08T{hour + 1:02d}:00:00Z",
                "value": value,
                "source": "day_ahead",
            }
            for hour, value in enumerate(values)
        ]

    # Same shape, shifted by a 0.20 markup: identical picks, but the plan
    # average and the saving both have to follow the retail numbers.
    base = series([0.10, 0.20, 0.30, 0.40])
    retail = series([0.30, 0.40, 0.50, 0.60])

    async def _prices(price_mode="base", postal_code=None):
        return {
            "format": "home-assistant-prices",
            "country": "DE",
            "unit": "EUR/kWh",
            "entries": retail if price_mode == "retail" else base,
        }

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="DE",
        data={
            "market": "DE",
            "horizon_hours": 48,
            "window_hours": 4,
            "update_interval_minutes": 30,
            "retail_source": "estimate",
            "postal_code": "10115",
            "cheapest_hours_count": 2,
            "cheapest_hours_window_hours": 4,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_summary",
            new=AsyncMock(return_value=SUMMARY_PAYLOAD),
        ),
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_prices",
            new=AsyncMock(side_effect=_prices),
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    average = _state_for_unique_id(hass, entry, "cheapest_hours_average_price")
    # (0.30 + 0.40) / 2 on retail, not (0.10 + 0.20) / 2 on spot.
    assert float(average.state) == pytest.approx(0.35)
    assert average.attributes["window_average_value"] == pytest.approx(0.45)

    saving = _state_for_unique_id(hass, entry, "cheapest_hours_saving")
    # 22.2% against the retail baseline - on spot the same hours would have
    # claimed 40%.
    assert float(saving.state) == pytest.approx(22.2, abs=0.1)


async def test_saving_sensors_are_absent_without_a_plan(hass) -> None:
    entry = await _setup_entry(hass)

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    assert f"{entry.entry_id}_cheapest_hours_average_price" not in unique_ids
    assert f"{entry.entry_id}_cheapest_hours_saving" not in unique_ids
    # The window countdowns come from the summary and are always created.
    assert f"{entry.entry_id}_cheapest_window_remaining" in unique_ids
    assert f"{entry.entry_id}_greenest_window_remaining" in unique_ids


FORECAST_QUALITY = {
    "available": True,
    "error": None,
    "price_window": {
        "window_hours": 4,
        "price_basis": "base",
        "evaluated_days": 30,
        "exact_hit_days": 17,
        "within_one_hour_days": 28,
        "mean_extra_cost": 0.001459,
        "mean_extra_cost_unit": "EUR/kWh",
        "period_start": "2026-08-02",
        "period_end": "2026-08-31",
    },
}


async def test_forecast_quality_sensor_reports_the_extra_cost(hass) -> None:
    """State is the extra cost; the hit counts ride along as attributes."""
    entry = await _setup_entry(
        hass, summary_extra={"forecast_quality": FORECAST_QUALITY}
    )

    state = _state_for_unique_id(hass, entry, "forecast_quality")

    assert float(state.state) == pytest.approx(0.001459)
    assert state.attributes["unit_of_measurement"] == "EUR/kWh"
    assert state.attributes["exact_hit_days"] == 17
    assert state.attributes["within_one_hour_days"] == 28
    assert state.attributes["evaluated_days"] == 30
    assert state.attributes["window_hours"] == 4
    assert state.attributes["price_basis"] == "base"
    # Precomputed so a card never has to divide - and never divides by zero.
    assert state.attributes["exact_hit_percent"] == pytest.approx(56.7)
    assert state.attributes["within_one_hour_percent"] == pytest.approx(93.3)


async def test_forecast_quality_sensor_is_unavailable_without_a_figure(hass) -> None:
    """A market with too little history must show nothing, not a zero."""
    entry = await _setup_entry(
        hass,
        summary_extra={
            "forecast_quality": {
                "available": False,
                "error": "insufficient_history",
                "price_window": None,
            }
        },
    )

    state = _state_for_unique_id(hass, entry, "forecast_quality")

    assert state.state == "unavailable"


async def test_forecast_quality_sensor_survives_a_missing_block(hass) -> None:
    """An API that does not send the block at all must not break the entity."""
    entry = await _setup_entry(hass)

    state = _state_for_unique_id(hass, entry, "forecast_quality")

    assert state.state == "unavailable"


async def test_current_price_sensor_reflects_summary_value(hass) -> None:
    """Without a price series the summary's own number and unit are what the
    sensor shows - see the slot tests at the end of this file for the usual
    way round, where the series decides."""
    entry = await _setup_entry(hass, price_entries=[])

    state = _state_for_unique_id(hass, entry, "current_price")

    assert state.state == "0.21"
    assert state.attributes["unit_of_measurement"] == "EUR/kWh"


async def test_greenest_window_binary_sensor_is_on(hass, freezer) -> None:
    """Inside the window the flag is on - and the time has to be said now,
    because the flag is worked out from the window's own hours rather than
    taken from the summary, where it is as old as the last poll."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T05:00:00+00:00")

    entry = await _setup_entry(hass)

    state = _state_for_unique_id(hass, entry, "greenest_window_active")

    assert state.state == "on"


async def test_cheapest_window_binary_sensor_is_off(hass, freezer) -> None:
    """And outside it, off - here an hour before the window starts."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T03:00:00+00:00")

    entry = await _setup_entry(hass)

    state = _state_for_unique_id(hass, entry, "cheapest_window_active")

    assert state.state == "off"


async def test_price_series_sensor_splits_today_and_tomorrow(hass, freezer) -> None:
    """raw_today/raw_tomorrow only include entries matching the local calendar date."""
    # The test hass instance does not default to UTC, so the "local calendar
    # date" being tested here would otherwise depend on that default.
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T10:00:00+00:00")
    entries = [
        {"start": "2026-08-08T11:00:00Z", "end": "2026-08-08T12:00:00Z", "value": 0.11},
        {"start": "2026-08-08T23:00:00Z", "end": "2026-08-09T00:00:00Z", "value": 0.12},
        {"start": "2026-08-09T05:00:00Z", "end": "2026-08-09T06:00:00Z", "value": 0.13},
    ]

    entry = await _setup_entry(hass, price_entries=entries)

    state = _state_for_unique_id(hass, entry, "price_series")

    assert [item["value"] for item in state.attributes["raw_today"]] == [0.11, 0.12]
    assert [item["value"] for item in state.attributes["raw_tomorrow"]] == [0.13]


async def test_price_series_sensor_exposes_forecast_only_entries(hass, freezer) -> None:
    """raw_forecast contains only entries whose source is "forecast", any date."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T10:00:00+00:00")
    entries = [
        {
            "start": "2026-08-08T11:00:00Z",
            "end": "2026-08-08T12:00:00Z",
            "value": 0.11,
            "source": "day_ahead",
        },
        {
            "start": "2026-08-09T05:00:00Z",
            "end": "2026-08-09T06:00:00Z",
            "value": 0.13,
            "source": "day_ahead",
        },
        {
            "start": "2026-08-10T05:00:00Z",
            "end": "2026-08-10T06:00:00Z",
            "value": 0.15,
            "source": "forecast",
        },
    ]

    entry = await _setup_entry(hass, price_entries=entries)

    state = _state_for_unique_id(hass, entry, "price_series")

    assert [item["value"] for item in state.attributes["raw_forecast"]] == [0.15]
    # forecast entries beyond tomorrow must not leak into raw_today/raw_tomorrow
    assert [item["value"] for item in state.attributes["raw_tomorrow"]] == [0.13]


@pytest.mark.parametrize("retail_source,suffix", [
    ("off", "price_series"), ("estimate", "retail_current_price"),
    ("formula", "retail_current_price"),
])
async def test_price_sensor_exposes_saved_reference(hass, freezer, retail_source, suffix):
    freezer.move_to("2026-08-08T10:00:00+00:00")
    forecast = {"start": "2026-08-09T10:00:00Z", "end": "2026-08-09T10:15:00Z",
                "value": 0.1, "source": "forecast"}
    entry = await _setup_entry(hass, extra_data={
        "retail_source": retail_source, "postal_code": "10115",
        "retail_factor": 1.19, "retail_surcharge": 0.1,
    }, price_entries=[forecast])
    state = _state_for_unique_id(hass, entry, suffix)
    reference = state.attributes["raw_forecast_reference"]
    assert len(reference) == 1
    assert reference[0]["value"] == (0.219 if retail_source == "formula" else 0.1)
    assert reference[0]["captured_at"] == "2026-08-08T10:00:00+00:00"

    from custom_components.energypriceforecast.sensor import (
        EnergyPriceForecastPriceSeriesSensor, EnergyPriceForecastRetailPriceSensor,
    )
    for cls in (EnergyPriceForecastPriceSeriesSensor, EnergyPriceForecastRetailPriceSensor):
        assert "raw_forecast_reference" in cls._unrecorded_attributes


async def test_forecast_entries_stay_out_of_raw_today_and_tomorrow(
    hass, freezer
) -> None:
    """Tomorrow stays empty until its day-ahead prices are published.

    Before this was enforced, a day whose day-ahead was not out yet had its
    forecast entries land in raw_tomorrow as well as raw_forecast. A chart
    then drew them once as "known day-ahead" and once as forecast - and
    because the forecast series starts before raw_tomorrow ends, joining
    the two series sent the line backwards in time, drawing a flat stretch
    across the overlap.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T10:00:00+00:00")
    entries = [
        {
            "start": "2026-08-08T11:00:00Z",
            "end": "2026-08-08T12:00:00Z",
            "value": 0.11,
            "source": "day_ahead",
        },
        {
            "start": "2026-08-09T05:00:00Z",
            "end": "2026-08-09T06:00:00Z",
            "value": 0.13,
            "source": "forecast",
        },
    ]

    entry = await _setup_entry(hass, price_entries=entries)

    state = _state_for_unique_id(hass, entry, "price_series")

    assert [item["value"] for item in state.attributes["raw_today"]] == [0.11]
    assert state.attributes["raw_tomorrow"] == []
    assert [item["value"] for item in state.attributes["raw_forecast"]] == [0.13]


async def test_entries_without_a_source_still_count_as_known(hass, freezer) -> None:
    """Only an explicit "forecast" is excluded, not an unlabelled entry."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T10:00:00+00:00")
    entries = [
        {"start": "2026-08-08T11:00:00Z", "end": "2026-08-08T12:00:00Z", "value": 0.11},
        {"start": "2026-08-09T05:00:00Z", "end": "2026-08-09T06:00:00Z", "value": 0.13},
    ]

    entry = await _setup_entry(hass, price_entries=entries)

    state = _state_for_unique_id(hass, entry, "price_series")

    assert [item["value"] for item in state.attributes["raw_today"]] == [0.11]
    assert [item["value"] for item in state.attributes["raw_tomorrow"]] == [0.13]


async def test_retail_price_sensor_includes_raw_series(hass, freezer) -> None:
    """retail_current_price also exposes raw_today/raw_tomorrow, like price_series."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T10:00:00+00:00")
    entries = [
        {"start": "2026-08-08T11:00:00Z", "end": "2026-08-08T12:00:00Z", "value": 0.31},
        {"start": "2026-08-09T05:00:00Z", "end": "2026-08-09T06:00:00Z", "value": 0.33},
    ]

    entry = await _setup_entry(
        hass,
        extra_data={"retail_source": "estimate", "postal_code": "10115"},
        price_entries=entries,
    )

    state = _state_for_unique_id(hass, entry, "retail_current_price")

    assert [item["value"] for item in state.attributes["raw_today"]] == [0.31]
    assert [item["value"] for item in state.attributes["raw_tomorrow"]] == [0.33]


async def test_optional_entities_created_when_features_enabled(hass) -> None:
    """retail_current_price and cheapest-hours entities appear once enabled."""
    entry = await _setup_entry(
        hass,
        extra_data={
            "retail_source": "estimate",
            "postal_code": "10115",
            "cheapest_hours_count": 3,
        },
    )

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    unique_ids = {e.unique_id for e in entries}

    assert f"{entry.entry_id}_retail_current_price" in unique_ids
    assert f"{entry.entry_id}_cheapest_hours_next_start" in unique_ids
    assert f"{entry.entry_id}_is_in_cheapest_hours" in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_average_price" in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_start" in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_end" in unique_ids
    assert f"{entry.entry_id}_retail_cheapest_window_active" in unique_ids


async def test_retail_window_sensors_use_retail_summary(hass, freezer) -> None:
    """retail_cheapest_window_* reads the retail-mode summary, not the base one."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T06:00:00+00:00")  # inside the retail window
    retail_summary = {
        **SUMMARY_PAYLOAD,
        "flat": {
            **SUMMARY_PAYLOAD["flat"],
            "best_price_window_avg_price": 0.42,
            "best_price_window_start": "2026-08-08T05:00:00Z",
            "best_price_window_end": "2026-08-08T09:00:00Z",
            "is_cheapest_window_now": True,
        },
    }

    entry = await _setup_entry(
        hass,
        extra_data={"retail_source": "estimate", "postal_code": "10115"},
        retail_summary_payload=retail_summary,
    )

    retail_price_state = _state_for_unique_id(
        hass, entry, "retail_cheapest_window_average_price"
    )
    assert retail_price_state.state == "0.42"

    # the base (spot) window sensor must stay on the base summary, unaffected
    base_price_state = _state_for_unique_id(hass, entry, "cheapest_window_average_price")
    assert base_price_state.state == "0.15"

    binary_state = _state_for_unique_id(hass, entry, "retail_cheapest_window_active")
    assert binary_state.state == "on"


async def test_weekend_hours_entities_created_when_enabled(hass, freezer) -> None:
    """weekend_hours_next_start and is_in_weekend_hours appear once configured."""
    from datetime import datetime, timedelta

    await hass.config.async_set_time_zone("UTC")
    # A Saturday, so the current weekend block is 2026-08-15T00:00 - 08-17T00:00.
    freezer.move_to("2026-08-15T00:00:00+00:00")
    start = datetime(2026, 8, 15, 0, 0)
    entries = [
        {
            "start": (start + timedelta(hours=h)).isoformat() + "Z",
            "end": (start + timedelta(hours=h + 1)).isoformat() + "Z",
            "value": 0.05 if h == 2 else 0.50,
        }
        for h in range(48)
    ]

    entry = await _setup_entry(
        hass,
        extra_data={"weekend_hours_count": 1},
        price_entries=entries,
    )

    registry = er.async_get(hass)
    entries_reg = er.async_entries_for_config_entry(registry, entry.entry_id)
    unique_ids = {e.unique_id for e in entries_reg}
    assert f"{entry.entry_id}_weekend_hours_next_start" in unique_ids
    assert f"{entry.entry_id}_is_in_weekend_hours" in unique_ids

    start_state = _state_for_unique_id(hass, entry, "weekend_hours_next_start")
    assert start_state.state == "2026-08-15T02:00:00+00:00"

    active_state = _state_for_unique_id(hass, entry, "is_in_weekend_hours")
    assert active_state.state == "off"


def _co2_slots(start_iso: str, values_by_hour: dict[int, float]) -> list[dict]:
    """Hourly CO2 slots in the shape the summary's series.co2 has."""
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
    return [
        {
            "start": (start + timedelta(hours=hour)).isoformat().replace("+00:00", "Z"),
            "end": (start + timedelta(hours=hour + 1)).isoformat().replace("+00:00", "Z"),
            "value": value,
            "unit": "gCO2/kWh",
            "source": None,
        }
        for hour, value in sorted(values_by_hour.items())
    ]


def test_combined_window_score_is_rescaled_so_higher_is_better() -> None:
    """The API's 0-is-best ranking key reaches the user as 100-is-best."""
    # SUMMARY_PAYLOAD carries a raw score of 0.2, a good window.
    assert _combined_score(SUMMARY_PAYLOAD) == pytest.approx(80.0)


async def test_combined_window_score_is_disabled_for_new_installs(hass) -> None:
    """Deprecated in 1.5.0: still registered, but off unless it existed before."""
    entry = await _setup_entry(hass)

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_combined_window_score"
    )
    assert entity_id is not None
    assert (
        registry.async_get(entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )
    assert hass.states.get(entity_id) is None


async def test_combined_window_score_keeps_the_raw_key_as_an_attribute(hass) -> None:
    """Whoever still has the old sensor keeps every number it showed."""
    entry = await _setup_entry(
        hass,
        summary_extra={
            "combined": {
                "best_window_next_horizon": {
                    "start": "2026-08-08T04:00:00Z",
                    "end": "2026-08-08T08:00:00Z",
                    "duration_hours": 4,
                    "score": 0.2,
                    "average_price_value": 0.15,
                    "average_co2_g_kwh": 250.0,
                    "method": "equal_weight_normalized_price_and_co2",
                }
            }
        },
    )

    attributes = EnergyPriceForecastCombinedScoreSensor(
        entry.runtime_data, entry
    ).extra_state_attributes
    assert attributes["raw_score"] == 0.2
    assert attributes["average_price_value"] == 0.15
    assert attributes["average_co2_g_kwh"] == 250.0
    assert attributes["window_hours"] == 4


def _day_ahead_slots(
    start_iso: str, values_by_slot: dict[int, float], minutes: int = 60
) -> list[dict]:
    """Published day-ahead prices, in the shape the prices endpoint has."""
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
    return [
        {
            "start": (start + timedelta(minutes=minutes * slot))
            .isoformat()
            .replace("+00:00", "Z"),
            "end": (start + timedelta(minutes=minutes * (slot + 1)))
            .isoformat()
            .replace("+00:00", "Z"),
            "value": value,
            "source": "day_ahead",
        }
        for slot, value in sorted(values_by_slot.items())
    ]


async def test_combined_score_now_ranks_the_present_slot(hass, freezer) -> None:
    """The cheapest and cleanest slot ahead scores 100, with its workings shown."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")

    entry = await _setup_entry(
        hass,
        price_entries=_day_ahead_slots(
            "2026-08-08T00:00:00Z", {h: 0.30 for h in range(24)} | {0: 0.10}
        ),
        summary_extra={
            "co2": {"available": True, "unit": "gCO2/kWh"},
            "series": {
                "co2": _co2_slots(
                    "2026-08-08T00:00:00Z",
                    {h: 400.0 for h in range(24)} | {0: 150.0},
                )
            },
        },
    )

    state = _state_for_unique_id(hass, entry, "combined_score_now")
    assert float(state.state) == 100.0
    assert state.attributes["reference_hours"] == 24.0
    assert state.attributes["price_unit"] == "EUR/kWh"
    assert state.attributes["co2_part"] > 0
    score_series = state.attributes["score_series"]
    assert len(score_series) == 24
    assert score_series[0] == {
        "start": "2026-08-08T00:00:00+00:00",
        "end": "2026-08-08T01:00:00+00:00",
        "value": 100.0,
    }


def test_combined_score_series_stays_out_of_the_recorder() -> None:
    """The planning curve is live data and must not bloat every history row."""
    excluded = EnergyPriceForecastCombinedScoreNowSensor._unrecorded_attributes

    assert "score_series" in excluded


async def test_combined_score_now_moves_on_at_the_quarter_hour(hass, freezer) -> None:
    """The slot being scored changes between polls, and the state follows it."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")

    entry = await _setup_entry(
        hass,
        price_entries=_day_ahead_slots(
            "2026-08-08T00:00:00Z",
            {q: 0.30 for q in range(96)} | {0: 0.10, 1: 0.90},
            minutes=15,
        ),
    )
    assert float(_state_for_unique_id(hass, entry, "combined_score_now").state) == 100.0

    # Only to the next quarter hour, and no further: the coordinator polls
    # 30 minutes after setup, and firing time past 00:40 would run that poll
    # outside the mocks - every entity unavailable, for a reason unrelated
    # to what this test is about.
    freezer.move_to("2026-08-08T00:15:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    # No poll happened; the dearest slot of what is left is now the present.
    state = _state_for_unique_id(hass, entry, "combined_score_now")
    assert float(state.state) == 0.0
    assert state.attributes["score_series"][0] == {
        "start": "2026-08-08T00:15:00+00:00",
        "end": "2026-08-08T00:30:00+00:00",
        "value": 0.0,
    }


async def test_price_sensors_move_on_at_the_quarter_hour(hass, freezer) -> None:
    """Base and retail prices select the new slot without another API poll."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    entries = _day_ahead_slots(
        "2026-08-08T00:00:00Z", {0: 0.10, 1: 0.20}, minutes=15
    )
    entry = await _setup_entry(
        hass,
        extra_data={"retail_source": "estimate", "postal_code": "10115"},
        price_entries=entries,
    )

    assert float(_state_for_unique_id(hass, entry, "price_series").state) == 0.10
    assert float(_state_for_unique_id(hass, entry, "retail_current_price").state) == 0.10

    freezer.move_to("2026-08-08T00:15:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert float(_state_for_unique_id(hass, entry, "price_series").state) == 0.20
    assert float(_state_for_unique_id(hass, entry, "retail_current_price").state) == 0.20


async def test_combined_score_now_is_unavailable_without_published_prices(
    hass,
) -> None:
    """Forecasts alone are not ranked: they ran too low to rank against."""
    entry = await _setup_entry(hass)

    assert (
        _state_for_unique_id(hass, entry, "combined_score_now").state == "unavailable"
    )


async def test_combined_window_start_end_and_active(hass, freezer) -> None:
    """The window itself is what an automation acts on, so it has entities."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T05:00:00+00:00")

    entry = await _setup_entry(
        hass,
        summary_extra={
            "flat": {
                **SUMMARY_PAYLOAD["flat"],
                "combined_window_start": "2026-08-08T04:00:00Z",
                "combined_window_end": "2026-08-08T08:00:00Z",
            }
        },
    )

    assert (
        _state_for_unique_id(hass, entry, "combined_window_start").state
        == "2026-08-08T04:00:00+00:00"
    )
    assert (
        _state_for_unique_id(hass, entry, "combined_window_end").state
        == "2026-08-08T08:00:00+00:00"
    )
    assert _state_for_unique_id(hass, entry, "combined_window_active").state == "on"


async def test_co2_series_sensor_publishes_the_series(hass, freezer) -> None:
    """CO2 was chartable nowhere before this - now it carries the same shape."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T04:30:00+00:00")

    entry = await _setup_entry(
        hass,
        summary_extra={
            "co2": {"available": True, "unit": "gCO2/kWh"},
            "series": {"co2": _co2_slots("2026-08-08T04:00:00Z", {0: 300.0, 1: 120.0})},
        },
    )

    state = _state_for_unique_id(hass, entry, "co2_series")
    assert state.state == "300.0"
    assert state.attributes["unit_of_measurement"] == "gCO2/kWh"
    assert len(state.attributes["raw_today"]) == 2
    assert state.attributes["min"] == 120.0
    assert state.attributes["max"] == 300.0


async def test_co2_series_sensor_is_unavailable_without_co2_data(hass) -> None:
    """A market with no CO2 coverage must not show a stale or empty number."""
    entry = await _setup_entry(hass)

    assert _state_for_unique_id(hass, entry, "co2_series").state == "unavailable"


async def test_greenest_hours_entities_created_when_enabled(hass, freezer) -> None:
    """The CO2 plan mirrors the price plan, picked from the same block."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:00:00+00:00")

    # Hour 3 is by far the cleanest, hour 5 the next cleanest.
    values = {hour: 400.0 for hour in range(24)}
    values.update({3: 90.0, 5: 150.0})

    entry = await _setup_entry(
        hass,
        extra_data={"greenest_hours_count": 2, "cheapest_hours_window_hours": 24},
        summary_extra={
            "co2": {"available": True, "unit": "gCO2/kWh"},
            "series": {"co2": _co2_slots("2026-08-08T00:00:00Z", values)},
        },
    )

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert f"{entry.entry_id}_greenest_hours_next_start" in unique_ids
    assert f"{entry.entry_id}_greenest_hours_average_co2" in unique_ids
    assert f"{entry.entry_id}_greenest_hours_saving" in unique_ids
    assert f"{entry.entry_id}_is_in_greenest_hours" in unique_ids

    assert (
        _state_for_unique_id(hass, entry, "greenest_hours_next_start").state
        == "2026-08-08T03:00:00+00:00"
    )
    # (90 + 150) / 2, in gCO2/kWh - not in the price series' currency.
    average = _state_for_unique_id(hass, entry, "greenest_hours_average_co2")
    assert average.state == "120.0"
    assert average.attributes["unit_of_measurement"] == "gCO2/kWh"


async def test_greenest_hours_saving_compares_against_the_block(hass, freezer) -> None:
    """The saving is against the block's own average, as on the price side."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:00:00+00:00")

    # Two hours at 100, two at 300: block average 200, plan average 100.
    values = {0: 100.0, 1: 100.0, 2: 300.0, 3: 300.0}

    entry = await _setup_entry(
        hass,
        extra_data={"greenest_hours_count": 2, "cheapest_hours_window_hours": 4},
        summary_extra={
            "co2": {"available": True, "unit": "gCO2/kWh"},
            "series": {"co2": _co2_slots("2026-08-08T00:00:00Z", values)},
        },
    )

    assert _state_for_unique_id(hass, entry, "greenest_hours_saving").state == "50.0"


async def test_no_greenest_entities_without_a_count(hass) -> None:
    """The CO2 plan stays opt-in, like every other plan."""
    entry = await _setup_entry(hass)

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert f"{entry.entry_id}_greenest_hours_next_start" not in unique_ids
    assert f"{entry.entry_id}_is_in_greenest_hours" not in unique_ids


async def test_co2_series_carries_the_emission_assumptions(hass, freezer) -> None:
    """The factors behind the number reach Home Assistant, not just the API.

    Passed through as the API sends it: this integration does not compute the
    intensity, so it must not restate the figures that produced it.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T04:30:00+00:00")

    assumptions = {
        "available": True,
        "profile": "lifecycle_co2e_v0.1",
        "basis": "lifecycle",
        "unit": "gCO2e/kWh",
        "factors": [
            {
                "production_type": "other",
                "value_g_co2e_kwh": 450,
                "source_status": "Projekt-Fallback",
                "caveat": None,
            }
        ],
        "notes": ["Pumpspeicher wird als hydro gefuehrt."],
    }

    entry = await _setup_entry(
        hass,
        summary_extra={
            "co2": {
                "available": True,
                "unit": "gCO2/kWh",
                "assumptions": assumptions,
            },
            "series": {"co2": _co2_slots("2026-08-08T04:00:00Z", {0: 300.0})},
        },
    )

    state = _state_for_unique_id(hass, entry, "co2_series")
    assert state.attributes["assumptions"] == assumptions


def test_co2_assumptions_stay_out_of_the_recorder() -> None:
    """Static provenance must not be written to the database on every update.

    The block is the same ~1 KB on every poll and describes a value rather
    than being one - the same reason the raw series are excluded.
    """
    from custom_components.energypriceforecast.sensor import (
        EnergyPriceForecastCo2SeriesSensor,
    )

    excluded = EnergyPriceForecastCo2SeriesSensor._unrecorded_attributes
    assert "assumptions" in excluded
    # The series attributes stay excluded alongside it.
    assert {"raw_today", "raw_tomorrow", "raw_forecast"} <= set(excluded)


async def test_co2_series_without_assumptions_reports_none(hass, freezer) -> None:
    """A backend that does not publish them yet must not invent a block."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T04:30:00+00:00")

    entry = await _setup_entry(
        hass,
        summary_extra={
            "co2": {"available": True, "unit": "gCO2/kWh"},
            "series": {"co2": _co2_slots("2026-08-08T04:00:00Z", {0: 300.0})},
        },
    )

    state = _state_for_unique_id(hass, entry, "co2_series")
    assert state.attributes["assumptions"] is None


async def test_the_price_unit_is_whatever_currency_the_api_answers_in(hass) -> None:
    """Nothing between the API and the sensor may assume euro.

    The conversion is the API's job. What the integration owes is to pass the
    unit through untouched.
    """
    entry = await _setup_entry(
        hass,
        extra_data={"market": "CZ", "local_currency": True},
        # No series, so the summary's own price is the one on show here.
        price_entries=[],
        summary_extra={
            "country": "CZ",
            "flat": {
                **SUMMARY_PAYLOAD["flat"],
                "current_price": 5.9365,
                "current_price_unit": "CZK/kWh",
            },
        },
    )

    state = _state_for_unique_id(hass, entry, "current_price")

    assert state.state == "5.9365"
    assert state.attributes["unit_of_measurement"] == "CZK/kWh"


async def test_own_formula_turns_the_base_series_into_retail_prices(
    hass, freezer
) -> None:
    """The formula prices every retail entity without asking the API.

    It is applied to the base series and summary the update fetches anyway,
    so no retail request is made. The hours stay those of the day-ahead
    price; the amounts - and with them the plan's saving - are the billed ones.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:00:00+00:00")
    entries = [
        {
            "start": f"2026-08-08T{hour:02d}:00:00Z",
            "end": f"2026-08-08T{hour + 1:02d}:00:00Z",
            "value": value,
            "source": "day_ahead",
        }
        for hour, value in enumerate([0.10, 0.20, 0.30, 0.40])
    ]
    prices = AsyncMock(
        return_value={
            "format": "home-assistant-prices",
            "country": "BE",
            "unit": "EUR/kWh",
            "entries": entries,
        }
    )
    summary = AsyncMock(return_value=SUMMARY_PAYLOAD)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="BE",
        data={
            "market": "BE",
            "horizon_hours": 48,
            "window_hours": 4,
            "update_interval_minutes": 30,
            "retail_source": "formula",
            "retail_factor": 1.21,
            "retail_surcharge": 0.1,
            "cheapest_hours_count": 2,
            "cheapest_hours_window_hours": 4,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_summary",
            new=summary,
        ),
        patch(
            "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
            ".async_get_prices",
            new=prices,
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    modes = [
        call.kwargs.get("price_mode", "base")
        for call in prices.call_args_list + summary.call_args_list
    ]
    assert modes
    assert "retail" not in modes

    retail = _state_for_unique_id(hass, entry, "retail_current_price")
    # 0.10 x 1.21 + 0.10
    assert float(retail.state) == pytest.approx(0.221)
    assert [item["value"] for item in retail.attributes["raw_today"]] == (
        pytest.approx([0.221, 0.342, 0.463, 0.584])
    )
    assert retail.attributes["retail_source"] == "formula"
    assert retail.attributes["formula_factor"] == pytest.approx(1.21)
    assert retail.attributes["formula_surcharge"] == pytest.approx(0.1)

    # The summary's window average goes through the same formula; the base
    # sensor next to it stays on the day-ahead price.
    window = _state_for_unique_id(hass, entry, "retail_cheapest_window_average_price")
    assert float(window.state) == pytest.approx(0.15 * 1.21 + 0.1)
    base_window = _state_for_unique_id(hass, entry, "cheapest_window_average_price")
    assert float(base_window.state) == pytest.approx(0.15)

    # The same two hours as on spot, priced as billed: 0.2815 against a block
    # average of 0.4025 is a 30.1% saving, where spot would have claimed 40%.
    average = _state_for_unique_id(hass, entry, "cheapest_hours_average_price")
    assert float(average.state) == pytest.approx(0.2815)
    assert average.attributes["window_average_value"] == pytest.approx(0.4025)
    saving = _state_for_unique_id(hass, entry, "cheapest_hours_saving")
    assert float(saving.state) == pytest.approx(30.1, abs=0.1)


async def test_the_estimate_says_where_its_price_comes_from(hass) -> None:
    entry = await _setup_entry(
        hass, extra_data={"retail_source": "estimate", "postal_code": "10115"}
    )

    retail = _state_for_unique_id(hass, entry, "retail_current_price")

    assert retail.attributes["retail_source"] == "estimate"
    assert "formula_factor" not in retail.attributes


async def test_the_retail_price_shows_the_network_charge_it_contains(
    hass, freezer
) -> None:
    """The number to hold against the price sheet when a price looks off."""
    await hass.config.async_set_time_zone("UTC")
    # 16:00 UTC is 18:00 in Germany in summer: the peak window.
    freezer.move_to("2026-08-08T16:00:00+00:00")
    entries = [
        {
            "start": f"2026-08-08T{hour:02d}:00:00Z",
            "end": f"2026-08-08T{hour + 1:02d}:00:00Z",
            "value": 0.10,
            "source": "day_ahead",
        }
        for hour in range(24)
    ]

    entry = await _setup_entry(
        hass,
        extra_data={
            "retail_source": "formula",
            "retail_factor": 1.19,
            "retail_surcharge": 0.1,
            "tou_source": "manual",
            "tou_low_start": 0,
            "tou_low_end": 6,
            "tou_peak_start": 17,
            "tou_peak_end": 21,
            "tou_weekend": "like_weekday",
            "tou_rate_low": 0.02,
            "tou_rate_standard": 0.07,
            "tou_rate_peak": 0.15,
        },
        price_entries=entries,
    )

    retail = _state_for_unique_id(hass, entry, "retail_current_price")
    assert retail.attributes["network_charge_now"] == pytest.approx(0.15)
    assert float(retail.state) == pytest.approx(1.19 * (0.10 + 0.15) + 0.1)


# The two blocks as the API delivered them for Germany on 24 September 2026.
HOURLY_ACCURACY = {
    "available": True,
    "error": None,
    "unit": "EUR/kWh",
    "sample_count": 720,
    "mean_abs_error": 0.030763,
    "median_abs_error": 0.024955,
    "p90_abs_error": 0.058495,
    "within_primary_share": 0.3875,
    "within_secondary_share": 0.7222,
    "primary_threshold": 0.02,
    "secondary_threshold": 0.04,
    "pearson_r": 0.8848,
    "period_start": "2026-08-25",
    "period_end": "2026-09-24",
}
CHEAPER_DAY = {
    "available": True,
    "error": None,
    "unit": "EUR/kWh",
    "evaluated_pairs": 24,
    "correct_day_count": 20,
    "correct_day_share": 0.8333,
    "ready": False,
    "minimum_ready_pairs": 30,
    "mean_regret": 0.004194,
    "near_optimal_share": 0.875,
    "wrong_day_count": 4,
    "mean_regret_when_wrong": 0.025163,
    "median_regret_when_wrong": 0.024192,
    "wait_decision_count": 8,
    "wait_paid_off_count": 8,
    "wait_backfired_count": 0,
    "mean_saving_when_waiting": 0.064324,
    "median_saving_when_waiting": 0.059019,
    "comparison_horizon_hours": 48,
    "window_hours": 4,
    "period_start": "2026-08-31",
    "period_end": "2026-09-23",
}


async def test_forecast_accuracy_reports_the_hourly_error(hass) -> None:
    """Shares arrive as 0..1 from the API and are shown as percentages."""
    entry = await _setup_entry(hass, summary_extra={"hourly_accuracy": HOURLY_ACCURACY})

    state = _state_for_unique_id(hass, entry, "forecast_accuracy")

    assert float(state.state) == pytest.approx(0.030763)
    assert state.attributes["unit_of_measurement"] == "EUR/kWh"
    assert state.attributes["within_primary_percent"] == pytest.approx(38.8)
    assert state.attributes["primary_threshold"] == pytest.approx(0.02)
    assert state.attributes["within_secondary_percent"] == pytest.approx(72.2)
    assert state.attributes["pearson_r"] == pytest.approx(0.8848)
    assert state.attributes["sample_count"] == 720


async def test_forecast_accuracy_without_a_measurement(hass) -> None:
    """A market the API cannot measure says so instead of showing a zero."""
    entry = await _setup_entry(
        hass,
        summary_extra={
            "hourly_accuracy": {"available": False, "error": "not enough history"}
        },
    )

    state = _state_for_unique_id(hass, entry, "forecast_accuracy")

    assert state.state == "unavailable"


async def test_the_cheaper_day_share_waits_for_enough_pairs(hass) -> None:
    """24 of 30 pairs: the attributes count, the state stays unknown.

    A share out of a handful of days swings by tens of points with a single
    wrong day, and an automation reading it would act on that noise.
    """
    entry = await _setup_entry(hass, summary_extra={"cheaper_day_decision": CHEAPER_DAY})

    state = _state_for_unique_id(hass, entry, "cheaper_day_decision")

    assert state.state == "unknown"
    assert state.attributes["ready"] is False
    assert state.attributes["evaluated_pairs"] == 24
    assert state.attributes["minimum_ready_pairs"] == 30
    # What it costs to be wrong, and what waiting was worth, are there from
    # the first day - they are averages, not a share of a small sample.
    assert state.attributes["mean_regret_when_wrong"] == pytest.approx(0.025163)
    assert state.attributes["mean_saving_when_waiting"] == pytest.approx(0.064324)
    assert state.attributes["wait_backfired_count"] == 0


async def test_the_cheaper_day_share_appears_once_it_is_ready(hass) -> None:
    entry = await _setup_entry(
        hass,
        summary_extra={
            "cheaper_day_decision": {
                **CHEAPER_DAY,
                "ready": True,
                "evaluated_pairs": 30,
                "correct_day_count": 25,
                "correct_day_share": 0.8333,
            }
        },
    )

    state = _state_for_unique_id(hass, entry, "cheaper_day_decision")

    assert float(state.state) == pytest.approx(83.3)
    assert state.attributes["unit_of_measurement"] == "%"
    assert state.attributes["near_optimal_percent"] == pytest.approx(87.5)


async def test_both_quality_entities_are_diagnostics(hass) -> None:
    """They belong next to the forecast-quality entity, not on a dashboard."""
    from homeassistant.const import EntityCategory

    entry = await _setup_entry(
        hass,
        summary_extra={
            "hourly_accuracy": HOURLY_ACCURACY,
            "cheaper_day_decision": CHEAPER_DAY,
        },
    )

    registry = er.async_get(hass)
    for suffix in ("forecast_accuracy", "cheaper_day_decision"):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}"
        )
        assert entity_id is not None, suffix
        assert registry.async_get(entity_id).entity_category is EntityCategory.DIAGNOSTIC

def test_only_the_values_that_describe_now_follow_the_clock() -> None:
    """Writing a state every quarter hour for a value that cannot change in
    between would be noise in the database, so the flag is explicit."""
    from custom_components.energypriceforecast.sensor import SENSORS

    assert {description.key for description in SENSORS if description.follows_slots} == {
        "current_price",
        "current_co2",
        "price_source",
        "cheapest_window_remaining",
        "greenest_window_remaining",
    }


async def test_the_current_price_follows_the_slot_not_the_poll(hass, freezer) -> None:
    """Reported from the field: the price series switched on the quarter hour
    while the current-price sensor waited for the next poll, up to half an
    hour away.

    The summary's own flat value stays at 0.21 here; the cached series says
    0.10 for the slot that is running and 0.20 for the next one. Both sensors
    read the series now, so they agree with each other at every moment.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    entry = await _setup_entry(
        hass,
        price_entries=_day_ahead_slots(
            "2026-08-08T00:00:00Z", {0: 0.10, 1: 0.20}, minutes=15
        ),
    )

    assert float(_state_for_unique_id(hass, entry, "current_price").state) == 0.10
    assert _state_for_unique_id(hass, entry, "price_source").state == "day_ahead"

    # Only to the next quarter hour: the coordinator polls 30 minutes after
    # setup, and firing past that would run the real fetch outside the mocks.
    freezer.move_to("2026-08-08T00:15:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert float(_state_for_unique_id(hass, entry, "current_price").state) == 0.20
    assert float(_state_for_unique_id(hass, entry, "price_series").state) == 0.20


async def test_the_current_co2_follows_the_hour(hass, freezer) -> None:
    """CO2 is published hourly, so it changes on the hour - but it changes
    *on* the hour now, instead of whenever the next poll happens to fall."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:50:00+00:00")
    entry = await _setup_entry(
        hass,
        price_entries=_day_ahead_slots("2026-08-08T00:00:00Z", {0: 0.10, 1: 0.20}),
        summary_extra={
            "series": {
                "co2": _co2_slots("2026-08-08T00:00:00Z", {0: 300.0, 1: 200.0})
            }
        },
    )

    assert float(_state_for_unique_id(hass, entry, "current_co2").state) == 300.0

    freezer.move_to("2026-08-08T01:00:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert float(_state_for_unique_id(hass, entry, "current_co2").state) == 200.0


async def test_the_summary_stays_the_fallback_without_a_co2_series(hass) -> None:
    """A market without CO2 coverage keeps the API's own number."""
    entry = await _setup_entry(hass)

    assert float(_state_for_unique_id(hass, entry, "current_co2").state) == 320.5


async def test_the_window_countdown_falls_between_polls(hass, freezer) -> None:
    """The summary's figure is as old as the last poll; the window's end is
    not. It counts down the API's *best* window, which is the one the API
    itself counts - not the "cheapest window" fields beside it.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    entry = await _setup_entry(
        hass,
        summary_extra={
            "flat": {
                **SUMMARY_PAYLOAD["flat"],
                "best_price_window_start": "2026-08-08T00:00:00Z",
                "best_price_window_end": "2026-08-08T01:00:00Z",
                "cheapest_window_remaining_minutes": 240,
            }
        },
    )

    state = _state_for_unique_id(hass, entry, "cheapest_window_remaining")
    assert float(state.state) == 50.0

    freezer.move_to("2026-08-08T00:15:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    state = _state_for_unique_id(hass, entry, "cheapest_window_remaining")
    assert float(state.state) == 45.0


async def test_no_countdown_while_the_window_has_not_started(hass, freezer) -> None:
    """Which is what the API reports as well: no figure, not a zero."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    entry = await _setup_entry(
        hass,
        summary_extra={
            "flat": {
                **SUMMARY_PAYLOAD["flat"],
                "best_price_window_start": "2026-08-08T04:00:00Z",
                "best_price_window_end": "2026-08-08T08:00:00Z",
                "cheapest_window_remaining_minutes": None,
            }
        },
    )

    assert (
        _state_for_unique_id(hass, entry, "cheapest_window_remaining").state == "unknown"
    )


async def test_a_window_that_ended_turns_its_flag_off(hass, freezer) -> None:
    """The flag was true when the API answered; by 00:15 the window is over,
    and an automation switching on it must not keep running."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    entry = await _setup_entry(
        hass,
        summary_extra={
            "flat": {
                **SUMMARY_PAYLOAD["flat"],
                "best_price_window_start": "2026-08-08T00:00:00Z",
                "best_price_window_end": "2026-08-08T00:15:00Z",
                "is_cheapest_window_now": True,
            }
        },
    )

    assert _state_for_unique_id(hass, entry, "cheapest_window_active").state == "on"

    freezer.move_to("2026-08-08T00:15:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert _state_for_unique_id(hass, entry, "cheapest_window_active").state == "off"


async def test_the_cheapest_hours_flag_turns_on_between_polls(hass, freezer) -> None:
    """A planned hour begins when it begins, not at the next poll.

    The plan locks on the cheapest hour of the day, 01:00 to 02:00 here. Set
    up at 00:50, the next poll would be 01:20 - so without the clock the
    switch would have waited twenty minutes into the cheap hour.
    """
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:50:00+00:00")
    prices = {hour: 0.50 for hour in range(24)}
    prices[1] = 0.05
    entry = await _setup_entry(
        hass,
        extra_data={"cheapest_hours_count": 1, "cheapest_hours_window_hours": 24},
        price_entries=_day_ahead_slots("2026-08-08T00:00:00Z", prices),
    )

    assert _state_for_unique_id(hass, entry, "is_in_cheapest_hours").state == "off"

    freezer.move_to("2026-08-08T01:00:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert _state_for_unique_id(hass, entry, "is_in_cheapest_hours").state == "on"


def test_an_hourly_contract_moves_on_the_hour_not_the_quarter() -> None:
    """Writing the same price four times an hour would only fill the
    database with rows that repeat the row before them."""
    from custom_components.energypriceforecast.entity import (
        QuarterHourStateRefreshMixin,
    )

    class _Entity(QuarterHourStateRefreshMixin):
        def __init__(self, resolution):
            self.coordinator = SimpleNamespace(price_resolution=resolution)

    assert _Entity("hourly")._slot_boundary_minutes() == (0,)
    assert _Entity("quarter_hourly")._slot_boundary_minutes() == (0, 15, 30, 45)
    # An entry from before the option existed has no value at all.
    assert _Entity(None)._slot_boundary_minutes() == (0, 15, 30, 45)


async def test_the_hourly_price_switches_when_the_hour_does(hass, freezer) -> None:
    """With whole-hour slots the sensor follows them, and the series the
    plans are built from holds the same hours."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:50:00+00:00")
    entry = await _setup_entry(
        hass,
        extra_data={"price_resolution": "hourly"},
        price_entries=_day_ahead_slots(
            "2026-08-08T00:00:00Z", {0: 0.10, 1: 0.20}, minutes=60
        ),
    )

    assert float(_state_for_unique_id(hass, entry, "current_price").state) == 0.10

    freezer.move_to("2026-08-08T01:00:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert float(_state_for_unique_id(hass, entry, "current_price").state) == 0.20
    assert float(_state_for_unique_id(hass, entry, "price_series").state) == 0.20


async def test_the_dearest_hours_are_planned_and_flagged(hass, freezer) -> None:
    """The mirror of the cheapest plan: what to stay out of, or discharge into."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-08T00:10:00+00:00")
    prices = {hour: 0.10 for hour in range(24)}
    prices[0] = 0.90
    prices[5] = 0.80
    entry = await _setup_entry(
        hass,
        extra_data={"expensive_hours_count": 2, "cheapest_hours_window_hours": 24},
        price_entries=_day_ahead_slots("2026-08-08T00:00:00Z", prices),
    )

    registry = er.async_get(hass)
    unique_ids = {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    for suffix in (
        "expensive_hours_next_start",
        "expensive_hours_average_price",
        "expensive_hours_surcharge",
        "is_in_expensive_hours",
    ):
        assert f"{entry.entry_id}_{suffix}" in unique_ids

    # 00:00 is the dearest hour of the block and it is running now.
    assert _state_for_unique_id(hass, entry, "is_in_expensive_hours").state == "on"
    plan = _state_for_unique_id(hass, entry, "expensive_hours_next_start")
    assert [hour["average_value"] for hour in plan.attributes["hours"]] == [0.9, 0.8]
    # Dearer than the block average, so the surcharge is positive.
    assert float(_state_for_unique_id(hass, entry, "expensive_hours_surcharge").state) > 0


async def test_without_a_count_there_are_no_expensive_entities(hass) -> None:
    """Nobody who ignores the option pays for it with an entity."""
    entry = await _setup_entry(hass)

    registry = er.async_get(hass)
    unique_ids = {e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}

    assert not any("expensive_hours" in uid for uid in unique_ids)

# --- Published prices missing ---------------------------------------------
# The flag that says the price being paid right now is only an estimate. Born
# on 2026-10-09/10, when the Dutch, Greek, Romanian and Slovak day-ahead
# results were absent from both upstream platforms for a day and a half and
# nothing in Home Assistant said so.

NOW = "2026-10-10T12:05:00+00:00"
SLOT = {"start": "2026-10-10T12:00:00Z", "end": "2026-10-10T12:15:00Z", "value": 0.2}


def _slot(source: str | None) -> list[dict]:
    entry = dict(SLOT)
    if source is not None:
        entry["source"] = source
    return [entry]


def test_covering_slot_is_strict_where_the_price_sensor_is_forgiving() -> None:
    """No nearest-neighbour fallback when the question is provenance.

    The price sensors fall back to the closest usable slot so a short gap
    around now still shows a number. Answering "is the price you are paying
    published?" with a different slot's provenance would be worse than
    answering nothing, so this lookup returns None instead.
    """
    from custom_components.energypriceforecast.binary_sensor import (
        _entry_covering_now,
    )

    around_a_gap = {
        "entries": [
            {"start": "2026-10-10T10:00:00Z", "end": "2026-10-10T10:15:00Z",
             "value": 0.1, "source": "day_ahead"},
            {"start": "2026-10-10T14:00:00Z", "end": "2026-10-10T14:15:00Z",
             "value": 0.3, "source": "forecast"},
        ]
    }
    with patch(
        "custom_components.energypriceforecast.binary_sensor.datetime"
    ) as clock:
        clock.now.return_value = datetime(2026, 10, 10, 12, 5, tzinfo=timezone.utc)
        clock.fromisoformat = datetime.fromisoformat
        assert _entry_covering_now(around_a_gap) is None
        assert _entry_covering_now(None) is None
        assert _entry_covering_now({"entries": "nonsense"}) is None

    # The forgiving lookup the price sensors use does answer, on purpose.
    assert _current_entry(around_a_gap) is not None


async def test_published_prices_missing_stays_off_on_a_normal_day(
    hass, freezer
) -> None:
    freezer.move_to(NOW)
    entry = await _setup_entry(
        hass,
        price_entries=_slot("day_ahead"),
        price_series_source={"published_until": "2026-10-10T22:00:00.000Z"},
    )
    state = _state_for_unique_id(hass, entry, "prices_unpublished")

    assert state.state == "off"
    assert state.attributes["device_class"] == "problem"
    assert state.attributes["price_source"] == "day_ahead"
    assert state.attributes["published_until"] == "2026-10-10T22:00:00.000Z"


async def test_published_prices_missing_turns_on_when_now_is_a_forecast(
    hass, freezer
) -> None:
    """The Dutch case of 10 October: a full series, none of it published."""
    freezer.move_to(NOW)
    entry = await _setup_entry(
        hass,
        price_entries=_slot("forecast"),
        price_series_source={"published_until": None},
    )
    state = _state_for_unique_id(hass, entry, "prices_unpublished")

    assert state.state == "on"
    assert state.attributes["price_source"] == "forecast"
    assert state.attributes["published_until"] is None


async def test_an_early_auction_price_is_not_a_problem(hass, freezer) -> None:
    """Traded, not official - and far closer than the model.

    Against the Dutch day-ahead result for 10 October the early auction sat
    0.94 ct/kWh away where the model forecast sat 3.18 ct away. Raising the
    alarm for it would train people to ignore the alarm.
    """
    freezer.move_to(NOW)
    entry = await _setup_entry(
        hass,
        price_entries=_slot("early_auction"),
        price_series_source={"published_until": "2026-10-10T13:00:00.000Z"},
    )
    state = _state_for_unique_id(hass, entry, "prices_unpublished")

    assert state.state == "off"
    assert state.attributes["price_source"] == "early_auction"


async def test_unknown_provenance_is_unavailable_not_an_all_clear(
    hass, freezer
) -> None:
    """The one answer this entity must never give wrongly is "no problem"."""
    freezer.move_to(NOW)
    entry = await _setup_entry(hass, price_entries=_slot(None))
    state = _state_for_unique_id(hass, entry, "prices_unpublished")

    assert state.state == "unavailable"


async def test_the_summary_answers_when_the_series_has_no_covering_slot(
    hass, freezer
) -> None:
    """A response without a usable series still has the summary's own field."""
    freezer.move_to(NOW)
    entry = await _setup_entry(
        hass,
        price_entries=[],
        summary_extra={"flat": {**SUMMARY_PAYLOAD["flat"],
                                "current_price_source": "forecast"}},
    )
    state = _state_for_unique_id(hass, entry, "prices_unpublished")

    assert state.state == "on"
    assert state.attributes["price_source"] == "forecast"
