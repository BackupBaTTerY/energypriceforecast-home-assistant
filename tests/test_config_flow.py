"""Tests for the UI setup flow."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries, data_entry_flow

from custom_components.energypriceforecast.api import (
    EnergyPriceForecastAuthError,
    EnergyPriceForecastRetailUnavailable,
)
from custom_components.energypriceforecast.config_flow import (
    _price_unit,
    _schema,
    _validate_cheapest_hours_selection,
    _validate_postal_code,
    _validate_retail_selection,
)
from custom_components.energypriceforecast import async_migrate_entry
from custom_components.energypriceforecast.const import (
    CONF_CHEAPEST_HOURS_COUNT,
    CONF_CHEAPEST_HOURS_WINDOW_HOURS,
    CONF_HORIZON_HOURS,
    CONF_MARKET,
    CONF_RETAIL_SOURCE,
    DOMAIN,
    HORIZON_HOURS_OPTIONS,
    MAX_HORIZON_HOURS,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.energypriceforecast.dk_datahub import (
    DatahubError,
    DatahubTariff,
)
from custom_components.energypriceforecast.no_frinettleie import parse_snapshot

BASE_USER_INPUT = {
    "market": "DE",
    "horizon_hours": "48",
    "window_hours": 4,
    "api_key": "",
    "retail_source": "off",
    "update_interval_minutes": 30,
    "cheapest_hours_count": 0,
}


async def _formula_step(hass, result, factor=1.19, surcharge=0.1):
    """Walk through the step that asks for the formula's two numbers."""
    if result["step_id"] == "retail_net":
        # A new formula opens as VAT and net amount; these tests type the
        # two stored numbers directly.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"retail_vat": 0, "retail_net_amount": 0, "retail_switch_input": True},
        )
    assert result["step_id"] == "retail_formula"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"retail_factor": factor, "retail_surcharge": surcharge},
    )


async def _postal_step(hass, result, postal_code="10115"):
    """Walk through the step that asks for the German postal code."""
    assert result["step_id"] == "retail_postal"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"postal_code": postal_code}
    )


async def test_user_flow(hass) -> None:
    """A valid market creates a config entry."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is data_entry_flow.FlowResultType.FORM

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["title"] == "Energy Price Forecast EU (DE)"
    assert result["data"]["horizon_hours"] == 48
    assert "api_key" not in result["data"]
    assert result["data"]["retail_source"] == "off"
    assert "retail_pricing" not in result["data"]
    assert result["data"]["update_interval_minutes"] == 30
    assert result["data"]["cheapest_hours_count"] == 0


async def test_user_flow_rejects_the_estimate_for_unsupported_market(hass) -> None:
    """The estimate on an unsupported market fails before any API call."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ) as mock_validate:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "BE", "retail_source": "estimate"},
        )

    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"]["base"] == "retail_not_supported"
    mock_validate.assert_not_called()


