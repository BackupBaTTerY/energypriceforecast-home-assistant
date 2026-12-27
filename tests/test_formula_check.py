"""The yearly notice to check the own formula (1.24.1)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import data_entry_flow
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.energypriceforecast.const import DOMAIN
from custom_components.energypriceforecast.formula_check import (
    FormulaCheckRepairFlow,
    checked_year,
    issue_id,
    notice_wanted,
    placeholders,
)
from custom_components.energypriceforecast.repairs import async_create_fix_flow

from .test_config_flow import BASE_USER_INPUT, _formula_step
from .test_sensor import NOW, _setup_entry

FORMULA = {
    "retail_source": "formula",
    "retail_factor": 1.19,
    "retail_surcharge": 0.2306935,
}
# Midday on 2 January in Berlin: the new year has begun everywhere in Europe.
NEW_YEAR = "2027-01-02T11:00:00+00:00"


@pytest.mark.parametrize(
    ("data", "year", "wanted"),
    [
        # Saved before 1.24.1: counts as checked in 2026.
        (FORMULA, 2026, False),
        (FORMULA, 2027, True),
        # Saved or confirmed this year.
        ({**FORMULA, "retail_formula_year": 2027}, 2027, False),
        ({**FORMULA, "retail_formula_year": 2027}, 2028, True),
        # No formula, nothing to check: the estimate follows the server.
        ({"retail_source": "estimate"}, 2027, False),
        ({"retail_source": "off"}, 2027, False),
        ({}, 2027, False),
    ],
)
def test_when_the_notice_is_wanted(data, year, wanted) -> None:
    assert notice_wanted(data, year) is wanted


def test_an_unreadable_year_counts_as_untracked() -> None:
    assert checked_year({"retail_formula_year": "x"}) == 2026
    assert checked_year({"retail_formula_year": "2027"}) == 2027


def test_the_notice_names_the_numbers_in_use() -> None:
    assert placeholders({**FORMULA, "market": "DE"}, 2027) == {
        "market": "DE",
        "factor": "1.19",
        "surcharge": "0.2306935",
        "vat": "19",
        "net": "0.19386008",
        "year": "2027",
    }


async def test_a_new_year_raises_a_fixable_notice(hass, freezer) -> None:
    freezer.move_to(NEW_YEAR)
    entry = await _setup_entry(hass, extra_data=FORMULA)

    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry.entry_id))
    assert issue is not None
    assert issue.translation_key == "formula_check"
    assert issue.is_fixable is True
    assert issue.translation_placeholders["year"] == "2027"
    assert issue.translation_placeholders["market"] == "DE"
    assert issue.data == {"entry_id": entry.entry_id}


async def test_no_notice_in_the_year_the_formula_was_set(hass, freezer) -> None:
    freezer.move_to(NOW)
    entry = await _setup_entry(hass, extra_data=FORMULA)

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry.entry_id)) is None


async def test_no_notice_without_a_formula(hass, freezer) -> None:
    freezer.move_to(NEW_YEAR)
    entry = await _setup_entry(hass)

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry.entry_id)) is None


async def test_confirming_stores_the_year_and_clears_the_notice(
    hass, freezer
) -> None:
    freezer.move_to(NEW_YEAR)
    entry = await _setup_entry(hass, extra_data=FORMULA)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry.entry_id))

    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    assert isinstance(flow, FormulaCheckRepairFlow)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "test"
    result = await flow.async_step_init()
    assert result["type"] is data_entry_flow.FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["surcharge"] == "0.2306935"

    result = await flow.async_step_confirm({})
    await hass.async_block_till_done()

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert entry.data["retail_formula_year"] == 2027
    # The numbers themselves are left as they were.
    assert entry.data["retail_surcharge"] == pytest.approx(0.2306935)
    # The reload after saving finds the formula checked for this year.
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry.entry_id)) is None


async def test_a_removed_entry_has_nothing_to_confirm(hass) -> None:
    flow = FormulaCheckRepairFlow("gone")
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "test"
    result = await flow.async_step_init()

    assert result["type"] is data_entry_flow.FlowResultType.ABORT
    assert result["reason"] == "entry_removed"


async def test_saving_the_formula_stores_the_year(hass, freezer) -> None:
    freezer.move_to(NEW_YEAR)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="DE",
        data={**BASE_USER_INPUT, **FORMULA},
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
            result["flow_id"], {**BASE_USER_INPUT, "retail_source": "formula"}
        )
        result = await _formula_step(hass, result, factor=1.19, surcharge=0.24)
        await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["retail_formula_year"] == 2027


async def test_leaving_the_formula_drops_the_year(hass, freezer) -> None:
    freezer.move_to(NEW_YEAR)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        unique_id="BE",
        data={**BASE_USER_INPUT, "market": "BE", **FORMULA,
              "retail_formula_year": 2026},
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
            {**BASE_USER_INPUT, "market": "BE", "retail_source": "off"},
        )
        await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert "retail_formula_year" not in entry.data
