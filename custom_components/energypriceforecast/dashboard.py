"""Hand out the dashboard templates with this installation's own entity IDs.

The IDs depend on the language, on the device name and on every rename, so
adapting a template by hand means looking up a dozen names. The entity
registry knows them all. The action returns the finished YAML; the user only
copies it.
"""

from __future__ import annotations

from collections.abc import Callable
import copy
from pathlib import Path
import re
from typing import Any

import voluptuous as vol
import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import (
    CONF_CHEAPEST_HOURS_COUNT,
    CONF_FORECAST_MODEL,
    CONF_RETAIL_SOURCE,
    DEFAULT_FORECAST_MODEL,
    DOMAIN,
    FORECAST_MODEL_NEW,
    RETAIL_SOURCE_OFF,
)

SERVICE_GET_DASHBOARD = "get_dashboard"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_TEMPLATE = "template"
ATTR_SECTIONS = "sections"

TEMPLATE_DASHBOARD = "dashboard"
TEMPLATE_CHARGE_OR_WAIT = "charge_or_wait"
TEMPLATE_NEWS = "news"
NINE_DAYS_FILE = "price-chart-nine-days-plotly"

# The files are copies of examples/, which HACS does not install; a test keeps
# the two the same. Next to each card: the sensor it is drawn from.
CARDS: dict[str, tuple[str, str]] = {
    "price_bars": ("price-bars-24h-plotly", "current_retail_price"),
    "co2_bars": ("co2-bars-24h-plotly", "co2_forecast_series"),
    "nine_days": (NINE_DAYS_FILE, "current_retail_price"),
    TEMPLATE_CHARGE_OR_WAIT: ("charge-or-wait-card", "charge_or_wait"),
    TEMPLATE_NEWS: ("news-card", "news"),
}
TEMPLATES = (TEMPLATE_DASHBOARD, *CARDS)

SECTION_CO2 = "co2"
SECTION_QUALITY = "quality"
# The chart's note on the figures of the last section; it goes with them.
QUALITY_NOTE = (
    " The figures below measure the forecast gap on the exchange price, so your"
    " tariff scales it."
)
# What the dashboard can be put together from, in the order of the view. The
# text is the heading by which the section is found in the template.
VIEW_SECTIONS = {
    "now": "Now",
    "today": "Today",
    "plan": "Plan",
    "price_chart": "Price over the coming days",
    SECTION_CO2: "CO2 over the next 24 hours",
    SECTION_QUALITY: "How good is the forecast?",
}
# Single cards that become a section of their own: heading, icon, width.
CARD_SECTIONS = {
    TEMPLATE_CHARGE_OR_WAIT: ("Charge or wait", "mdi:ev-station", 1),
    "price_bars": ("Price over the next 24 hours", "mdi:chart-bar", 3),
    TEMPLATE_NEWS: ("News", "mdi:newspaper-variant-outline", 3),
}
SECTIONS = (
    "now",
    "today",
    "plan",
    TEMPLATE_CHARGE_OR_WAIT,
    "price_chart",
    "price_bars",
    SECTION_CO2,
    SECTION_QUALITY,
    TEMPLATE_NEWS,
)

# Ending of the entity ID in the templates -> unique-ID keys that can stand in
# for it, best first. Without retail pricing the exchange price takes over: the
# series sensor, since "Current price" has neither an average nor price slots.
SOURCES: dict[str, tuple[str, ...]] = {
    "current_price": ("current_price",),
    "current_retail_price": ("retail_current_price", "price_series"),
    "cheapest_window_average_retail_price": (
        "retail_cheapest_window_average_price",
        "cheapest_window_average_price",
    ),
    "cheapest_window_start_retail": (
        "retail_cheapest_window_start",
        "cheapest_window_start",
    ),
    "cheapest_window_end_retail": (
        "retail_cheapest_window_end",
        "cheapest_window_end",
    ),
    "next_cheapest_hour": ("cheapest_hours_next_start",),
    "cheapest_hours_average_price": ("cheapest_hours_average_price",),
    "cheapest_hours_saving": ("cheapest_hours_saving",),
    "cheapest_hours_active": ("is_in_cheapest_hours",),
    "published_prices_missing": ("prices_unpublished",),
    "combined_score_now": ("combined_score_now",),
    "forecast_quality": ("forecast_quality",),
    "forecast_accuracy": ("forecast_accuracy",),
    "cheaper_day_decision": ("cheaper_day_decision",),
    "co2_forecast_series": ("co2_series",),
    "current_co2_intensity": ("current_co2",),
    "greenest_window_average_co2": ("greenest_window_average_co2",),
    "greenest_window_start": ("greenest_window_start",),
    "greenest_window_end": ("greenest_window_end",),
    "charge_or_wait": ("charge_or_wait",),
    "news": ("news",),
}
PLAN_KEYS = frozenset(
    {
        "cheapest_hours_next_start",
        "cheapest_hours_average_price",
        "cheapest_hours_saving",
        "is_in_cheapest_hours",
    }
)