async def test_user_flow_accepts_an_own_formula_in_any_market(hass) -> None:
    """The formula needs no estimate, so Belgium can have a retail price too."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "BE", "retail_source": "formula"},
        )
        # The first form no longer asks for the numbers: they get a step of
        # their own, and only when a formula was chosen.
        assert result["step_id"] == "retail_net"
        assert {str(key) for key in result["data_schema"].schema} == {
            "retail_vat",
            "retail_net_amount",
            "retail_add_change",
            "retail_switch_input",
        }
        result = await _formula_step(hass, result, factor=1.21, surcharge=0.02)

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["retail_source"] == "formula"
    assert result["data"]["retail_factor"] == pytest.approx(1.21)
    assert result["data"]["retail_surcharge"] == pytest.approx(0.02)
    # No postal code needed: the formula does not look up any grid fee.
    assert "postal_code" not in result["data"]


async def test_the_german_estimate_asks_for_the_postal_code_alone(hass) -> None:
    """One field, in a step of its own, and only where it is needed."""
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            "._validate_retail_access",
            new=AsyncMock(return_value=None),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "DE", "retail_source": "estimate"},
        )
        assert result["step_id"] == "retail_postal"
        assert {str(key) for key in result["data_schema"].schema} == {"postal_code"}

        # Submitting it empty is where "it is required" belongs now.
        empty = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"postal_code": ""}
        )
        assert empty["step_id"] == "retail_postal"
        assert empty["errors"]["base"] == "postal_code_required"

        result = await _postal_step(hass, empty)

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["postal_code"] == "10115"
    # Nothing of the formula is stored for an estimate.
    assert "retail_factor" not in result["data"]


async def test_an_estimate_outside_germany_asks_for_nothing_more(hass) -> None:
    """Every other estimate market uses country-wide assumptions."""
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            "._validate_retail_access",
            new=AsyncMock(return_value=None),
        ) as mock_retail,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "NL", "retail_source": "estimate"},
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert "postal_code" not in result["data"]
    # The estimate is still probed - just without a postal code to wait for.
    mock_retail.assert_awaited_once()


async def test_retail_off_asks_for_nothing_at_all(hass) -> None:
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert not any(
        key in result["data"]
        for key in ("postal_code", "retail_factor", "retail_surcharge")
    )


async def test_reconfigure_drops_the_old_retail_checkbox(hass) -> None:
    """The first save in 1.6.0 stores the source alone, not both."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={
            **BASE_USER_INPUT,
            "horizon_hours": 48,
            "retail_pricing": True,
            "retail_source": "estimate",
            "postal_code": "10115",
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "retail_source": "formula"},
        )
        result = await _formula_step(hass, result, factor=1.19, surcharge=0.25)
        await hass.async_block_till_done()

    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["retail_source"] == "formula"
    assert entry.data["retail_factor"] == pytest.approx(1.19)
    assert "retail_pricing" not in entry.data
    # The postal code belonged to the estimate it just left.
    assert "postal_code" not in entry.data


async def test_moving_an_estimate_out_of_germany_drops_the_postal_code(hass) -> None:
    """Only Germany prices the grid fee locally, so elsewhere the code would
    be sent with every request without ever being used."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={
            **BASE_USER_INPUT,
            "retail_source": "estimate",
            "postal_code": "10115",
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            "._validate_retail_access",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "NL", "retail_source": "estimate"},
        )
        await hass.async_block_till_done()

    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert entry.data["market"] == "NL"
    assert entry.data["retail_source"] == "estimate"
    assert "postal_code" not in entry.data


async def test_user_flow_rejects_malformed_postal_code(hass) -> None:
    """A postal code that is not 5 digits fails before any API call."""
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            "._validate_retail_access",
            new=AsyncMock(return_value=None),
        ) as mock_retail,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "DE", "retail_source": "estimate"},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"postal_code": "abc"}
        )

    assert result["step_id"] == "retail_postal"
    assert result["errors"]["base"] == "invalid_postal_code"
    mock_retail.assert_not_awaited()


async def test_user_flow_surfaces_retail_unavailable_error(hass) -> None:
    """A failed probe is reported where the postal code was entered."""
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            "._validate_retail_access",
            new=AsyncMock(side_effect=EnergyPriceForecastRetailUnavailable("boom")),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "DE", "retail_source": "estimate"},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"postal_code": "10115"}
        )

    assert result["step_id"] == "retail_postal"
    assert result["errors"]["base"] == "retail_unavailable"


async def test_user_flow_surfaces_auth_error(hass) -> None:
    """A rejected API key maps to invalid_auth."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(side_effect=EnergyPriceForecastAuthError("boom")),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**BASE_USER_INPUT, "api_key": "some-key-123456"}
        )

    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"]["base"] == "invalid_auth"


