"""The choice between the current forecast model and the new one.

What these tests guard: nobody is moved to the new model without choosing it,
the new model is never quietly replaced by the old one, and the range around
its prices stays true through the retail formula and the own price source.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries, data_entry_flow
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.energypriceforecast.api import (
    EnergyPriceForecastApi,
    EnergyPriceForecastConnectionError,
    EnergyPriceForecastModelUnavailable,
    api_urls,
)
from custom_components.energypriceforecast.config_flow import (
    _normalize_input,
    _schema,
    _validate_horizon_selection,
)
from custom_components.energypriceforecast.const import (
    DEFAULT_API_URL,
    DOMAIN,
    NEW_MODEL_API_URL,
    NEW_MODEL_PRICES_API_URL,
    PRICES_API_URL,
)
from custom_components.energypriceforecast.own_prices import OwnSlot, merge
from custom_components.energypriceforecast.retail_formula import apply_to_series

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
FORM = {
    "market": "DE",
    "horizon_hours": "48",
    "window_hours": 4,
    "api_key": "",
    "retail_source": "off",
    "update_interval_minutes": 30,
    "cheapest_hours_count": 0,
}
SOURCE = {
    "issued_at": "2026-12-22T09:54:03Z",
    "stale": False,
    "notice": None,
    "limited_from": "2026-12-23T00:00:00Z",
    "limited_notice": "Treat these days as a rough price level.",
    "day_ahead": {"attribution": "Bundesnetzagentur | SMARD.de (CC BY 4.0)"},
}


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _entries(new_model: bool, hours: int = 48, published: int = 4) -> list[dict]:
    """Hourly slots from NOW: a few published ones, then the forecast."""
    entries = []
    for hour in range(hours):
        start = NOW + timedelta(hours=hour)
        forecast = hour >= published
        entry = {
            "start": _iso(start),
            "end": _iso(start + timedelta(hours=1)),
            "value": round(0.10 + hour / 1000, 6),
            "source": "forecast" if forecast else "day_ahead",
        }
        if new_model:
            entry["value_low"] = round(entry["value"] - 0.02, 6) if forecast else None
            entry["value_high"] = round(entry["value"] + 0.03, 6) if forecast else None
        entries.append(entry)
    return entries


def _summary(new_model: bool) -> dict:
    payload = {
        "format": "home-assistant-summary",
        "country": "DE",
        "generated_at": _iso(NOW),
        "flat": {"current_price": 0.1, "current_price_unit": "EUR/kWh"},
        "meta": {"api_key_state": "missing", "allowed_horizon_hours": 48},
        "co2": {"unit": "gCO2/kWh"},
        "series": {
            "co2": [
                {
                    "start": _iso(NOW),
                    "end": _iso(NOW + timedelta(hours=1)),
                    "value": 300,
                    "source": "forecast",
                }
            ]
        },
        "hourly_accuracy": {
            "available": True,
            "mean_abs_error": 0.02,
            "unit": "EUR/kWh",
        },
    }
    if new_model:
        payload["source"] = {"price": SOURCE, "co2": {**SOURCE, "stale": True}}
        payload["accuracy_by_day"] = {
            "available": True,
            "ready": False,
            "days": [
                {
                    "day": day,
                    "mean_abs_error": day / 100,
                    "mean_abs_error_same_hour_last_week": 0.06,
                    "rough_level_only": day > 5,
                    "sample_count": 192,
                }
                for day in range(1, 10)
            ],
        }
    return payload


def _prices(new_model: bool) -> dict:
    return {
        "format": "home-assistant-prices",
        "country": "DE",
        "currency": "EUR",
        "unit": "EUR/kWh",
        "source": SOURCE if new_model else {"published_until": None},
        "entries": _entries(new_model),
    }


def _mock_api(aioclient_mock, market: str = "DE") -> None:
    for url, payload in (
        (DEFAULT_API_URL, _summary(False)),
        (PRICES_API_URL, _prices(False)),
        (NEW_MODEL_API_URL, _summary(True)),
        (NEW_MODEL_PRICES_API_URL, _prices(True)),
    ):
        # The client refuses an answer for another market.
        aioclient_mock.get(url, json={**payload, "country": market})


def _paths(aioclient_mock) -> set[str]:
    return {call[1].path for call in aioclient_mock.mock_calls}


async def _setup(hass, **data) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="DE",
        version=3,
        data={**FORM, "horizon_hours": 48, **data},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _state(hass, entry, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id)


# Which model answers --------------------------------------------------------


async def test_an_entry_without_the_choice_stays_on_the_current_model(
    hass, aioclient_mock, freezer
) -> None:
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    entry = await _setup(hass)

    assert _paths(aioclient_mock) == {
        "/api/v1/home-assistant/summary",
        "/api/v1/home-assistant/prices",
    }
    attributes = _state(hass, entry, "price_series").attributes
    # Nothing changes for whoever did not choose: no new attribute, and the
    # slots keep exactly the fields they had.
    assert "forecast_model" not in attributes
    assert "attribution" not in attributes
    assert set(attributes["raw_forecast"][0]) == {"start", "end", "value"}
    assert "by_day" not in _state(hass, entry, "forecast_accuracy").attributes


async def test_the_new_model_asks_only_its_own_endpoints(
    hass, aioclient_mock, freezer
) -> None:
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    entry = await _setup(hass, forecast_model="v2")

    assert _paths(aioclient_mock) == {
        "/api/v2/home-assistant/summary",
        "/api/v2/home-assistant/prices",
    }
    attributes = _state(hass, entry, "price_series").attributes
    assert attributes["forecast_model"] == "v2"
    assert attributes["forecast_stale"] is False
    assert attributes["limited_from"] == "2026-12-23T00:00:00Z"
    assert attributes["attribution"] == "Bundesnetzagentur | SMARD.de (CC BY 4.0)"
    first = attributes["raw_forecast"][0]
    assert first["value_low"] < first["value"] < first["value_high"]
    # A published price has no range.
    assert set(attributes["raw_today"][0]) == {"start", "end", "value"}
    # The CO2 forecast has a freshness of its own.
    assert _state(hass, entry, "co2_series").attributes["forecast_stale"] is True


async def test_the_accuracy_sensor_lists_the_error_by_day(
    hass, aioclient_mock, freezer
) -> None:
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    entry = await _setup(hass, forecast_model="v2")

    attributes = _state(hass, entry, "forecast_accuracy").attributes
    assert [day["day"] for day in attributes["by_day"]] == list(range(1, 10))
    assert attributes["by_day"][6]["rough_level_only"] is True
    assert attributes["by_day_preliminary"] is True


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (404, {"detail": "Not Found"}),
        (400, {"detail": "Unsupported country or price zone for v2."}),
    ],
)
async def test_an_unavailable_new_model_is_not_replaced_by_the_old_one(
    hass, aioclient_mock, freezer, status, body
) -> None:
    freezer.move_to(NOW)
    aioclient_mock.get(NEW_MODEL_API_URL, status=status, json=body)
    aioclient_mock.get(DEFAULT_API_URL, json=_summary(False))
    entry = await _setup(hass, forecast_model="v2")

    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    assert "new forecast model" in entry.reason
    assert _paths(aioclient_mock) == {"/api/v2/home-assistant/summary"}


@pytest.mark.parametrize(
    ("model", "status", "detail", "error"),
    [
        ("v2", 404, "Not Found", EnergyPriceForecastModelUnavailable),
        # Another 400 is about another parameter, not about the model.
        ("v2", 400, "Unknown plz", EnergyPriceForecastConnectionError),
        ("v2", 500, "Oops", EnergyPriceForecastConnectionError),
        # The current model is always there; a 404 is an outage.
        ("v1", 404, "Not Found", EnergyPriceForecastConnectionError),
    ],
)
async def test_only_a_missing_model_is_reported_as_one(
    hass, aioclient_mock, model, status, detail, error
) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    base_url, prices_url = api_urls(model)
    aioclient_mock.get(base_url, status=status, json={"detail": detail})
    api = EnergyPriceForecastApi(
        session=async_get_clientsession(hass),
        base_url=base_url,
        prices_url=prices_url,
        market="DE",
        horizon_hours=48,
        window_hours=4,
        model=model,
    )
    with pytest.raises(error):
        await api.async_get_summary()


# The settings dialog --------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "horizon", "block", "error"),
    [
        ("v1", 120, 24, None),
        ("v1", 168, 24, "horizon_needs_new_model"),
        ("v1", 240, 24, "horizon_needs_new_model"),
        ("v2", 240, 24, None),
        ("v2", 240, 168, None),
        ("v2", 168, 168, None),
        ("v2", 120, 168, "block_exceeds_horizon"),
        ("v1", 48, 168, "block_exceeds_horizon"),
        # Possible since 1.0.0 and stored like this in existing entries.
        ("v1", 48, 120, None),
    ],
)
def test_the_horizon_and_the_block_must_fit_the_model(
    model, horizon, block, error
) -> None:
    data = _normalize_input(
        {
            **FORM,
            "forecast_model": model,
            "horizon_hours": str(horizon),
            "cheapest_hours_window_hours": block,
        }
    )
    assert _validate_horizon_selection(data) == error


def test_the_form_starts_on_the_current_model() -> None:
    assert _schema()({})["forecast_model"] == "v1"
    assert _normalize_input(FORM)["forecast_model"] == "v1"
    assert _normalize_input({**FORM, "forecast_model": "v9"})["forecast_model"] == "v1"


def test_the_form_keeps_a_stored_nine_day_horizon() -> None:
    stored = {"forecast_model": "v2", "horizon_hours": 240}
    assert _schema(stored)({})["horizon_hours"] == "240"


async def test_the_dialog_saves_the_new_model(hass, aioclient_mock, freezer) -> None:
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    refused = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FORM, "horizon_hours": "240"}
    )
    assert refused["errors"]["base"] == "horizon_needs_new_model"
    # Refused before anything was asked.
    assert not aioclient_mock.mock_calls

    result = await hass.config_entries.flow.async_configure(
        refused["flow_id"], {**FORM, "forecast_model": "v2", "horizon_hours": "240"}
    )
    await hass.async_block_till_done()
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["forecast_model"] == "v2"
    assert result["data"]["horizon_hours"] == 240
    assert all("/api/v2/" in path for path in _paths(aioclient_mock))
    assert aioclient_mock.mock_calls[0][1].query["hours"] == "240"


@pytest.mark.parametrize("market", ["EE", "LV", "LT", "IE"])
async def test_a_zone_of_the_new_model_asks_for_it(
    hass, aioclient_mock, freezer, market
) -> None:
    """Neither refused without a reason nor moved to the new model silently."""
    freezer.move_to(NOW)
    _mock_api(aioclient_mock, market)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    refused = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FORM, "market": market}
    )
    assert refused["errors"]["base"] == "market_needs_new_model"
    assert not aioclient_mock.mock_calls

    result = await hass.config_entries.flow.async_configure(
        refused["flow_id"], {**FORM, "market": market, "forecast_model": "v2"}
    )
    await hass.async_block_till_done()
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["market"] == market
    assert result["data"]["forecast_model"] == "v2"


async def test_a_zone_of_the_new_model_cannot_go_back(
    hass, aioclient_mock, freezer
) -> None:
    freezer.move_to(NOW)
    _mock_api(aioclient_mock, "EE")
    entry = await _setup(hass, market="EE", forecast_model="v2")
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FORM, "market": "EE", "forecast_model": "v1"}
    )
    assert result["errors"]["base"] == "market_needs_new_model"
    assert entry.data["forecast_model"] == "v2"


async def test_the_dialog_says_when_the_new_model_is_not_there_yet(
    hass, aioclient_mock
) -> None:
    aioclient_mock.get(NEW_MODEL_API_URL, status=404, json={"detail": "Not Found"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**FORM, "forecast_model": "v2"}
    )
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"]["base"] == "model_unavailable"


async def test_switching_and_back_keeps_entities_and_the_running_plan(
    hass, aioclient_mock, freezer
) -> None:
    """The hours a device already counts on do not move with the model."""
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    entry = await _setup(hass, cheapest_hours_count=2)
    before = entry.runtime_data.cheapest_hours
    entities = {e.entity_id for e in er.async_get(hass).entities.values()}
    assert before

    # The new model sees the cheapest hours somewhere else entirely.
    turned = _prices(True)
    for entry_ in turned["entries"]:
        entry_["value"] = round(0.5 - entry_["value"], 6)
    for data in ({"forecast_model": "v2"}, {"forecast_model": "v1"}):
        with patch.object(
            EnergyPriceForecastApi, "async_get_prices", AsyncMock(return_value=turned)
        ):
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, **data}
            )
            await hass.async_block_till_done()
        assert entry.runtime_data.forecast_model == data["forecast_model"]
        assert entry.runtime_data.cheapest_hours == before
        now_there = {e.entity_id for e in er.async_get(hass).entities.values()}
        # Charge or wait comes with the new model and goes with it.
        added = now_there - entities
        assert entities <= now_there
        assert len(added) == (data["forecast_model"] == "v2")
        assert all(entity_id.endswith("charge_or_wait") for entity_id in added)


async def test_the_comparison_never_mixes_the_two_models(
    hass, aioclient_mock, freezer
) -> None:
    """A slot predicted by the old model must not be shown as the new one's."""
    freezer.move_to(NOW)
    _mock_api(aioclient_mock)
    entry = await _setup(hass)
    old = entry.runtime_data.price_forecast_reference
    assert old

    freezer.tick(60)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "forecast_model": "v2"}
    )
    await hass.async_block_till_done()
    new = entry.runtime_data.price_forecast_reference
    assert new
    assert {slot["captured_at"] for slot in new}.isdisjoint(
        {slot["captured_at"] for slot in old}
    )