_ENTITY = re.compile(
    r"\b(sensor|binary_sensor)\.energy_price_forecast_eu_de_([a-z0-9_]+)"
)
# Some tiles build the ID from a shared beginning: epf ~ '_current_retail_price'
_JOINED = re.compile(r"\bepf ~\s+'_([a-z0-9_]+)'")
_JOINED_START = re.compile(r"\{% set epf = '[^']*' %\}\s*")

SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_TEMPLATE, default=TEMPLATE_DASHBOARD): vol.In(TEMPLATES),
        vol.Optional(ATTR_SECTIONS): vol.All(cv.ensure_list, [vol.In(SECTIONS)]),
    }
)

Finder = Callable[[str], str | None]


def read_template(name: str) -> dict[str, Any]:
    """Load one template. Blocking: call it in the executor."""
    path = Path(__file__).parent / "dashboards" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _walk(node: Any, change: Callable[[str], str]) -> Any:
    if isinstance(node, dict):
        return {key: _walk(value, change) for key, value in node.items()}
    if isinstance(node, list):
        return [_walk(value, change) for value in node]
    return change(node) if isinstance(node, str) else node


def fill_card(card: dict[str, Any], entity_id: str, language: str) -> dict[str, Any]:
    """Put the sensor, and the language where a card has one, into a card."""

    def change(text: str) -> str:
        text = text.replace("sensor.CHANGE_ME", entity_id)
        return text.replace(
            "{% set language = 'en' %}", f"{{% set language = '{language}' %}}"
        )

    return _walk(card, change)


def _heading(section: dict[str, Any]) -> str:
    return section["cards"][0]["heading"]


def card_section(name: str, card: dict[str, Any]) -> dict[str, Any]:
    """Make a single card a section of the dashboard; the heading names it."""
    heading, icon, width = CARD_SECTIONS[name]
    return {
        "type": "grid",
        "column_span": width,
        "cards": [
            {
                "type": "heading",
                "heading": heading,
                "heading_style": "title",
                "icon": icon,
            },
            {
                **{key: value for key, value in card.items() if key != "title"},
                "grid_options": {"columns": "full"},
            },
        ],
    }