async def test_user_flow_aborts_on_duplicate_market(hass) -> None:
    """The same market cannot be configured twice."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def test_withdrawn_horizon_does_not_break_the_form() -> None:
    """A stored 168 must render as a valid option, not raise.

    168 was offered until the forecast was confirmed to never exceed
    MAX_HORIZON_HOURS. Entries are migrated on load, but voluptuous
    validates a Required field's default whenever the key is missing from
    the input, so a stale entry reaching the form must still degrade to the
    nearest offered horizon instead of raising.
    """
    schema = _schema({CONF_HORIZON_HOURS: 168})

    validated = schema({})

    assert validated[CONF_HORIZON_HOURS] == str(MAX_HORIZON_HOURS)


def test_horizon_options_stay_within_the_forecast_ceiling() -> None:
    """Nothing may be offered that the forecast cannot actually deliver."""
    assert max(HORIZON_HOURS_OPTIONS) == MAX_HORIZON_HOURS


async def test_migration_clamps_a_withdrawn_horizon(hass) -> None:
    """An existing entry on 168 is rewritten to the real ceiling on load."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id="DE",
        data={**BASE_USER_INPUT, CONF_HORIZON_HOURS: 168},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.data[CONF_HORIZON_HOURS] == MAX_HORIZON_HOURS
    assert entry.version == 3


async def test_migration_leaves_a_valid_horizon_alone(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        unique_id="NL",
        data={**BASE_USER_INPUT, CONF_HORIZON_HOURS: 48},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.data[CONF_HORIZON_HOURS] == 48
    assert entry.version == 3


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize(
    ("stored", "expected_source"),
    [({"retail_pricing": True}, "estimate"), ({"retail_pricing": False}, "off"), ({}, "off")],
)
async def test_migration_turns_the_retail_checkbox_into_a_source(
    hass, version, stored, expected_source
) -> None:
    """A ticked box always meant the estimate, and that is what it becomes.

    Anything else would silently change the prices of the users who had it on,
    or give a retail price to those who never asked for one.
    """
    old = {k: v for k, v in BASE_USER_INPUT.items() if k != "retail_source"}
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=version,
        unique_id="DE",
        data={**old, "postal_code": "10115", **stored},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    assert entry.version == 3
    assert entry.data["retail_source"] == expected_source
    # The box stays until the next reconfigure, so a rollback to 1.5.x
    # still finds it; nothing in 1.6.0 reads it.
    assert entry.data.get("retail_pricing") == stored.get("retail_pricing")
    # The postal code belongs to the estimate and stays with it.
    assert entry.data["postal_code"] == "10115"


def test_schema_default_horizon_survives_validation_when_stored_as_int() -> None:
    """A previously-stored int horizon_hours must not crash schema validation.

    _normalize_input() stores horizon_hours as an int, and reconfigure
    seeds _schema()'s defaults straight from the stored config entry -
    but horizon_hours is a SelectSelector whose options are strings.
    voluptuous substitutes and validates a Required field's default
    whenever the key is missing from the input, so an int default there
    used to fail SelectSelector's strict internal str check.
    """
    schema = _schema({"horizon_hours": 48})

    validated = schema({})

    assert validated["horizon_hours"] == "48"


@pytest.mark.parametrize(
    ("data", "expected_error"),
    [
        ({CONF_MARKET: "DE", CONF_RETAIL_SOURCE: "off"}, None),
        ({CONF_MARKET: "BE", CONF_RETAIL_SOURCE: "estimate"}, "retail_not_supported"),
        ({CONF_MARKET: "CH", CONF_RETAIL_SOURCE: "estimate"}, "retail_not_supported"),
        ({CONF_MARKET: "DE", CONF_RETAIL_SOURCE: "estimate"}, None),
        ({CONF_MARKET: "NL", CONF_RETAIL_SOURCE: "estimate"}, None),
        # A formula works in every market, and its numbers are checked in the
        # step that asks for them rather than here.
        ({CONF_MARKET: "BE", CONF_RETAIL_SOURCE: "formula"}, None),
        ({CONF_MARKET: "CH", CONF_RETAIL_SOURCE: "formula"}, None),
    ],
)
def test_validate_retail_selection(data, expected_error) -> None:
    """The first form decides only what it can see."""
    assert _validate_retail_selection(data) == expected_error


@pytest.mark.parametrize(
    ("postal_code", "expected_error"),
    [
        ("10115", None),
        ("  10115  ", None),
        ("", "postal_code_required"),
        (None, "postal_code_required"),
        ("1234", "invalid_postal_code"),
        ("abcde", "invalid_postal_code"),
    ],
)
def test_validate_postal_code(postal_code, expected_error) -> None:
    """Checked in the step that asks for it, before any API call."""
    assert _validate_postal_code(postal_code) == expected_error


@pytest.mark.parametrize(
    ("count", "window_hours", "expected_error"),
    [
        (0, 24, None),
        (12, 24, None),
        (24, 24, None),
        (25, 24, "cheapest_hours_exceeds_window"),
        (48, 24, "cheapest_hours_exceeds_window"),
    ],
)
def test_validate_cheapest_hours_selection(count, window_hours, expected_error) -> None:
    """N (count) must never exceed X (the block length)."""
    data = {
        CONF_CHEAPEST_HOURS_COUNT: count,
        CONF_CHEAPEST_HOURS_WINDOW_HOURS: window_hours,
    }
    assert _validate_cheapest_hours_selection(data) == expected_error


async def test_user_flow_rejects_cheapest_hours_count_above_window(hass) -> None:
    """Picking more cheapest hours than the block is long fails before any API call."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ) as mock_validate:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **BASE_USER_INPUT,
                "cheapest_hours_count": 30,
                "cheapest_hours_window_hours": 24,
            },
        )

    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["errors"]["base"] == "cheapest_hours_exceeds_window"
    mock_validate.assert_not_called()


async def test_user_flow_accepts_weekend_and_block_settings(hass) -> None:
    """The new block/weekend fields normalize to ints and get stored."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **BASE_USER_INPUT,
                "cheapest_hours_count": 24,
                "cheapest_hours_window_hours": 48,
                "cheapest_hours_start_hour": 6,
                "weekend_hours_count": 8,
            },
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["cheapest_hours_window_hours"] == 48
    assert result["data"]["cheapest_hours_start_hour"] == 6
    assert result["data"]["weekend_hours_count"] == 8