# The range ------------------------------------------------------------------


def test_the_formula_turns_the_range_into_a_retail_range() -> None:
    series = apply_to_series(_prices(True), 1.19, 0.15)
    published, forecast = series["entries"][0], series["entries"][4]
    # 0.104 with 0.084 and 0.134 around it, each x 1.19 + 0.15.
    assert forecast["value"] == pytest.approx(0.27376)
    assert forecast["value_low"] == pytest.approx(0.24996)
    assert forecast["value_high"] == pytest.approx(0.30946)
    assert published["value_low"] is None
    assert published["value_high"] is None


def test_a_real_price_from_the_own_source_has_no_range() -> None:
    start = NOW + timedelta(hours=4)
    merged, report = merge(
        _prices(True),
        [OwnSlot(start, start + timedelta(hours=1), 0.2)],
        now=NOW,
        zone=timezone.utc,
        step_minutes=60,
        currency="EUR",
    )
    assert report.replaced == 1
    replaced = merged["entries"][4]
    assert replaced["value"] == 0.2
    assert "value_low" not in replaced and "value_high" not in replaced
    # The forecast after it keeps its own.
    assert merged["entries"][5]["value_low"] is not None


def test_the_range_follows_a_formula_with_a_later_date() -> None:
    """Nine days reach past a price change, and so does the range."""
    from datetime import date, timezone

    from custom_components.energypriceforecast.formula_dates import (
        FormulaChange,
        FormulaDates,
    )
    from custom_components.energypriceforecast.retail_formula import apply_to_series

    slot = {"value": 0.10, "value_low": 0.05, "value_high": 0.15}
    series = {"entries": [
        {**slot, "start": "2026-12-31T22:00:00Z", "end": "2026-12-31T23:00:00Z"},
        {**slot, "start": "2027-01-01T00:00:00Z", "end": "2027-01-01T01:00:00Z"},
    ]}
    dates = FormulaDates(
        1.0, 0.20, (FormulaChange(date(2027, 1, 1), 1.0, 0.18),), timezone.utc
    )

    before, after = apply_to_series(series, 1.0, 0.20, None, dates)["entries"]

    assert (before["value_low"], before["value_high"]) == pytest.approx((0.25, 0.35))
    assert (after["value_low"], after["value_high"]) == pytest.approx((0.23, 0.33))