def choose_sections(
    view: dict[str, Any], chosen: list[str], extra: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Keep the chosen sections, always in the order of SECTIONS."""
    ready = {_heading(section): section for section in view["sections"]}
    view["sections"] = [
        extra[name] if name in extra else ready[VIEW_SECTIONS[name]]
        for name in SECTIONS
        if name in chosen
    ]
    if SECTION_QUALITY not in chosen:
        view = _walk(view, lambda text: text.replace(QUALITY_NOTE, ""))
    return view


def _is_price_chart(card: dict[str, Any]) -> bool:
    return card["type"] == "custom:plotly-graph" and any(
        entity.get("name") == "Published" for entity in card["entities"]
    )


def fill_dashboard(
    view: dict[str, Any],
    find: Finder,
    *,
    retail: bool,
    range_card: dict[str, Any] | None,
) -> dict[str, Any]:
    """Adapt the dashboard view to one market entry.

    ``range_card`` is the nine-day chart: the new model has a range around the
    forecast, and its first entries draw it.
    """

    def own(platform: str, ending: str) -> str:
        # A sensor that is switched off keeps its usual name; the tiles say
        # themselves that there is nothing to show.
        return find(ending) or f"{platform}.energy_price_forecast_eu_de_{ending}"

    def change(text: str) -> str:
        text = _ENTITY.sub(lambda m: own(m[1], m[2]), text)
        text = _JOINED.sub(lambda m: f"'{own('sensor', m[1])}'", text)
        text = _JOINED_START.sub("", text)
        if not retail:
            text = text.replace(
                "Retail price per slot.",
                "Exchange price per slot, without grid fees and taxes.",
            ).replace(QUALITY_NOTE, "")
        # The caption names only what the chart shows.
        if plan is None:
            text = text.replace(
                "Blue bands: the planned cheap hours; red bands:", "Red bands:"
            )
        if range_card is not None:
            text = text.replace(
                "orange: the forecast for the days after.",
                "orange: the forecast for the days after, with the range that 8 of"
                " 10 prices are meant to fall into.",
            )
        return text

    plan = find("next_cheapest_hour")
    missing = find("published_prices_missing")
    view = _walk(copy.deepcopy(view), change)
    if missing is None:
        view.pop("badges", None)
    if find("co2_forecast_series") is None:
        view["sections"] = [
            section
            for section in view["sections"]
            if _heading(section) != VIEW_SECTIONS[SECTION_CO2]
        ]
    for section in view["sections"]:
        for card in section["cards"]:
            if not _is_price_chart(card):
                continue
            entities = card["entities"]
            if plan is None:
                entities = [e for e in entities if e.get("name") != "Cheapest hours"]
            if range_card is not None:
                price = find("current_retail_price")
                bands = [
                    _walk(e, lambda t: t.replace("sensor.CHANGE_ME", price or t))
                    for e in range_card["entities"]
                    if str(e.get("name")).startswith("Range")
                ]
                # Behind the lines, in front of the coloured hours.
                first_line = next(
                    i for i, e in enumerate(entities) if e.get("name") == "Published"
                )
                entities = entities[:first_line] + bands + entities[first_line:]
            card["entities"] = entities
    return view


def _finder(hass: HomeAssistant, entry: ConfigEntry) -> Finder:
    """Look up entity IDs by their fixed key, whatever they are called."""
    registry = er.async_get(hass)
    enabled = {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.disabled_by is None
    }
    # Sensors of an option that was switched off again can remain registered.
    retail = entry.data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF) != RETAIL_SOURCE_OFF
    plan = int(entry.data.get(CONF_CHEAPEST_HOURS_COUNT) or 0) > 0

    def find(ending: str) -> str | None:
        for key in SOURCES[ending]:
            if (key.startswith("retail_") and not retail) or (
                key in PLAN_KEYS and not plan
            ):
                continue
            if entity_id := enabled.get(f"{entry.entry_id}_{key}"):
                return entity_id
        return None

    return find


def _entry(hass: HomeAssistant, entry_id: str | None) -> ConfigEntry:
    entries = hass.config_entries.async_entries(DOMAIN)
    if entry_id is None:
        if len(entries) == 1:
            return entries[0]
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="dashboard_choose_market"
        )
    for entry in entries:
        if entry.entry_id == entry_id:
            return entry
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="dashboard_unknown_market"
    )


async def _async_card(
    hass: HomeAssistant, find: Finder, template: str, *, new_model: bool
) -> dict[str, Any]:
    if template == TEMPLATE_CHARGE_OR_WAIT and not new_model:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="dashboard_new_model_only"
        )
    file, ending = CARDS[template]
    entity_id = find(ending)
    if entity_id is None and template == TEMPLATE_NEWS:
        # The notes are the same everywhere; one market with the sensor will do.
        others = hass.config_entries.async_entries(DOMAIN)
        entity_id = next(filter(None, (_finder(hass, e)(ending) for e in others)), None)
    if entity_id is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="dashboard_sensor_missing"
        )
    card = await hass.async_add_executor_job(read_template, file)
    return fill_card(card, entity_id, hass.config.language.split("-")[0])


async def _async_get_dashboard(call: ServiceCall) -> ServiceResponse:
    hass = call.hass
    entry = _entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    find = _finder(hass, entry)
    new_model = (
        entry.data.get(CONF_FORECAST_MODEL, DEFAULT_FORECAST_MODEL)
        == FORECAST_MODEL_NEW
    )
    template = call.data[ATTR_TEMPLATE]
    if template != TEMPLATE_DASHBOARD:
        return await _async_card(hass, find, template, new_model=new_model)

    chosen: list[str] | None = call.data.get(ATTR_SECTIONS)
    if chosen is not None and not chosen:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="dashboard_no_section"
        )
    # Without a choice a missing CO2 sensor only leaves its section out.
    if chosen and SECTION_CO2 in chosen and find("co2_forecast_series") is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="dashboard_sensor_missing"
        )
    extra = {
        name: card_section(
            name, await _async_card(hass, find, name, new_model=new_model)
        )
        for name in CARD_SECTIONS
        if chosen and name in chosen
    }
    view = await hass.async_add_executor_job(read_template, "price-card")
    range_card = (
        await hass.async_add_executor_job(read_template, NINE_DAYS_FILE)
        if new_model
        else None
    )
    view = fill_dashboard(
        view,
        find,
        retail=entry.data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF)
        != RETAIL_SOURCE_OFF,
        range_card=range_card,
    )
    return choose_sections(view, chosen, extra) if chosen else view


@callback
def async_register_actions(hass: HomeAssistant) -> None:
    """Register the action once for all markets."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_DASHBOARD,
        _async_get_dashboard,
        schema=SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