@pytest.mark.parametrize(
    ("greenest_count", "window_hours", "expected_error"),
    [
        (0, 24, None),
        (24, 24, None),
        (25, 24, "greenest_hours_exceeds_window"),
    ],
)
def test_validate_greenest_hours_selection(
    greenest_count, window_hours, expected_error
) -> None:
    """The CO2 plan shares the block, so it shares the block's ceiling."""
    data = {
        CONF_CHEAPEST_HOURS_COUNT: 0,
        CONF_CHEAPEST_HOURS_WINDOW_HOURS: window_hours,
        "greenest_hours_count": greenest_count,
    }
    assert _validate_cheapest_hours_selection(data) == expected_error


def test_a_missing_greenest_count_is_not_an_error() -> None:
    """Entries saved before 1.2.0 have no such key, and that means "off"."""
    data = {
        CONF_CHEAPEST_HOURS_COUNT: 4,
        CONF_CHEAPEST_HOURS_WINDOW_HOURS: 24,
    }
    assert _validate_cheapest_hours_selection(data) is None


async def test_user_flow_stores_the_local_currency_choice(hass) -> None:
    """The checkbox is saved on the entry as a plain boolean."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**BASE_USER_INPUT, "market": "CZ", "local_currency": True},
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["local_currency"] is True


async def test_local_currency_is_off_unless_ticked(hass) -> None:
    """Left alone, every market keeps the currency it had before."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["local_currency"] is False


