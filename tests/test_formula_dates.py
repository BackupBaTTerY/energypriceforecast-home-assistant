"""Formulas with a "valid from" date, and typing them net (1.25.0)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant import config_entries, data_entry_flow
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.energypriceforecast.const import DOMAIN
from custom_components.energypriceforecast.formula_check import (
    notice_wanted,
    placeholders,
    translation_key,
)
from custom_components.energypriceforecast.formula_dates import (
    FormulaChange,
    FormulaDates,
    formula_dates,
    from_net,
    next_start,
    stored_changes,
    to_net,
)
from custom_components.energypriceforecast.retail_formula import (
    apply_to_series,
    apply_to_summary,
    plan_basis,
)

from .test_config_flow import BASE_USER_INPUT
from .test_sensor import _setup_entry, _state_for_unique_id

BERLIN = ZoneInfo("Europe/Berlin")
# A real bill, August 2026, ct/kWh without VAT: procurement, grid, concession
# fee, electricity tax, offshore, CHP and grid-usage levy.
BILL_NET = round((1.81 + 8.46 + 1.32 + 2.05 + 0.941 + 0.446 + 1.56) / 100, 6)
# From 1 January 2027 the electricity tax falls from 2.05 to 0.1 ct/kWh.
JANUARY_NET = round(BILL_NET - 0.0195, 6)
DECEMBER = "2026-12-27T11:00:00+00:00"


def _dates(*changes: FormulaChange, factor=1.19, surcharge=0.20) -> FormulaDates:
    return FormulaDates(factor, surcharge, tuple(changes), BERLIN)


def test_the_bill_gives_the_price_the_bill_states() -> None:
    """3.11 ct exchange price became 23.43 ct including VAT on that bill."""
    factor, surcharge = from_net(19, BILL_NET)

    assert factor == pytest.approx(1.19)
    # The bill rounds its items before it adds them, hence the tolerance.
    assert 0.0311 * factor + surcharge == pytest.approx(0.2343, abs=0.0002)


@pytest.mark.parametrize("vat", [0, 5.5, 6, 19, 21, 25, 27])
@pytest.mark.parametrize("net", [-0.01, 0, BILL_NET, 0.68123])
def test_net_numbers_come_back_exactly_as_typed(vat, net) -> None:
    assert to_net(*from_net(vat, net)) == (vat, net)


def test_a_formula_starts_at_local_midnight() -> None:
    dates = _dates(FormulaChange(date(2027, 1, 1), 1.19, 0.17))

    # 23:00 UTC on New Year's Eve is midnight in Berlin.
    assert dates.at(datetime(2026, 12, 31, 22, 45, tzinfo=timezone.utc)) == (1.19, 0.20)
    assert dates.at(datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)) == (1.19, 0.17)


def test_the_latest_change_that_has_started_applies() -> None:
    dates = _dates(
        FormulaChange(date(2027, 1, 1), 1.19, 0.17),
        FormulaChange(date(2027, 2, 1), 1.19, 0.18),
    )

    assert [dates.on(day)[1] for day in (
        date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 31), date(2027, 2, 1)
    )] == [0.20, 0.17, 0.17, 0.18]
    assert [c.start.month for c in dates.upcoming(date(2027, 1, 1))] == [2]


def test_stored_changes_are_sorted_and_broken_ones_are_skipped() -> None:
    changes = stored_changes({"retail_changes": [
        {"from": "2027-02-01", "factor": 1.19, "surcharge": 0.18},
        {"from": "nonsense", "factor": 1.19, "surcharge": 0.1},
        {"from": "2027-03-01", "factor": 0, "surcharge": 0.1},
        {"factor": 1.19},
        None,
        {"from": "2027-01-01", "factor": 1.19, "surcharge": 0.17},
    ]})

    assert [change.start for change in changes] == [date(2027, 1, 1), date(2027, 2, 1)]
    assert stored_changes({}) == ()


def test_the_suggested_day_is_new_year_then_the_next_month() -> None:
    today = date(2026, 12, 27)
    first = FormulaChange(date(2027, 1, 1), 1.19, 0.17)

    assert next_start(today, []) == date(2027, 1, 1)
    assert next_start(today, [first]) == date(2027, 2, 1)
    assert next_start(today, [FormulaChange(date(2027, 12, 15), 1, 0)]) == date(2028, 1, 1)


def _slot(start: str, end: str, value: float) -> dict:
    return {"start": start, "end": end, "value": value, "source": "forecast"}


def test_every_slot_is_priced_with_the_formula_of_its_day() -> None:
    """Before this, New Year's Day looked as dear as New Year's Eve."""
    series = {"unit": "EUR/kWh", "entries": [
        _slot("2026-12-31T22:00:00Z", "2026-12-31T23:00:00Z", 0.10),
        _slot("2026-12-31T23:00:00Z", "2027-01-01T00:00:00Z", 0.10),
    ]}
    dates = _dates(FormulaChange(date(2027, 1, 1), 1.19, 0.17))

    retail = apply_to_series(series, 1.19, 0.20, None, dates)

    assert [entry["value"] for entry in retail["entries"]] == pytest.approx(
        [0.319, 0.289]
    )


def test_a_window_across_midnight_gets_the_average_of_both_formulas() -> None:
    summary = {"flat": {
        "current_price": 0.10,
        "cheapest_window_avg_price": 0.10,
        "cheapest_window_start": "2026-12-31T22:00:00Z",
        "cheapest_window_end": "2027-01-01T02:00:00Z",
        "best_price_window_avg_price": 0.10,
        "best_price_window_start": "2027-01-01T02:00:00Z",
        "best_price_window_end": "2027-01-01T04:00:00Z",
    }}
    dates = _dates(FormulaChange(date(2027, 1, 1), 1.19, 0.16))
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)

    flat = apply_to_summary(summary, 1.19, 0.20, None, now, dates)["flat"]

    assert flat["current_price"] == pytest.approx(0.319)
    # One hour at 0.20, three at 0.16.
    assert flat["cheapest_window_avg_price"] == pytest.approx(0.119 + 0.17)
    assert flat["best_price_window_avg_price"] == pytest.approx(0.279)


def test_plans_stored_before_keep_their_key_and_a_change_gets_its_own() -> None:
    change = FormulaChange(date(2027, 1, 1), 1.19, 0.17)

    assert plan_basis(1.19, 0.2, None, _dates()) == "formula|1.19|0.2"
    assert plan_basis(1.19, 0.2, None, _dates(change)) == (
        "formula|1.19|0.2|2027-01-01:1.19:0.17"
    )


# --- the yearly notice ----------------------------------------------------

FORMULA = {"market": "DE", "retail_source": "formula",
           "retail_factor": 1.19, "retail_surcharge": 0.20}


def _change(start: str, surcharge=0.17) -> dict:
    return {"from": start, "factor": 1.19, "surcharge": surcharge}


@pytest.mark.parametrize(
    ("start", "wanted"),
    [("2027-01-01", False), ("2027-02-01", False),
     # Says nothing about the levies of January.
     ("2027-10-01", True), ("2026-11-01", True)],
)
def test_a_year_that_was_prepared_needs_no_notice(start, wanted) -> None:
    assert notice_wanted({**FORMULA, "retail_changes": [_change(start)]}, 2027) is wanted


def test_the_notice_speaks_the_way_the_formula_was_typed(freezer) -> None:
    freezer.move_to("2028-01-02T11:00:00+00:00")
    factor, surcharge = from_net(19, 0.15)
    data = {**FORMULA, "retail_input": "net",
            "retail_changes": [{"from": "2027-01-01", "factor": factor,
                                "surcharge": surcharge}]}

    assert translation_key(data) == "formula_check_net"
    assert translation_key(FORMULA) == "formula_check"
    # The numbers in use by then, not the ones from before the change.
    values = placeholders(data, 2028)
    assert (values["vat"], values["net"]) == ("19", "0.15")


# --- the dialog -----------------------------------------------------------


async def _send(hass, result, data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


def _defaults(result) -> dict:
    return {str(key): key.default() for key in result["data_schema"].schema}


@pytest.fixture
def no_api():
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
        yield


async def _start(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    return await _send(hass, result, {**BASE_USER_INPUT, "retail_source": "formula"})


async def _reconfigure(hass, **data):
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="DE", data={**BASE_USER_INPUT, **data}
    )
    entry.add_to_hass(hass)
    first = await entry.start_reconfigure_flow(hass)
    result = await _send(hass, first, {**BASE_USER_INPUT, "retail_source": "formula"})
    return entry, first, result


async def test_a_new_formula_is_typed_like_the_bill(hass, no_api) -> None:
    result = await _start(hass)
    assert result["step_id"] == "retail_net"

    result = await _send(
        hass, result, {"retail_vat": 19, "retail_net_amount": BILL_NET}
    )

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data["retail_input"] == "net"
    assert data["retail_factor"] == pytest.approx(1.19)
    assert data["retail_surcharge"] == pytest.approx(BILL_NET * 1.19)
    # Fields of the form stay in the form.
    assert not {"retail_vat", "retail_net_amount", "retail_changes",
                "retail_add_change", "retail_switch_input"} & set(data)


async def test_two_changes_ahead(hass, freezer, no_api) -> None:
    """Electricity tax on 1 January, the other charges on 1 February."""
    freezer.move_to(DECEMBER)
    result = await _start(hass)
    result = await _send(hass, result, {
        "retail_vat": 19, "retail_net_amount": BILL_NET, "retail_add_change": True})

    assert result["step_id"] == "retail_change"
    # Starts from the numbers just typed, on the likeliest day.
    assert _defaults(result) == {
        "retail_valid_from": "2027-01-01", "retail_vat": 19,
        "retail_net_amount": BILL_NET, "retail_remove_change": False,
        "retail_add_change": False}
    result = await _send(hass, result, {
        "retail_valid_from": "2027-01-01", "retail_vat": 19,
        "retail_net_amount": JANUARY_NET, "retail_add_change": True})

    assert _defaults(result)["retail_valid_from"] == "2027-02-01"
    assert _defaults(result)["retail_net_amount"] == JANUARY_NET
    result = await _send(hass, result, {
        "retail_valid_from": "2027-02-01", "retail_vat": 19,
        "retail_net_amount": 0.15})

    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    changes = stored_changes(result["data"])
    assert [change.start for change in changes] == [date(2027, 1, 1), date(2027, 2, 1)]
    assert [to_net(c.factor, c.surcharge)[1] for c in changes] == [JANUARY_NET, 0.15]


@pytest.mark.parametrize(
    ("start", "error"),
    [("2026-12-27", "retail_change_not_ahead"),
     ("2026-01-01", "retail_change_not_ahead")],
)
async def test_a_change_must_lie_ahead(hass, freezer, no_api, start, error) -> None:
    freezer.move_to(DECEMBER)
    result = await _start(hass)
    result = await _send(hass, result, {
        "retail_vat": 19, "retail_net_amount": 0.16, "retail_add_change": True})
    result = await _send(hass, result, {
        "retail_valid_from": start, "retail_vat": 19, "retail_net_amount": 0.14})

    assert result["errors"] == {"base": error}
    # What was typed is still there.
    assert _defaults(result)["retail_net_amount"] == 0.14


async def test_one_change_per_day_and_a_way_out(hass, freezer, no_api) -> None:
    freezer.move_to(DECEMBER)
    result = await _start(hass)
    result = await _send(hass, result, {
        "retail_vat": 19, "retail_net_amount": 0.16, "retail_add_change": True})
    change = {"retail_valid_from": "2027-01-01", "retail_vat": 19,
              "retail_net_amount": 0.14}
    result = await _send(hass, result, {**change, "retail_add_change": True})
    result = await _send(hass, result, change)
    assert result["errors"] == {"base": "retail_change_same_day"}

    result = await _send(hass, result, {**change, "retail_remove_change": True})
    assert result["type"] is data_entry_flow.FlowResultType.CREATE_ENTRY
    assert len(result["data"]["retail_changes"]) == 1


async def test_cents_are_not_taken_for_euros(hass, no_api) -> None:
    """A bill says 16.59 ct; the sensors are in EUR/kWh."""
    result = await _start(hass)
    result = await _send(hass, result, {"retail_vat": 19, "retail_net_amount": 16.587})

    assert result["errors"] == {"base": "retail_amount_in_cents"}


async def test_a_known_formula_opens_the_way_it_was_typed(hass, no_api) -> None:
    entry, first, result = await _reconfigure(
        hass, retail_source="formula", retail_factor=1.19, retail_surcharge=0.2306935)

    # The first page already names the formula in use.
    assert "1.19 + 0.2306935 EUR/kWh" in first["description_placeholders"]["formula"]
    assert result["step_id"] == "retail_formula"
    assert _defaults(result)["retail_surcharge"] == 0.2306935

    # Switching shows the same formula net, before anything is saved.
    result = await _send(hass, result, {
        "retail_factor": 1.19, "retail_surcharge": 0.238, "retail_switch_input": True})
    assert result["step_id"] == "retail_net"
    assert _defaults(result)["retail_vat"] == 19
    assert _defaults(result)["retail_net_amount"] == 0.2
    assert "retail_input" not in entry.data

    result = await _send(hass, result, {"retail_vat": 19, "retail_net_amount": 0.2})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["retail_input"] == "net"
    assert entry.data["retail_surcharge"] == pytest.approx(0.238)


async def test_without_a_formula_the_first_page_says_nothing_of_one(
    hass, no_api
) -> None:
    _, first, result = await _reconfigure(hass, retail_source="off")

    assert first["description_placeholders"] == {"formula": ""}
    assert result["step_id"] == "retail_net"


async def test_a_change_that_has_passed_becomes_the_formula(
    hass, freezer, no_api
) -> None:
    freezer.move_to("2027-01-10T11:00:00+00:00")
    entry, first, result = await _reconfigure(
        hass, **FORMULA, retail_input="gross",
        retail_changes=[_change("2027-01-01", 0.17), _change("2027-02-01", 0.18)])

    note = first["description_placeholders"]["formula"]
    assert "0.17 EUR/kWh" in note and "2027-02-01" in note and "0.2 " not in note
    assert _defaults(result)["retail_surcharge"] == 0.17

    # The change still ahead is shown next, and stays when confirmed.
    result = await _send(hass, result, {
        "retail_factor": 1.19, "retail_surcharge": 0.17})
    assert result["step_id"] == "retail_change"
    assert _defaults(result)["retail_valid_from"] == "2027-02-01"
    result = await _send(hass, result, {
        "retail_valid_from": "2027-02-01", "retail_factor": 1.19,
        "retail_surcharge": 0.18})
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["retail_surcharge"] == 0.17
    assert entry.data["retail_changes"] == [_change("2027-02-01", 0.18)]


async def test_leaving_the_formula_drops_the_changes(hass, no_api) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, unique_id="BE",
        data={**BASE_USER_INPUT, **FORMULA, "market": "BE", "retail_input": "net",
              "retail_changes": [_change("2099-01-01")]})
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    await _send(hass, result, {**BASE_USER_INPUT, "market": "BE", "retail_source": "off"})
    await hass.async_block_till_done()

    assert not {"retail_input", "retail_changes", "retail_factor"} & set(entry.data)


# --- in use ---------------------------------------------------------------


async def test_the_sensor_and_the_plan_follow_the_change(hass, freezer) -> None:
    """The plan spans New Year's Eve and picks the hours that got cheaper."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-12-31T18:00:00+00:00")
    entries = [
        _slot(f"2026-12-31T{hour:02d}:00:00Z",
              f"2026-12-31T{hour + 1:02d}:00:00Z" if hour < 23
              else "2027-01-01T00:00:00Z",
              # Slightly cheaper on the exchange before midnight.
              0.10 if hour < 23 else 0.11)
        for hour in range(18, 24)
    ] + [
        _slot(f"2027-01-01T{hour:02d}:00:00Z", f"2027-01-01T{hour + 1:02d}:00:00Z", 0.11)
        for hour in range(0, 23)
    ]
    entry = await _setup_entry(
        hass,
        extra_data={
            **FORMULA,
            "retail_changes": [_change("2027-01-01", 0.17)],
            "cheapest_hours_count": 1,
            "cheapest_hours_window_hours": 24,
        },
        price_entries=entries,
    )

    coordinator = entry.runtime_data
    values = {item["start"]: item["value"] for item in coordinator.retail_data["entries"]}
    assert values["2026-12-31T22:00:00Z"] == pytest.approx(0.319)
    assert values["2026-12-31T23:00:00Z"] == pytest.approx(0.3009)
    # Dearer on the exchange, cheaper on the bill: midnight in Berlin.
    assert [hour["start"].hour for hour in coordinator.cheapest_hours] == [23]

    retail = _state_for_unique_id(hass, entry, "retail_current_price")
    assert retail.attributes["formula_surcharge"] == 0.20
    assert retail.attributes["formula_changes"] == [_change("2027-01-01", 0.17)]
    assert formula_dates(entry.data, BERLIN).on(date(2027, 1, 1)) == (1.19, 0.17)
