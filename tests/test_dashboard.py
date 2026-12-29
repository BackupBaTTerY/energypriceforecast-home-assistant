"""The action that hands out dashboards with the user's own entity IDs."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import re
from unittest.mock import AsyncMock, patch

import pytest
import yaml

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.util import slugify

from custom_components.energypriceforecast.dashboard import (
    CARDS,
    CARD_SECTIONS,
    SECTIONS,
    SOURCES,
    TEMPLATES,
    VIEW_SECTIONS,
    _ENTITY,
    _JOINED,
    read_template,
)

from .test_news import FETCH, _enable_news, _feed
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


def _heading(section) -> str:
    return section["cards"][0]["heading"]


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
    names = json.loads((COMPONENT / "strings.json").read_text("utf-8"))["selector"]
    sections = fields["sections"]
    for field, offered in ((fields["template"], TEMPLATES), (sections, SECTIONS)):
        select = field["selector"]["select"]
        # The label is what shows until the translation is loaded.
        options = {option["value"]: option["label"] for option in select["options"]}
        assert tuple(options) == offered
        assert options == names[select["translation_key"]]["options"]
    # The boxes ticked at the start give the dashboard as it is without a choice.
    assert sections["default"] == [name for name in SECTIONS if name in VIEW_SECTIONS]
    for file in (COMPONENT / "translations").glob("*.json"):
        texts = json.loads(file.read_text("utf-8"))["selector"]
        assert tuple(texts["dashboard_section"]["options"]) == SECTIONS, file.name


def test_every_section_of_the_template_can_be_chosen() -> None:
    headings = [_heading(section) for section in read_template("price-card")["sections"]]
    assert headings == list(VIEW_SECTIONS.values())
    assert set(SECTIONS) == {*VIEW_SECTIONS, *CARD_SECTIONS}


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


async def test_the_chart_ends_where_the_prices_end(hass) -> None:
    """A fixed number of days left more than half of it empty at 48 hours."""
    entry = await _setup_entry(hass)
    chart = _chart(await _get(hass))
    source = f"hass.states['{_id(hass, entry, 'price_series')}']"
    for field in ("hours_to_show", "time_offset"):
        assert chart[field].startswith("$ex {") and source in chart[field]
    assert not [n for n in _names(chart) if str(n).startswith("Range")]


async def test_the_co2_section_has_the_users_sensors(hass) -> None:
    entry = await _setup_entry(hass)
    view = await _get(hass)
    section = next(s for s in view["sections"] if _heading(s) == VIEW_SECTIONS["co2"])
    assert _used(section) == {
        _id(hass, entry, key)
        for key in (
            "co2_series",
            "current_co2",
            "greenest_window_average_co2",
            "greenest_window_start",
            "greenest_window_end",
        )
    }
    er.async_get(hass).async_update_entity(
        _id(hass, entry, "co2_series"), disabled_by=er.RegistryEntryDisabler.USER
    )
    assert len((await _get(hass))["sections"]) == len(view["sections"]) - 1


def _tile(text: str) -> str:
    return next(
        card["content"]
        for section in read_template("price-card")["sections"]
        for outer in section["cards"]
        for card in (outer, *outer.get("cards", ()))
        if text in card.get("content", "")
    )


@pytest.mark.parametrize(
    ("until", "text"),
    [
        ("2026-12-30T00:00:00+01:00", "until the end of **today**"),
        ("2026-12-31T00:00:00+01:00", "until the end of **tomorrow**"),
        ("2026-12-30T23:00:00+01:00", "until the end of **tomorrow**"),
        ("2026-12-31T01:00:00+01:00", "until the end of **tomorrow**"),
        ("2026-12-30T18:00:00+01:00", "until **18:00** tomorrow"),
    ],
)
async def test_the_official_prices_name_the_day(hass, freezer, until, text) -> None:
    """They always end at midnight, so the bare time never changed."""
    await hass.config.async_set_time_zone("Europe/Brussels")
    freezer.move_to("2026-12-29T09:30:00+00:00")
    content = _tile("Official prices until")
    start = content.index("{% set end = ")
    line = content[start : content.index("{% else %}Published")]
    result = Template(line, hass).async_render({"pu": until})
    assert result == f"Official prices {text}"


async def test_the_co2_tiles(hass, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/Brussels")
    freezer.move_to("2026-12-29T09:30:00+00:00")
    base = "sensor.energy_price_forecast_eu_de"
    now = Template(_tile("**CO2 now**"), hass)
    window = Template(_tile("**Greenest window**"), hass)
    assert "\u2013" in now.async_render()
    assert "Calculated as soon as" in window.async_render()

    first = datetime(2026, 12, 29, 9, tzinfo=UTC)
    hass.states.async_set(f"{base}_current_co2_intensity", "80")
    hass.states.async_set(
        f"{base}_co2_forecast_series",
        "80",
        {
            "raw_forecast": [
                {
                    "start": (first + timedelta(hours=i)).isoformat(),
                    # What lies outside the next 24 hours must not count.
                    "value": 100 if 0 <= i < 24 else 900,
                }
                for i in range(-3, 40)
            ]
        },
    )
    text = now.async_render()
    assert "80 g/kWh" in text
    assert "20% below the average of the next 24 hours" in text

    hass.states.async_set(f"{base}_greenest_window_average_co2", "71.6")
    hass.states.async_set(f"{base}_greenest_window_start", "2026-12-30T01:00:00+00:00")
    hass.states.async_set(f"{base}_greenest_window_end", "2026-12-30T04:00:00+00:00")
    text = window.async_render()
    assert "Greenest 3-hour window" in text
    assert "02:00 \u2013 05:00" in text
    assert "tomorrow \u00b7 avg 72 g/kWh" in text


async def test_the_new_model_shows_its_range_and_nine_days(hass) -> None:
    entry = await _setup_entry(
        hass,
        {"forecast_model": "v2", "horizon_hours": 240},
        summary_extra={"meta": {"used_horizon_hours": 240}},
    )
    view = await _get(hass)
    assert "the range that 8 of 10 prices are meant to fall into" in json.dumps(view)
    chart = _chart(view)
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


async def test_the_dashboard_is_put_together_from_the_chosen_sections(hass) -> None:
    with patch(FETCH, new=AsyncMock(return_value=(_feed(1), None))):
        entry = await _setup_entry(
            hass, {"forecast_model": "v2"}, before_setup=_enable_news(hass)
        )
        await hass.async_block_till_done(wait_background_tasks=True)
    whole = await _get(hass)
    assert await _get(hass, sections=list(VIEW_SECTIONS)) == whole
    by_heading = {_heading(section): section for section in whole["sections"]}

    for name in SECTIONS:
        view = await _get(hass, sections=[name])
        assert {**view, "sections": []} == {**whole, "sections": []}
        (section,) = view["sections"]
        if name in VIEW_SECTIONS:
            assert section == by_heading[VIEW_SECTIONS[name]]

    # The order of the ticks does not matter.
    view = await _get(hass, sections=["quality", "price_bars", "charge_or_wait", "now"])
    assert [_heading(section) for section in view["sections"]] == [
        "Now",
        "Charge or wait",
        "Price over the next 24 hours",
        "How good is the forecast?",
    ]
    advice, bars = (view["sections"][i]["cards"][1] for i in (1, 2))
    assert _id(hass, entry, "charge_or_wait") in advice["content"]
    assert _used(bars) == {_id(hass, entry, "price_series")}
    assert "title" not in bars
    assert "sensor.CHANGE_ME" not in json.dumps(view["sections"])


async def test_clear_words_when_a_chosen_section_is_not_possible(hass) -> None:
    entry = await _setup_entry(hass)
    for sections, reason in (
        ([], "dashboard_no_section"),
        (["now", "charge_or_wait"], "dashboard_new_model_only"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await _get(hass, sections=sections)
        assert error.value.translation_key == reason

    er.async_get(hass).async_update_entity(
        _id(hass, entry, "co2_series"), disabled_by=er.RegistryEntryDisabler.USER
    )
    with pytest.raises(ServiceValidationError) as error:
        await _get(hass, sections=["now", "co2"])
    assert error.value.translation_key == "dashboard_sensor_missing"
    assert len((await _get(hass, sections=["now"]))["sections"]) == 1


async def test_the_note_on_the_quality_figures_goes_with_them(hass) -> None:
    await _setup_entry(hass, FULL)
    note = "The figures below measure"
    assert note in json.dumps(await _get(hass))
    assert note in json.dumps(await _get(hass, sections=["price_chart", "quality"]))
    assert note not in json.dumps(await _get(hass, sections=["price_chart"]))


async def test_the_news_card_shows_the_notes(hass) -> None:
    fetch = AsyncMock(return_value=(_feed(1, 2, 3, 4, 5), None))
    with patch(FETCH, new=fetch):
        await _setup_entry(hass, before_setup=_enable_news(hass))
        await hass.async_block_till_done(wait_background_tasks=True)
    card = await _get(hass, template="news")
    text = Template(card["content"], hass).async_render()
    assert "**Note 5** (05.12.2026)" in text
    assert "Summary 5" in text
    # A list needs an empty line before it and one line for each note.
    assert "\n\n- 04.12.2026: Note 4\n- 03.12.2026: Note 3\n- 02.12.2026: Note 2" in text
    assert "Note 1" not in text
    assert "(https://energypriceforecast.eu/?lang=en&tab=updates)" in text


async def test_the_news_card_without_its_sensor(hass) -> None:
    await _setup_entry(hass)
    with pytest.raises(ServiceValidationError) as error:
        await _get(hass, sections=["now", "news"])
    assert error.value.translation_key == "dashboard_sensor_missing"
    text = Template(read_template("news-card")["content"], hass).async_render()
    assert text.startswith("No news yet.")
    assert "None" not in text