# The formula a network tariff needs, in Germany, with a tariff to enter.
TARIFF_INPUT = {
    **BASE_USER_INPUT,
    "retail_source": "formula",
    "tou_source": "manual",
}
DANISH_WINDOWS = {
    "tou_low_windows": "00:00-06:00",
    "tou_peak_windows": "17:00-21:00",
    "tou_weekend": "like_weekday",
    "tou_winter": True,
    "tou_winter_from": 10,
    "tou_winter_to": 3,
}
# How an entry set up before 1.19.0 stores the same windows: whole hours.
DANISH_HOURS = {
    "tou_low_start": 0,
    "tou_low_end": 6,
    "tou_peak_start": 17,
    "tou_peak_end": 21,
    "tou_weekend": "like_weekday",
    "tou_winter": True,
    "tou_winter_from": 10,
    "tou_winter_to": 3,
}


def _fields(result) -> set[str]:
    return {str(key) for key in result["data_schema"].schema}


def _suggested(result, field: str):
    """What a form field starts with when it is suggested, not defaulted."""
    for key in result["data_schema"].schema:
        if str(key) == field:
            return (key.description or {}).get("suggested_value")
    raise KeyError(field)


async def test_a_manual_tariff_is_asked_in_two_more_steps(hass) -> None:
    """Windows first, then exactly the amounts those windows use."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], TARIFF_INPUT
        )
        result = await _formula_step(hass, result)
        assert result["step_id"] == "tariff_windows"
        # Nothing was prefilled, so the form does not mention a source.
        assert result["description_placeholders"]["prefill"] == ""

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], DANISH_WINDOWS
        )
        assert result["step_id"] == "tariff_rates"
        # A peak window and winter prices: all six amounts are asked for.
        assert _fields(result) == {
            "tou_rate_low",
            "tou_rate_standard",
            "tou_rate_peak",
            "tou_winter_rate_low",
            "tou_winter_rate_standard",
            "tou_winter_rate_peak",
        }
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "tou_rate_low": 0.0429,
                "tou_rate_standard": 0.0644,
                "tou_rate_peak": 0.1674,
                "tou_winter_rate_low": 0.0653,
                "tou_winter_rate_standard": 0.1959,
                "tou_winter_rate_peak": 0.5877,
            },
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data["tou_source"] == "manual"
    assert data["tou_low_windows"] == "00:00-06:00"
    assert data["tou_peak_windows"] == "17:00-21:00"
    assert "tou_low_start" not in data
    assert data["tou_winter"] is True
    assert data["tou_winter_rate_peak"] == pytest.approx(0.5877)
    assert "tou_tariff" not in data


async def test_a_two_level_tariff_asks_for_two_amounts(hass) -> None:
    """No peak window and no winter: the form does not ask for them."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], TARIFF_INPUT
        )
        result = await _formula_step(hass, result)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **DANISH_WINDOWS,
                "tou_low_windows": "22:00-06:00",
                "tou_peak_windows": "",
                "tou_weekend": "low",
                "tou_winter": False,
            },
        )

    assert result["step_id"] == "tariff_rates"
    assert _fields(result) == {"tou_rate_low", "tou_rate_standard"}


async def test_overlapping_windows_are_sent_back(hass) -> None:
    """An hour listed as both cheap and expensive is a misread price sheet."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], TARIFF_INPUT
        )
        result = await _formula_step(hass, result)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**DANISH_WINDOWS, "tou_low_windows": "00:00-06:00, 17:00-17:30"},
        )

    assert result["step_id"] == "tariff_windows"
    assert result["errors"]["base"] == "tou_windows_overlap"


async def _windows_step(hass):
    """A new flow up to the step that asks for the windows."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], TARIFF_INPUT
    )
    return await _formula_step(hass, result)