# --- Charge or wait (2.1.0) --------------------------------------------------

HIT_RATES = {
    "available": True,
    "unit": "EUR/kWh",
    "price_basis": "exchange_price_without_taxes_and_fees",
    "minimum_hit_rate": 0.7,
    "views": [
        {
            "from_hours": 0,
            "steps": [
                {"forecast_saving_from": 0, "hit_rate": 0.5, "mean_saving": 0},
                {"forecast_saving_from": 0.05, "hit_rate": 0.9, "mean_saving": 0.04},
            ],
        }
    ],
}


async def _charge_sensor(hass, model: str = "v2", table=HIT_RATES, **data):
    entries = _entries(True)
    for entry in entries[30:34]:
        entry["value"] = 0.02
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="DE",
        version=3,
        data={
            "market": "DE",
            "horizon_hours": 48,
            "window_hours": 4,
            "update_interval_minutes": 30,
            "retail_source": "off",
            "forecast_model": model,
            **data,
        },
    )
    entry.add_to_hass(hass)
    path = "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
    summary = {**_summary(True), "wait_or_charge": table}
    prices = {**_prices(True), "entries": entries}
    with (
        patch(f"{path}.async_get_summary", new=AsyncMock(return_value=summary)),
        patch(f"{path}.async_get_prices", new=AsyncMock(return_value=prices)),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_charge_or_wait"
    )
    return entry, entity_id and hass.states.get(entity_id)


