"""The action that hands out dashboards with the user's own entity IDs."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest
import yaml

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from custom_components.energypriceforecast.dashboard import (
    CARDS,
    SOURCES,
    TEMPLATES,
    _ENTITY,
    _JOINED,
    read_template,
)

from .test_sensor import _setup_entry

DOMAIN = "energypriceforecast"
ROOT = Path(__file__).parent.parent
COMPONENT = ROOT / "custom_components/energypriceforecast"
FULL = {"cheapest_hours_count": 3, "retail_source": "formula"}


async def _get(hass, **data):
    return await hass.services.async_call(
        DOMAIN, "get_dashboard", data, blocking=True, return_response=True
    )


def _id(hass, entry, key: str, platform: str = "sensor") -> str:
    found = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert found, key
    return found


def _used(response) -> set[str]:
    return set(
        re.findall(
            r"\b(?:sensor|binary_sensor)\.[a-z0-9_]+",
            json.dumps(response, ensure_ascii=False),
        )
    )


def _chart(view) -> dict:
    return next(
        card
        for section in view["sections"]
        for card in section["cards"]
        if card["type"] == "custom:plotly-graph"
    )


def _names(chart) -> list[str]:
    return [entity.get("name") for entity in chart["entities"]]


def test_the_installed_templates_are_the_published_ones() -> None:
    files = sorted((COMPONENT / "dashboards").glob("*.yaml"))
    assert {f.stem for f in files} == {"price-card", *(f for f, _ in CARDS.values())}
    for file in files:
        assert file.read_text(encoding="utf-8") == (
            ROOT / "examples" / file.name
        ).read_text(encoding="utf-8"), file.name


def test_every_sensor_of_the_dashboard_is_known_by_its_real_name() -> None:
    text = json.dumps(read_template("price-card"), ensure_ascii=False)
    endings = {m[2] for m in _ENTITY.finditer(text)} | set(_JOINED.findall(text))
    assert len(endings) >= 12
    entity = json.loads((COMPONENT / "translations/en.json").read_text("utf-8"))["entity"]
    names = {**entity["sensor"], **entity["binary_sensor"]}
    for ending in endings | {ending for _, ending in CARDS.values()}:
        assert slugify(names[SOURCES[ending][0]]["name"]) == ending


def test_the_action_and_its_texts_offer_the_same_templates() -> None:
    fields = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))[
        "get_dashboard"
    ]["fields"]
    assert tuple(fields["template"]["selector"]["select"]["options"]) == TEMPLATES


async def test_renamed_sensors_are_found(hass) -> None:
    """The user's names count, not the usual ones."""
    entry = await _setup_entry(hass, FULL)
    registry = er.async_get(hass)
    registry.async_update_entity(
        _id(hass, entry, "retail_current_price"), new_entity_id="sensor.mein_preis"
    )
    await hass.async_block_till_done()
    view = await _get(hass)

    assert view["type"] == "sections"
    used = _used(view)
    assert "sensor.mein_preis" in used
    assert _id(hass, entry, "is_in_cheapest_hours", "binary_sensor") in used
    known = {
        item.entity_id for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert used <= known
    assert "epf" not in json.dumps(view)
    assert "Cheapest hours" in _names(_chart(view))
    assert "Retail price per slot." in json.dumps(view)


async def test_without_retail_pricing_the_series_sensor_takes_over(hass) -> None:
    """Not "Current price": it has no average, so two tiles stayed empty."""
    entry = await _setup_entry(hass)
    view = await _get(hass)
    text = json.dumps(view)
    series = _id(hass, entry, "price_series")

    assert "retail" not in text.lower()
    assert "Exchange price per slot, without grid fees and taxes." in text
    assert "your tariff" not in text
    average = next(
        card["content"]
        for card in view["sections"][1]["cards"][1]["cards"]
        if "Today's average" in card["content"]
    )
    assert series in average
    assert "average" in hass.states.get(series).attributes
    chart = _chart(view)
    assert "Cheapest hours" not in _names(chart)
    assert "Blue bands" not in text and "Red bands: evenings" in text
    assert "8 of 10" not in text
    assert {e["entity"] for e in chart["entities"]} == {series, ""}


async def test_the_chart_is_as_long_as_the_forecast(hass) -> None:
    await _setup_entry(hass)
    chart = _chart(await _get(hass))
    assert chart["hours_to_show"] == "3d"
    assert "getDate() + 3)" in chart["time_offset"]
    assert not [n for n in _names(chart) if str(n).startswith("Range")]


async def test_the_new_model_shows_its_range_and_nine_days(hass) -> None:
    entry = await _setup_entry(
        hass,
        {"forecast_model": "v2", "horizon_hours": 240},
        summary_extra={"meta": {"used_horizon_hours": 240}},
    )
    view = await _get(hass)
    assert "the range that 8 of 10 prices are meant to fall into" in json.dumps(view)
    chart = _chart(view)
    assert chart["hours_to_show"] == "10d"
    names = _names(chart)
    first = names.index("Range, lower end")
    assert names[first + 1] == "Range (8 of 10 prices)"
    assert names[first + 2] == "Published"
    assert "CHANGE_ME" not in json.dumps(chart)

    card = await _get(hass, template="charge_or_wait")
    assert _id(hass, entry, "charge_or_wait") in card["content"]


@pytest.mark.parametrize(
    ("template", "key"),
    [("price_bars", "price_series"), ("co2_bars", "co2_series"), ("nine_days", "price_series")],
)
async def test_single_cards(hass, template, key) -> None:
    entry = await _setup_entry(hass)
    card = await _get(hass, template=template)
    assert card["type"] == "custom:plotly-graph"
    assert _used(card) == {_id(hass, entry, key)}
    assert "CHANGE_ME" not in json.dumps(card["entities"])


async def test_the_card_speaks_the_language_of_home_assistant(hass) -> None:
    hass.config.language = "de"
    await _setup_entry(hass, {"forecast_model": "v2"})
    card = await _get(hass, template="charge_or_wait")
    assert "{% set language = 'de' %}" in card["content"]


async def test_clear_words_when_there_is_nothing_to_return(hass) -> None:
    entry = await _setup_entry(hass)
    with pytest.raises(ServiceValidationError) as error:
        await _get(hass, template="charge_or_wait")
    assert error.value.translation_key == "dashboard_new_model_only"
    with pytest.raises(ServiceValidationError) as error:
        await _get(hass, config_entry_id="unknown")
    assert error.value.translation_key == "dashboard_unknown_market"

    er.async_get(hass).async_update_entity(
        _id(hass, entry, "co2_series"), disabled_by=er.RegistryEntryDisabler.USER
    )
    with pytest.raises(ServiceValidationError) as error:
        await _get(hass, template="co2_bars", config_entry_id=entry.entry_id)
    assert error.value.translation_key == "dashboard_sensor_missing"