async def test_a_modul_3_sheet_with_two_peaks_on_the_quarter_hour(hass) -> None:
    """Lars's case: several peak windows a day, not on the full hour."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await _windows_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **DANISH_WINDOWS,
                "tou_low_windows": "0-6; 13:00 - 15:00",
                "tou_peak_windows": "07:00–09:00, 17:15-20:45",
                "tou_winter": False,
            },
        )
        assert result["step_id"] == "tariff_rates"
        assert _fields(result) == {"tou_rate_low", "tou_rate_standard", "tou_rate_peak"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"tou_rate_low": 0.03, "tou_rate_standard": 0.08, "tou_rate_peak": 0.14},
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["tou_low_windows"] == "00:00-06:00, 13:00-15:00"
    assert result["data"]["tou_peak_windows"] == "07:00-09:00, 17:15-20:45"


@pytest.mark.parametrize("text", ["17:10-20:00", "abends", "17:00-17:00"])
async def test_windows_that_cannot_be_read_are_sent_back(hass, text) -> None:
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await _windows_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**DANISH_WINDOWS, "tou_peak_windows": text}
        )

    assert result["step_id"] == "tariff_windows"
    assert result["errors"]["base"] == "tou_windows_invalid"
    # What was typed stays in the field, so it can be corrected.
    assert _suggested(result, "tou_peak_windows") == text


@pytest.mark.parametrize(
    ("changes", "expected_error"),
    [
        # The estimate has a grid fee of its own; a second would double it.
        ({"retail_source": "estimate"}, "tou_needs_formula"),
        ({"retail_source": "off"}, "tou_needs_formula"),
        # Looking the tariff up only works where it is published.
        ({"tou_source": "datahub"}, "tou_not_supported"),
    ],
)
async def test_a_tariff_needs_the_formula_and_the_right_market(
    hass, changes, expected_error
) -> None:
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ) as mock_validate:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**TARIFF_INPUT, **changes}
        )

    assert result["step_id"] == "user"
    assert result["errors"]["base"] == expected_error
    mock_validate.assert_not_called()


async def test_denmark_looks_the_tariff_up(hass) -> None:
    radius = DatahubTariff(
        gln="5790000705689", owner="Radius Elnet A/S", code="DT_C_01", note="Nettarif C"
    )
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            ".async_list_household_tariffs",
            new=AsyncMock(return_value=[radius]),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**TARIFF_INPUT, "market": "DK1", "tou_source": "datahub"},
        )
        result = await _formula_step(hass, result)
        assert result["step_id"] == "tariff_lookup"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"tou_tariff": radius.value}
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["tou_tariff"] == "5790000705689|DT_C_01"
    # A looked-up tariff carries none of the typed-in fields.
    assert "tou_rate_low" not in result["data"]


async def test_denmark_says_when_the_list_cannot_be_fetched(hass) -> None:
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow"
            ".async_list_household_tariffs",
            new=AsyncMock(side_effect=DatahubError("429")),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**TARIFF_INPUT, "market": "DK1", "tou_source": "datahub"},
        )
        result = await _formula_step(hass, result)

    assert result["step_id"] == "tariff_lookup"
    assert result["errors"]["base"] == "datahub_unavailable"


ELVIA = """## Elvia AS
GLN: 7080005046220 | Sist oppdatert: 2026-06-05
Kundegrupper: husholdning, fritid
Energiledd grunnpris: 16.99 øre/kWh (eks. avgifter)
Energiledd unntak:
  - Virkedag: 28.99 øre/kWh | timer 6-21 | dager: virkedag