async def test_charge_or_wait_names_window_certainty_and_amount(hass, freezer) -> None:
    freezer.move_to(NOW)
    _, state = await _charge_sensor(hass, charge_energy_kwh=40)
    assert state.state == "wait"
    shown = state.attributes
    assert shown["start"] == (NOW + timedelta(hours=30)).isoformat()
    assert shown["end"] == (NOW + timedelta(hours=34)).isoformat()
    assert (shown["certainty_percent"], shown["expected_saving"]) == (90, 0.04)
    assert (shown["expected_saving_total"], shown["currency"]) == (1.6, "EUR")
    assert shown["wait_until_at_most"] == (NOW + timedelta(days=5)).isoformat()


async def test_charge_or_wait_uses_the_own_formula(hass, freezer) -> None:
    """The factor scales the saving; the surcharge is in both windows."""
    freezer.move_to(NOW)
    _, state = await _charge_sensor(
        hass, retail_source="formula", retail_factor=1.19, retail_surcharge=0.18
    )
    assert state.state == "wait"
    assert state.attributes["expected_saving"] == round(0.04 * 1.19, 4)
    assert state.attributes["average_price"] == round(0.02 * 1.19 + 0.18, 4)
    assert state.attributes["expected_saving_total"] is None


@pytest.mark.parametrize("table", [None, {**HIT_RATES, "unit": "CZK/kWh"}])
async def test_charge_or_wait_is_unavailable_without_fitting_hit_rates(
    hass, freezer, table
) -> None:
    freezer.move_to(NOW)
    _, state = await _charge_sensor(hass, table=table)
    assert state.state == "unavailable"


