"""The charge-or-wait card, rendered by Home Assistant's own template engine."""

import ast
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

CARD = Path(__file__).parents[1] / "examples/charge-or-wait-card.yaml"
SENSOR = "sensor.epf_charge_or_wait"


async def _render(hass, state, language="en", *, starts_in=50, **attributes):
    await hass.config.async_set_time_zone("Europe/Berlin")
    if state is not None:
        start = dt_util.utcnow() + timedelta(hours=starts_in)
        values = {
            "start": start.isoformat(),
            "end": (start + timedelta(hours=4)).isoformat(),
            "certainty_percent": None,
            "expected_saving": None,
            "expected_saving_total": None,
            "unit": "EUR/kWh",
            "currency": "EUR",
            "energy_kwh": None,
            "reason": None,
        }
        hass.states.async_set(SENSOR, state, values | attributes)
    card = yaml.safe_load(CARD.read_text(encoding="utf-8"))
    assert card["type"] == "markdown"
    assert card["content"].count("sensor.CHANGE_ME") == 1
    content = card["content"].replace("sensor.CHANGE_ME", SENSOR)
    content = content.replace("language = 'en'", f"language = '{language}'")
    text = Template(content, hass).async_render(parse_result=False)
    # Four spaces would turn a line into a code block.
    assert not any(line.startswith("    ") for line in text.splitlines())
    assert "None" not in text
    return text


async def test_waiting_names_the_saving_of_the_charge(hass) -> None:
    details = {
        "certainty_percent": 92,
        "expected_saving": 0.0587,
        "expected_saving_total": 2.35,
        "energy_kwh": 40,
    }
    text = await _render(hass, "wait", **details)
    assert "</ha-icon> Wait\n" in text
    assert "is expected to save about **2.35 €**." in text
    assert "**Certainty:** 92 %" in text and "**Energy:** 40 kWh" in text
    text = await _render(hass, "wait", "de", **details)
    assert "</ha-icon> Warten\n" in text
    assert "spart voraussichtlich etwa **2,35 €**." in text


@pytest.mark.parametrize(
    ("unit", "saving", "shown"),
    [("EUR/kWh", 0.0587, "5.9 ct/kWh"), ("NOK/kWh", 0.587, "0.587 NOK/kWh")],
)
async def test_without_an_energy_the_saving_is_per_kwh(
    hass, unit, saving, shown
) -> None:
    text = await _render(
        hass, "wait", unit=unit, currency=unit[:3], expected_saving=saving
    )
    assert f"**{shown}**" in text
    assert "Energy" not in text


async def test_charging_soon_says_why_only_when_later_was_too_unsure(hass) -> None:
    text = await _render(
        hass, "charge_soon", starts_in=5, reason="not_sure_enough", certainty_percent=72
    )
    assert "Charge soon" in text and "not certain enough" in text
    assert "Certainty" not in text
    text = await _render(hass, "charge_soon", starts_in=5, reason="cheaper_now")
    assert "within the next 24 hours." in text and "certain" not in text


async def test_a_running_window_says_now(hass) -> None:
    text = await _render(hass, "charge_soon", starts_in=-1, reason="advice_kept")
    assert "Charge now" in text and "within the next" not in text


def _texts() -> dict:
    """The language block of the card, read as the literal it is."""
    content = yaml.safe_load(CARD.read_text(encoding="utf-8"))["content"]
    block = content.split("{% set texts = ", 1)[1].split(" %}", 1)[0]
    return ast.literal_eval(block)


def test_every_language_has_every_text() -> None:
    texts = _texts()
    assert len(texts) == 20
    for language, text in texts.items():
        assert text.keys() == texts["en"].keys(), language
        assert len(text["days"]) == len(text["short"]) == 7, language
        assert "{when}" in text["sentence"] and "{saving}" in text["sentence"]
        assert "{day}" in text["when"] and "{time}" in text["when"]


@pytest.mark.parametrize("language", _texts())
async def test_every_language_renders_both_answers(hass, language) -> None:
    text = await _render(
        hass,
        "wait",
        language,
        certainty_percent=92,
        expected_saving=0.0587,
        expected_saving_total=2.35,
        energy_kwh=40,
    )
    assert f"</ha-icon> {_texts()[language]['wait']}\n" in text
    assert ("**2.35 €**" if language == "en" else "**2,35 €**") in text
    assert "{" not in text and "}" not in text
    text = await _render(
        hass, "charge_soon", language, starts_in=5, reason="not_sure_enough"
    )
    assert _texts()[language]["unsure"] in text
    assert "{" not in text and "}" not in text


@pytest.mark.parametrize("state", [None, "unavailable", "unknown"])
async def test_without_advice_the_card_says_so(hass, state) -> None:
    text = await _render(hass, state)
    assert text.strip() == "No advice available right now."