"""


async def test_norway_starts_from_the_grid_operators_collected_tariff(hass) -> None:
    """The fields arrive filled in, and the user still sees and confirms them."""
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow.async_load_operators",
            new=AsyncMock(return_value=parse_snapshot(ELVIA)),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**TARIFF_INPUT, "market": "NO1"}
        )
        result = await _formula_step(hass, result)
        assert result["step_id"] == "tariff_prefill"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"tou_operator": "7080005046220"}
        )
        assert result["step_id"] == "tariff_windows"
        assert result["description_placeholders"]["prefill"] == (
            "\n\nElvia AS, 2026-06-05"
        )
        windows = result["data_schema"]({})
        assert _suggested(result, "tou_low_windows") == "22:00-06:00"
        assert _suggested(result, "tou_peak_windows") == ""
        assert windows["tou_weekend"] == "low"

        # The form shows the suggestions in the fields, so they come back.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**windows, "tou_low_windows": "22:00-06:00", "tou_peak_windows": ""},
        )
        assert result["step_id"] == "tariff_rates"
        rates = result["data_schema"]({})
        assert rates["tou_rate_low"] == pytest.approx(0.1699)
        assert rates["tou_rate_standard"] == pytest.approx(0.2899)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], rates
        )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"]["tou_rate_standard"] == pytest.approx(0.2899)


async def test_norway_without_a_choice_types_everything_in(hass) -> None:
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.config_flow.async_load_operators",
            new=AsyncMock(return_value=parse_snapshot(ELVIA)),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**TARIFF_INPUT, "market": "NO1"}
        )
        result = await _formula_step(hass, result)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {}
        )

    assert result["step_id"] == "tariff_windows"
    assert _suggested(result, "tou_low_windows") == ""


async def test_switching_the_tariff_off_drops_its_fields(hass) -> None:
    """An entry must not carry amounts from a tariff it no longer uses."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={
            **TARIFF_INPUT,
            "horizon_hours": 48,
            **DANISH_WINDOWS,
            "tou_rate_low": 0.04,
            "tou_rate_standard": 0.06,
            "tou_rate_peak": 0.17,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**TARIFF_INPUT, "tou_source": "off"}
        )
        result = await _formula_step(hass, result)
        await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["tou_source"] == "off"
    assert not any(key.startswith("tou_") and key != "tou_source" for key in entry.data)


async def test_reconfiguring_starts_from_the_stored_tariff(hass) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={
            **TARIFF_INPUT,
            "horizon_hours": 48,
            **DANISH_WINDOWS,
            "tou_rate_low": 0.04,
            "tou_rate_standard": 0.06,
            "tou_rate_peak": 0.17,
        },
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], TARIFF_INPUT
        )
        result = await _formula_step(hass, result)

    assert result["step_id"] == "tariff_windows"
    windows = result["data_schema"]({})
    assert _suggested(result, "tou_peak_windows") == "17:00-21:00"
    assert windows["tou_winter_from"] == 10


async def test_an_entry_from_before_quarter_hours_moves_to_text(hass) -> None:
    """Whole hours stored by 1.18 are offered as text and replaced on save."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={
            **TARIFF_INPUT,
            "horizon_hours": 48,
            **DANISH_HOURS,
            "tou_rate_low": 0.04,
            "tou_rate_standard": 0.06,
            "tou_rate_peak": 0.17,
            "tou_winter_rate_low": 0.05,
            "tou_winter_rate_standard": 0.07,
            "tou_winter_rate_peak": 0.2,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.energypriceforecast.config_flow._validate_input",
            new=AsyncMock(return_value=None),
        ),
        patch(
            "custom_components.energypriceforecast.async_setup_entry",
            return_value=True,
        ),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], TARIFF_INPUT
        )
        result = await _formula_step(hass, result)
        assert _suggested(result, "tou_low_windows") == "00:00-06:00"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {**DANISH_WINDOWS, "tou_peak_windows": "17:15-20:45"},
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], result["data_schema"]({})
        )
        await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["tou_peak_windows"] == "17:15-20:45"
    assert not {"tou_low_start", "tou_low_end", "tou_peak_start", "tou_peak_end"} & set(
        entry.data
    )


async def test_the_tariff_defaults_to_the_markets_own_quarter_hours(hass) -> None:
    """Nobody gets a different behaviour by upgrading."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], BASE_USER_INPUT
        )

    assert result["data"]["price_resolution"] == "quarter_hourly"