async def test_charge_or_wait_exists_with_the_new_model_only(hass, freezer) -> None:
    freezer.move_to(NOW)
    _, state = await _charge_sensor(hass, model="v1")
    assert state is None


async def test_charge_or_wait_counts_patience_across_a_restart(
    hass, freezer, hass_storage
) -> None:
    freezer.move_to(NOW)
    entry, _ = await _charge_sensor(hass)
    stored = hass_storage[f"{DOMAIN}_{entry.entry_id}_charge_or_wait"]["data"]
    assert stored["waiting_since"] == NOW.isoformat()
    path = "custom_components.energypriceforecast.api.EnergyPriceForecastApi"
    freezer.move_to(NOW + timedelta(hours=2))
    prices = {**_prices(True), "entries": entry.runtime_data.price_series["entries"]}
    summary = {**_summary(True), "wait_or_charge": HIT_RATES}
    with (
        patch(f"{path}.async_get_summary", new=AsyncMock(return_value=summary)),
        patch(f"{path}.async_get_prices", new=AsyncMock(return_value=prices)),
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.runtime_data.charge_advice.deadline == NOW + timedelta(days=5)


def test_the_charge_settings_have_safe_defaults() -> None:
    normalized = _normalize_input(FORM)
    assert (normalized["charge_energy_kwh"], normalized["max_wait_days"]) == (0, 5)