async def test_an_hourly_tariff_is_stored_as_chosen(hass) -> None:
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**BASE_USER_INPUT, "price_resolution": "hourly"}
        )

    assert result["data"]["price_resolution"] == "hourly"


async def test_an_unknown_resolution_falls_back_to_the_market(hass) -> None:
    """A value from a hand-edited entry must not reach the API."""
    from custom_components.energypriceforecast.config_flow import _normalize_input

    normalized = _normalize_input({**BASE_USER_INPUT, "price_resolution": "monthly"})

    assert normalized["price_resolution"] == "quarter_hourly"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (3.5, 3.5),
        ("3.5", 3.5),
        (4, 4),
        (4.0, 4),
        # Anything between quarter hours snaps to one: the API prices slots,
        # not arbitrary minutes.
        (3.6, 3.5),
        (3.4, 3.5),
        (0.5, 1),
        (36, 24),
    ],
)
def test_window_hours_are_kept_in_quarter_hours(raw, expected) -> None:
    from custom_components.energypriceforecast.config_flow import _window_hours

    value = _window_hours(raw)

    assert value == expected
    # A whole number stays an int, so an entry from before quarter hours
    # existed keeps sending "4" rather than "4.0".
    assert isinstance(value, int) == float(expected).is_integer()


async def test_a_three_and_a_half_hour_window_survives_the_flow(hass) -> None:
    """The charge takes as long as it takes - the setup must not round it."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**BASE_USER_INPUT, "window_hours": 3.5}
        )

    assert result["data"]["window_hours"] == 3.5


async def test_an_expensive_hours_count_is_stored(hass) -> None:
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**BASE_USER_INPUT, "expensive_hours_count": 3}
        )

    assert result["data"]["expensive_hours_count"] == 3


async def test_more_expensive_hours_than_the_block_is_refused(hass) -> None:
    """Three dearest hours out of a two-hour block can never be satisfied."""
    with patch(
        "custom_components.energypriceforecast.config_flow._validate_input",
        new=AsyncMock(return_value=None),
    ) as mock_validate:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                **BASE_USER_INPUT,
                "expensive_hours_count": 3,
                "cheapest_hours_window_hours": 2,
            },
        )

    assert result["step_id"] == "user"
    assert result["errors"]["base"] == "expensive_hours_exceeds_window"
    mock_validate.assert_not_called()


# The unit the retail-formula and grid-charge forms ask amounts in must be the
# unit the API answers the market in. Switzerland and Romania were labelled
# EUR/kWh until 1.21.1 while their prices came in CHF and RON, so a surcharge
# typed in euro was added to lei - about five times too small.
@pytest.mark.parametrize(
    ("data", "unit"),
    [
        ({CONF_MARKET: "DE"}, "EUR/kWh"),
        ({CONF_MARKET: "BG"}, "EUR/kWh"),
        ({CONF_MARKET: "CH"}, "CHF/kWh"),
        ({CONF_MARKET: "RO"}, "RON/kWh"),
        ({CONF_MARKET: "GB"}, "GBP/kWh"),
        ({CONF_MARKET: "DK2"}, "DKK/kWh"),
        ({CONF_MARKET: "NO4"}, "NOK/kWh"),
        ({CONF_MARKET: "CZ"}, "EUR/kWh"),
        ({CONF_MARKET: "CZ", "local_currency": True}, "CZK/kWh"),
        ({CONF_MARKET: "SE3", "local_currency": True}, "SEK/kWh"),
        ({CONF_MARKET: "CH", "local_currency": True}, "CHF/kWh"),
    ],
)
def test_form_unit_matches_the_currency_the_api_answers_in(data, unit) -> None:
    assert _price_unit(data) == unit
