"""Config flow for Energy Price Forecast EU."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .api import (
    EnergyPriceForecastApi,
    EnergyPriceForecastAuthError,
    EnergyPriceForecastConnectionError,
    EnergyPriceForecastInvalidResponse,
    EnergyPriceForecastModelUnavailable,
    EnergyPriceForecastRetailUnavailable,
    api_urls,
    requested_currency,
)
from .const import (
    API_DEFAULT_CURRENCY_BY_MARKET,
    CONF_API_KEY,
    CONF_CHARGE_ENERGY_KWH,
    CONF_CHEAPEST_HOURS_COUNT,
    CONF_CHEAPEST_HOURS_START_HOUR,
    CONF_CHEAPEST_HOURS_WINDOW_HOURS,
    CONF_EXPENSIVE_HOURS_COUNT,
    CONF_FORECAST_MODEL,
    CONF_GREENEST_HOURS_COUNT,
    CONF_HORIZON_HOURS,
    CONF_LOCAL_CURRENCY,
    CONF_MARKET,
    CONF_MAX_WAIT_DAYS,
    CONF_OWN_PRICE_ENTITY,
    CONF_POSTAL_CODE,
    CONF_PRICE_RESOLUTION,
    CONF_RETAIL_ADD_CHANGE,
    CONF_RETAIL_CHANGES,
    CONF_RETAIL_FACTOR,
    CONF_RETAIL_FORMULA_YEAR,
    CONF_RETAIL_INPUT,
    CONF_RETAIL_NET,
    CONF_RETAIL_PRICING,
    CONF_RETAIL_REMOVE_CHANGE,
    CONF_RETAIL_SOURCE,
    CONF_RETAIL_SURCHARGE,
    CONF_RETAIL_SWITCH,
    CONF_RETAIL_VALID_FROM,
    CONF_RETAIL_VAT,
    CONF_TOU_LOW_END,
    CONF_TOU_LOW_START,
    CONF_TOU_LOW_WINDOWS,
    CONF_TOU_OPERATOR,
    CONF_TOU_PEAK_END,
    CONF_TOU_PEAK_START,
    CONF_TOU_PEAK_WINDOWS,
    CONF_TOU_RATE_LOW,
    CONF_TOU_RATE_PEAK,
    CONF_TOU_RATE_STANDARD,
    CONF_TOU_SOURCE,
    CONF_TOU_TARIFF,
    CONF_TOU_WEEKEND,
    CONF_TOU_WINTER,
    CONF_TOU_WINTER_FROM,
    CONF_TOU_WINTER_RATE_LOW,
    CONF_TOU_WINTER_RATE_PEAK,
    CONF_TOU_WINTER_RATE_STANDARD,
    CONF_TOU_WINTER_TO,
    CONF_UPDATE_INTERVAL_MINUTES,
    CONF_WEEKEND_HOURS_COUNT,
    CONF_WINDOW_HOURS,
    DEFAULT_CHARGE_ENERGY_KWH,
    DEFAULT_MAX_WAIT_DAYS,
    DEFAULT_CHEAPEST_HOURS_COUNT,
    DEFAULT_CHEAPEST_HOURS_START_HOUR,
    DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS,
    DEFAULT_EXPENSIVE_HOURS_COUNT,
    DEFAULT_GREENEST_HOURS_COUNT,
    DEFAULT_HORIZON_HOURS,
    DEFAULT_LOCAL_CURRENCY,
    DEFAULT_RETAIL_FACTOR,
    DEFAULT_RETAIL_SURCHARGE,
    DEFAULT_TOU_WINTER_FROM,
    DEFAULT_TOU_WINTER_TO,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DEFAULT_WEEKEND_HOURS_COUNT,
    DEFAULT_WINDOW_HOURS,
    DEFAULT_TIME_ZONE,
    MARKET_TIME_ZONES,
    DOMAIN,
    HORIZON_HOURS_OPTIONS,
    NEW_MODEL_HORIZON_HOURS_OPTIONS,
    NEW_MODEL_ONLY_MARKETS,
    DATAHUB_MARKETS,
    DEFAULT_FORECAST_MODEL,
    FORECAST_MODEL_NEW,
    FORECAST_MODELS,
    FORECAST_ONLY_MARKETS,
    MARKETS,
    MAX_CHEAPEST_HOURS_COUNT,
    MAX_CHEAPEST_HOURS_WINDOW_HOURS,
    MAX_EXPENSIVE_HOURS_COUNT,
    MAX_CHARGE_ENERGY_KWH,
    MAX_GREENEST_HOURS_COUNT,
    MAX_MAX_WAIT_DAYS,
    MIN_MAX_WAIT_DAYS,
    MAX_HORIZON_HOURS,
    MAX_PLAUSIBLE_SURCHARGE,
    MAX_RETAIL_FACTOR,
    MAX_RETAIL_SURCHARGE,
    MAX_RETAIL_VAT,
    MAX_TOU_RATE,
    MAX_UPDATE_INTERVAL_MINUTES,
    MAX_WEEKEND_HOURS_COUNT,
    MIN_CHEAPEST_HOURS_WINDOW_HOURS,
    MIN_RETAIL_FACTOR,
    MIN_RETAIL_SURCHARGE,
    MIN_RETAIL_VAT,
    MIN_TOU_RATE,
    MIN_UPDATE_INTERVAL_MINUTES,
    PRICE_RESOLUTIONS,
    PRICE_RESOLUTION_QUARTER_HOURLY,
    POSTAL_CODE_MARKETS,
    RETAIL_INPUT_GROSS,
    RETAIL_INPUT_NET,
    RETAIL_MARKETS,
    RETAIL_SOURCE_ESTIMATE,
    RETAIL_SOURCE_FORMULA,
    RETAIL_SOURCE_OFF,
    PREFILL_MARKETS,
    RETAIL_SOURCES,
    TOU_SOURCE_DATAHUB,
    TOU_SOURCE_MANUAL,
    TOU_SOURCE_OFF,
    TOU_SOURCES,
)
from .formula_dates import (
    FormulaChange,
    formula_dates,
    from_net,
    next_start,
    store_changes,
    stored_changes,
    to_net,
)
from .dk_datahub import DatahubError, DatahubTariff, async_list_household_tariffs
from .own_price_source import (
    STATUS_CURRENCY_MISMATCH,
    STATUS_ENTITY_MISSING,
    STATUS_NO_PRICES,
    STATUS_OK,
    STATUS_SERVICE_FAILED,
    STATUS_UNAVAILABLE,
    STATUS_UNIT_UNKNOWN,
    STATUS_UNKNOWN_FORMAT,
    OwnPriceSource,
)
from .own_prices import level_check, series_currency
from .no_frinettleie import (
    ATTRIBUTION,
    CollectionUnavailable,
    Operator,
    async_load_operators,
    prefill,
)
from .time_of_use import (
    WEEKEND_RULES,
    InvalidWindows,
    format_windows,
    parse_windows,
    stored_windows,
    windows_overlap,
)

_POSTAL_CODE_RE = re.compile(r"^[0-9]{5}$")


def _horizon_default(defaults: dict[str, Any]) -> str:
    """Return the stored horizon as a valid dropdown value.

    An entry written before 168 was withdrawn still holds it, and voluptuous
    validates a Required field's default whenever the key is missing from the
    input - so an unknown value here would make the form raise instead of
    render. Entries are migrated on load, but a stale one must still show a
    usable form rather than a crash.
    """
    stored = defaults.get(CONF_HORIZON_HOURS, DEFAULT_HORIZON_HOURS)
    try:
        hours = int(stored)
    except (TypeError, ValueError):
        return str(DEFAULT_HORIZON_HOURS)
    offered = HORIZON_HOURS_OPTIONS
    if defaults.get(CONF_FORECAST_MODEL) == FORECAST_MODEL_NEW:
        offered += NEW_MODEL_HORIZON_HOURS_OPTIONS
    if hours in offered:
        return str(hours)
    # Fall back to the largest offered horizon that does not exceed the
    # stored one, so a withdrawn 168 becomes 120 rather than the default 48.
    lower = [option for option in offered if option <= hours]
    return str(max(lower)) if lower else str(min(HORIZON_HOURS_OPTIONS))


def _schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(
                CONF_MARKET, default=defaults.get(CONF_MARKET, "DE")
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=market, label=label)
                        for market, label in MARKETS.items()
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_FORECAST_MODEL,
                default=defaults.get(CONF_FORECAST_MODEL, DEFAULT_FORECAST_MODEL),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(FORECAST_MODELS),
                    translation_key=CONF_FORECAST_MODEL,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            # One list for both models: a form cannot change its choices
            # while it is open. The labels say what a horizon needs, and
            # _validate_horizon_selection refuses what does not fit.
            vol.Required(
                CONF_HORIZON_HOURS,
                default=_horizon_default(defaults),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        str(hours)
                        for hours in (
                            *HORIZON_HOURS_OPTIONS,
                            *NEW_MODEL_HORIZON_HOURS_OPTIONS,
                        )
                    ],
                    translation_key=CONF_HORIZON_HOURS,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            # Quarter hours, because a charge takes as long as it takes: a
            # car that is full after three and a half hours otherwise has to
            # ask for three and come up short, or for four and pay for an
            # hour it does not use. The API prices such a window natively.
            vol.Required(
                CONF_WINDOW_HOURS,
                default=defaults.get(CONF_WINDOW_HOURS, DEFAULT_WINDOW_HOURS),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=1,
                    max=24,
                    step=0.25,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(CONF_API_KEY, default=""): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Optional(
                CONF_PRICE_RESOLUTION,
                default=defaults.get(
                    CONF_PRICE_RESOLUTION, PRICE_RESOLUTION_QUARTER_HOURLY
                ),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(PRICE_RESOLUTIONS),
                    translation_key=CONF_PRICE_RESOLUTION,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_RETAIL_SOURCE,
                default=defaults.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(RETAIL_SOURCES),
                    translation_key=CONF_RETAIL_SOURCE,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            # A checkbox, not a currency dropdown: every market sees the same
            # form, and a free choice would allow pairs like Germany in Swedish
            # krona. "My market's own currency" cannot be set wrong.
            vol.Optional(
                CONF_TOU_SOURCE,
                default=defaults.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(TOU_SOURCES),
                    translation_key=CONF_TOU_SOURCE,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_LOCAL_CURRENCY,
                default=defaults.get(CONF_LOCAL_CURRENCY, DEFAULT_LOCAL_CURRENCY),
            ): BooleanSelector(),
            vol.Optional(
                CONF_UPDATE_INTERVAL_MINUTES,
                default=defaults.get(
                    CONF_UPDATE_INTERVAL_MINUTES, DEFAULT_UPDATE_INTERVAL_MINUTES
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_UPDATE_INTERVAL_MINUTES,
                    max=MAX_UPDATE_INTERVAL_MINUTES,
                    step=5,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_CHEAPEST_HOURS_COUNT,
                default=defaults.get(
                    CONF_CHEAPEST_HOURS_COUNT, DEFAULT_CHEAPEST_HOURS_COUNT
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_CHEAPEST_HOURS_COUNT,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_CHEAPEST_HOURS_WINDOW_HOURS,
                default=defaults.get(
                    CONF_CHEAPEST_HOURS_WINDOW_HOURS,
                    DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS,
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_CHEAPEST_HOURS_WINDOW_HOURS,
                    max=MAX_CHEAPEST_HOURS_WINDOW_HOURS,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_CHEAPEST_HOURS_START_HOUR,
                default=defaults.get(
                    CONF_CHEAPEST_HOURS_START_HOUR, DEFAULT_CHEAPEST_HOURS_START_HOUR
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=23,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_WEEKEND_HOURS_COUNT,
                default=defaults.get(
                    CONF_WEEKEND_HOURS_COUNT, DEFAULT_WEEKEND_HOURS_COUNT
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_WEEKEND_HOURS_COUNT,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_EXPENSIVE_HOURS_COUNT,
                default=defaults.get(
                    CONF_EXPENSIVE_HOURS_COUNT, DEFAULT_EXPENSIVE_HOURS_COUNT
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_EXPENSIVE_HOURS_COUNT,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_GREENEST_HOURS_COUNT,
                default=defaults.get(
                    CONF_GREENEST_HOURS_COUNT, DEFAULT_GREENEST_HOURS_COUNT
                ),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_GREENEST_HOURS_COUNT,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_CHARGE_ENERGY_KWH,
                default=defaults.get(CONF_CHARGE_ENERGY_KWH, DEFAULT_CHARGE_ENERGY_KWH),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_CHARGE_ENERGY_KWH,
                    step=1,
                    unit_of_measurement="kWh",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Optional(
                CONF_MAX_WAIT_DAYS,
                default=defaults.get(CONF_MAX_WAIT_DAYS, DEFAULT_MAX_WAIT_DAYS),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_MAX_WAIT_DAYS,
                    max=MAX_MAX_WAIT_DAYS,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
    )


def _windows_schema(defaults: dict[str, Any]) -> vol.Schema:
    """When the network is cheap, when it is expensive, and in which months.

    The windows are text so a level can have several, on the quarter hour.
    They are suggested rather than defaulted: a cleared field must arrive
    as "no window", where a default would quietly put the old one back.
    """
    text = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    months = NumberSelectorConfig(min=1, max=12, step=1, mode=NumberSelectorMode.BOX)
    return vol.Schema(
        {
            vol.Optional(
                CONF_TOU_LOW_WINDOWS,
                description={"suggested_value": _window_text(defaults, "low")},
            ): text,
            vol.Optional(
                CONF_TOU_PEAK_WINDOWS,
                description={"suggested_value": _window_text(defaults, "peak")},
            ): text,
            vol.Optional(
                CONF_TOU_WEEKEND,
                default=str(defaults.get(CONF_TOU_WEEKEND, WEEKEND_RULES[0])),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(WEEKEND_RULES),
                    translation_key=CONF_TOU_WEEKEND,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_TOU_WINTER, default=bool(defaults.get(CONF_TOU_WINTER, False))
            ): BooleanSelector(),
            vol.Optional(
                CONF_TOU_WINTER_FROM,
                default=int(
                    defaults.get(CONF_TOU_WINTER_FROM, DEFAULT_TOU_WINTER_FROM)
                    or DEFAULT_TOU_WINTER_FROM
                ),
            ): NumberSelector(months),
            vol.Optional(
                CONF_TOU_WINTER_TO,
                default=int(
                    defaults.get(CONF_TOU_WINTER_TO, DEFAULT_TOU_WINTER_TO)
                    or DEFAULT_TOU_WINTER_TO
                ),
            ): NumberSelector(months),
        }
    )


def _rate_field(defaults: dict[str, Any], key: str) -> Any:
    return vol.Optional(key, default=float(defaults.get(key, 0.0)))


def _rates_schema(defaults: dict[str, Any]) -> vol.Schema:
    """Only the amounts the windows chosen in the step before actually use."""
    rate = NumberSelector(
        NumberSelectorConfig(
            min=MIN_TOU_RATE, max=MAX_TOU_RATE, step="any", mode=NumberSelectorMode.BOX
        )
    )
    has_peak = bool(stored_windows(defaults, "peak"))
    fields: dict[Any, Any] = {
        _rate_field(defaults, CONF_TOU_RATE_LOW): rate,
        _rate_field(defaults, CONF_TOU_RATE_STANDARD): rate,
    }
    if has_peak:
        fields[_rate_field(defaults, CONF_TOU_RATE_PEAK)] = rate
    if defaults.get(CONF_TOU_WINTER):
        fields[_rate_field(defaults, CONF_TOU_WINTER_RATE_LOW)] = rate
        fields[_rate_field(defaults, CONF_TOU_WINTER_RATE_STANDARD)] = rate
        if has_peak:
            fields[_rate_field(defaults, CONF_TOU_WINTER_RATE_PEAK)] = rate
    return vol.Schema(fields)


# The whole hours entries stored before 1.19.0. Read as long as an entry has
# them, and dropped the first time its windows are saved as text.
_HOUR_WINDOW_KEYS = (
    CONF_TOU_LOW_START,
    CONF_TOU_LOW_END,
    CONF_TOU_PEAK_START,
    CONF_TOU_PEAK_END,
)


def _window_text(defaults: dict[str, Any], level: str) -> str:
    """What the window field starts with: as typed, as stored, or converted."""
    key = CONF_TOU_LOW_WINDOWS if level == "low" else CONF_TOU_PEAK_WINDOWS
    if key in defaults:
        return str(defaults[key] or "")
    return format_windows(stored_windows(defaults, level))


def _normalize_windows(user_input: dict[str, Any]) -> dict[str, Any]:
    """The step's input with the windows in one canonical spelling.

    Raises InvalidWindows for text that is not a list of quarter-hour
    windows. A field left empty - or cleared - means no window.
    """
    normalized = dict(user_input)
    for key in (CONF_TOU_LOW_WINDOWS, CONF_TOU_PEAK_WINDOWS):
        normalized[key] = format_windows(parse_windows(normalized.get(key)))
    for key in (CONF_TOU_WINTER_FROM, CONF_TOU_WINTER_TO):
        if key in normalized:
            normalized[key] = int(normalized[key])
    normalized[CONF_TOU_WINTER] = bool(normalized.get(CONF_TOU_WINTER, False))
    return normalized


def _normalize_rates(user_input: dict[str, Any]) -> dict[str, Any]:
    return {key: float(value) for key, value in user_input.items()}


def _price_unit(data: dict[str, Any]) -> str:
    """The unit the price sensors show - the unit the amounts are typed in."""
    market = str(data.get(CONF_MARKET, ""))
    currency = requested_currency(market, bool(data.get(CONF_LOCAL_CURRENCY)))
    if currency:
        return f"{currency}/kWh"
    # Denmark, Norway, Switzerland and Romania are answered in their own
    # currency without asking, converted from the euro the API stores. Great
    # Britain is answered in pounds because that is what it stores. Until
    # 1.21.1 Switzerland and Romania were labelled EUR/kWh here although the
    # API had long answered them in CHF and RON (in git since 6 October 2026).
    return f"{API_DEFAULT_CURRENCY_BY_MARKET.get(market.upper(), 'EUR')}/kWh"


def _validate_windows(data: dict[str, Any]) -> str | None:
    """The low and the peak windows must not claim the same quarter hour.

    They would not crash - the cheap one is checked first - but a quarter
    hour listed as both cheap and expensive means the user misread their
    price sheet, and silently picking one of the two would hide that.
    """
    if windows_overlap(stored_windows(data, "low"), stored_windows(data, "peak")):
        return "tou_windows_overlap"
    return None


def _validate_tariff_selection(data: dict[str, Any]) -> str | None:
    """Where the network tariff may come from, and with which retail source."""
    source = data.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF)
    if source == TOU_SOURCE_OFF:
        return None
    if data.get(CONF_RETAIL_SOURCE) != RETAIL_SOURCE_FORMULA:
        # The API's estimate already contains a grid fee of its own; adding
        # a second one would count the network twice.
        return "tou_needs_formula"
    if source == TOU_SOURCE_DATAHUB and data.get(CONF_MARKET) not in DATAHUB_MARKETS:
        return "tou_not_supported"
    return None


def _postal_schema(defaults: dict[str, Any]) -> vol.Schema:
    """The one thing the German estimate needs on top of the market."""
    return vol.Schema(
        {
            vol.Required(
                CONF_POSTAL_CODE, default=str(defaults.get(CONF_POSTAL_CODE, ""))
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
        }
    )


def _formula_fields(
    mode: str, factor: float, surcharge: float
) -> dict[vol.Marker, NumberSelector]:
    """The two numbers of one formula, the way the user types them.

    Money is entered to whatever precision the contract states, and Home
    Assistant refuses a numeric step below 0.001: "any" is the only step
    that neither blocks 0.1350 nor marks it invalid.
    """

    def number(low: float, high: float, unit: str | None = None) -> NumberSelector:
        config = NumberSelectorConfig(
            min=low, max=high, step="any", mode=NumberSelectorMode.BOX
        )
        if unit is not None:
            config["unit_of_measurement"] = unit
        return NumberSelector(config)

    if mode == RETAIL_INPUT_NET:
        vat, net = to_net(factor, surcharge)
        return {
            vol.Required(CONF_RETAIL_VAT, default=vat): number(
                MIN_RETAIL_VAT, MAX_RETAIL_VAT, "%"
            ),
            vol.Required(CONF_RETAIL_NET, default=net): number(
                MIN_RETAIL_SURCHARGE, MAX_RETAIL_SURCHARGE
            ),
        }
    return {
        vol.Optional(CONF_RETAIL_FACTOR, default=factor): number(
            MIN_RETAIL_FACTOR, MAX_RETAIL_FACTOR
        ),
        vol.Optional(CONF_RETAIL_SURCHARGE, default=surcharge): number(
            MIN_RETAIL_SURCHARGE, MAX_RETAIL_SURCHARGE
        ),
    }


def _formula_schema(mode: str, factor: float, surcharge: float) -> vol.Schema:
    """Today's formula, and the two ways on from it."""
    return vol.Schema(
        {
            **_formula_fields(mode, factor, surcharge),
            vol.Optional(CONF_RETAIL_ADD_CHANGE, default=False): BooleanSelector(),
            vol.Optional(CONF_RETAIL_SWITCH, default=False): BooleanSelector(),
        }
    )


def _change_schema(mode: str, change: FormulaChange) -> vol.Schema:
    """One later formula with the day it starts on."""
    return vol.Schema(
        {
            vol.Required(
                CONF_RETAIL_VALID_FROM, default=change.start.isoformat()
            ): DateSelector(),
            **_formula_fields(mode, change.factor, change.surcharge),
            vol.Optional(CONF_RETAIL_REMOVE_CHANGE, default=False): BooleanSelector(),
            vol.Optional(CONF_RETAIL_ADD_CHANGE, default=False): BooleanSelector(),
        }
    )


def _typed_formula(mode: str, user_input: Mapping[str, Any]) -> tuple[float, float]:
    """What a form sent, as factor and surcharge including VAT."""
    if mode == RETAIL_INPUT_NET:
        return from_net(
            float(user_input[CONF_RETAIL_VAT]), float(user_input[CONF_RETAIL_NET])
        )
    return (
        float(user_input.get(CONF_RETAIL_FACTOR, DEFAULT_RETAIL_FACTOR)),
        float(user_input.get(CONF_RETAIL_SURCHARGE, DEFAULT_RETAIL_SURCHARGE)),
    )


def _validate_formula(
    data: dict[str, Any], factor: float, surcharge: float
) -> str | None:
    """Refuse numbers that cannot be a household's price."""
    # A factor of zero or below would make every hour cost the same or turn
    # the ranking upside down.
    if factor <= 0:
        return "invalid_retail_factor"
    limit = MAX_PLAUSIBLE_SURCHARGE.get(_price_unit(data).split("/")[0])
    if limit is not None and abs(surcharge) > limit:
        return "retail_amount_in_cents"
    return None


def _validate_postal_code(value: Any) -> str | None:
    postal_code = str(value or "").strip()
    if not postal_code:
        return "postal_code_required"
    if not _POSTAL_CODE_RE.match(postal_code):
        return "invalid_postal_code"
    return None


def _window_hours(raw: Any) -> float | int:
    """A window length in quarter hours, stored as a whole number when it is one.

    Keeping 4 an int rather than 4.0 leaves the request of every entry
    configured before quarter hours existed exactly as it was.
    """
    value = round(float(raw) * 4) / 4
    value = min(max(value, 1.0), 24.0)
    return int(value) if value.is_integer() else value


def _normalize_input(user_input: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(user_input)
    normalized[CONF_MARKET] = str(normalized[CONF_MARKET]).upper()
    model = str(normalized.get(CONF_FORECAST_MODEL, DEFAULT_FORECAST_MODEL))
    normalized[CONF_FORECAST_MODEL] = (
        model if model in FORECAST_MODELS else DEFAULT_FORECAST_MODEL
    )
    normalized[CONF_HORIZON_HOURS] = int(normalized[CONF_HORIZON_HOURS])
    normalized[CONF_WINDOW_HOURS] = _window_hours(normalized[CONF_WINDOW_HOURS])
    api_key = str(normalized.get(CONF_API_KEY, "")).strip()
    if api_key:
        normalized[CONF_API_KEY] = api_key
    else:
        normalized.pop(CONF_API_KEY, None)
    resolution = str(normalized.get(
        CONF_PRICE_RESOLUTION, PRICE_RESOLUTION_QUARTER_HOURLY
    ))
    normalized[CONF_PRICE_RESOLUTION] = (
        resolution if resolution in PRICE_RESOLUTIONS
        else PRICE_RESOLUTION_QUARTER_HOURLY
    )
    source = str(normalized.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF))
    normalized[CONF_RETAIL_SOURCE] = (
        source if source in RETAIL_SOURCES else RETAIL_SOURCE_OFF
    )
    # Factor and surcharge are asked for in a step of their own, so they are
    # only normalised when that step actually sent them. Defaulting them here
    # would overwrite what is stored whenever the first form is saved again.
    for key in (CONF_RETAIL_FACTOR, CONF_RETAIL_SURCHARGE):
        if key in normalized:
            normalized[key] = float(normalized[key])
    # The checkbox this replaced lives on only in the migration.
    normalized.pop(CONF_RETAIL_PRICING, None)
    source = str(normalized.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF))
    normalized[CONF_TOU_SOURCE] = (
        source if source in TOU_SOURCES else TOU_SOURCE_OFF
    )
    normalized[CONF_LOCAL_CURRENCY] = bool(
        normalized.get(CONF_LOCAL_CURRENCY, DEFAULT_LOCAL_CURRENCY)
    )
    postal_code = str(normalized.get(CONF_POSTAL_CODE, "")).strip()
    if postal_code:
        normalized[CONF_POSTAL_CODE] = postal_code
    else:
        normalized.pop(CONF_POSTAL_CODE, None)
    normalized[CONF_UPDATE_INTERVAL_MINUTES] = int(
        normalized.get(CONF_UPDATE_INTERVAL_MINUTES, DEFAULT_UPDATE_INTERVAL_MINUTES)
    )
    normalized[CONF_CHEAPEST_HOURS_COUNT] = int(
        normalized.get(CONF_CHEAPEST_HOURS_COUNT, DEFAULT_CHEAPEST_HOURS_COUNT)
    )
    normalized[CONF_CHEAPEST_HOURS_WINDOW_HOURS] = int(
        normalized.get(
            CONF_CHEAPEST_HOURS_WINDOW_HOURS, DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS
        )
    )
    normalized[CONF_CHEAPEST_HOURS_START_HOUR] = int(
        normalized.get(
            CONF_CHEAPEST_HOURS_START_HOUR, DEFAULT_CHEAPEST_HOURS_START_HOUR
        )
    )
    normalized[CONF_WEEKEND_HOURS_COUNT] = int(
        normalized.get(CONF_WEEKEND_HOURS_COUNT, DEFAULT_WEEKEND_HOURS_COUNT)
    )
    normalized[CONF_EXPENSIVE_HOURS_COUNT] = int(
        normalized.get(CONF_EXPENSIVE_HOURS_COUNT, DEFAULT_EXPENSIVE_HOURS_COUNT)
    )
    normalized[CONF_GREENEST_HOURS_COUNT] = int(
        normalized.get(CONF_GREENEST_HOURS_COUNT, DEFAULT_GREENEST_HOURS_COUNT)
    )
    normalized[CONF_CHARGE_ENERGY_KWH] = int(
        normalized.get(CONF_CHARGE_ENERGY_KWH, DEFAULT_CHARGE_ENERGY_KWH)
    )
    normalized[CONF_MAX_WAIT_DAYS] = int(
        normalized.get(CONF_MAX_WAIT_DAYS, DEFAULT_MAX_WAIT_DAYS)
    )
    return normalized


def _validate_retail_selection(data: dict[str, Any]) -> str | None:
    """Check the retail choice itself, without calling the API.

    Only what this form can decide: whether the estimate exists for this
    market at all. The postal code and the formula's two numbers are asked
    for in a step of their own, and are checked there - which is also why
    neither is in this form any more.
    """
    source = data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF)
    if source != RETAIL_SOURCE_ESTIMATE:
        # A formula works in every market; its numbers are checked in the
        # step that asks for them.
        return None
    if data[CONF_MARKET] not in RETAIL_MARKETS:
        return "retail_not_supported"
    return None


def _validate_market_selection(data: dict[str, Any]) -> str | None:
    """Four zones exist only in the new model, so they need it chosen."""
    if (
        data[CONF_MARKET] in NEW_MODEL_ONLY_MARKETS
        and data.get(CONF_FORECAST_MODEL) != FORECAST_MODEL_NEW
    ):
        return "market_needs_new_model"
    return None


def _validate_horizon_selection(data: dict[str, Any]) -> str | None:
    """Check that the chosen model can deliver the horizon and the block.

    Said here instead of cutting the number down, because a plan for a whole
    week on a five-day forecast would never be published and nothing would
    say why. Blocks up to MAX_HORIZON_HOURS are left alone: they could always
    be combined with any horizon, and entries that do exist.
    """
    horizon = data[CONF_HORIZON_HOURS]
    if horizon > MAX_HORIZON_HOURS and (
        data.get(CONF_FORECAST_MODEL) != FORECAST_MODEL_NEW
    ):
        return "horizon_needs_new_model"
    block = data[CONF_CHEAPEST_HOURS_WINDOW_HOURS]
    if block > MAX_HORIZON_HOURS and block > horizon:
        return "block_exceeds_horizon"
    return None


def _validate_cheapest_hours_selection(data: dict[str, Any]) -> str | None:
    """Check that the cheapest-hours count fits inside its own block.

    Picking e.g. 10 cheapest hours out of an 8-hour block can never be
    satisfied, so this is rejected here rather than silently clamped.
    """
    if data[CONF_CHEAPEST_HOURS_COUNT] > data[CONF_CHEAPEST_HOURS_WINDOW_HOURS]:
        return "cheapest_hours_exceeds_window"
    # The greenest hours are picked from the same block, so the same ceiling
    # applies to them. Read with a default: an entry saved before this option
    # existed simply has no such count, which means the plan is off.
    if (
        data.get(CONF_GREENEST_HOURS_COUNT, 0)
        > data[CONF_CHEAPEST_HOURS_WINDOW_HOURS]
    ):
        return "greenest_hours_exceeds_window"
    # The dearest hours come out of the same block as well.
    if (
        data.get(CONF_EXPENSIVE_HOURS_COUNT, 0)
        > data[CONF_CHEAPEST_HOURS_WINDOW_HOURS]
    ):
        return "expensive_hours_exceeds_window"
    return None


def _api_for(hass: HomeAssistant, data: dict[str, Any]) -> EnergyPriceForecastApi:
    model = data.get(CONF_FORECAST_MODEL, DEFAULT_FORECAST_MODEL)
    base_url, prices_url = api_urls(model)
    return EnergyPriceForecastApi(
        session=async_get_clientsession(hass),
        base_url=base_url,
        prices_url=prices_url,
        model=model,
        market=data[CONF_MARKET],
        horizon_hours=data[CONF_HORIZON_HOURS],
        window_hours=data[CONF_WINDOW_HOURS],
        api_key=data.get(CONF_API_KEY),
        currency=requested_currency(
            data[CONF_MARKET],
            data.get(CONF_LOCAL_CURRENCY, DEFAULT_LOCAL_CURRENCY),
        ),
    )


async def _validate_input(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Reach the API with the market, horizon and key the form carries."""
    await _api_for(hass, data).async_get_summary()


async def _validate_retail_access(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Ask the API for the estimate, with the postal code if there is one.

    Separate from _validate_input because the postal code is collected in a
    later step now: probing before it is known would fail for Germany every
    single time. Only the estimate comes from the API and can fail there;
    a formula is computed from the base series the summary check reached.
    """
    try:
        await _api_for(hass, data).async_get_prices(
            price_mode="retail", postal_code=data.get(CONF_POSTAL_CODE)
        )
    except (
        EnergyPriceForecastConnectionError,
        EnergyPriceForecastInvalidResponse,
    ) as err:
        raise EnergyPriceForecastRetailUnavailable(str(err)) from err


# The keys each tariff source keeps. Everything else of the tariff is dropped
# on save, so an entry never carries amounts from a source it no longer uses.
_MANUAL_KEYS = frozenset(
    {
        CONF_TOU_LOW_START,
        CONF_TOU_LOW_END,
        CONF_TOU_PEAK_START,
        CONF_TOU_PEAK_END,
        CONF_TOU_LOW_WINDOWS,
        CONF_TOU_PEAK_WINDOWS,
        CONF_TOU_WEEKEND,
        CONF_TOU_RATE_LOW,
        CONF_TOU_RATE_STANDARD,
        CONF_TOU_RATE_PEAK,
        CONF_TOU_WINTER,
        CONF_TOU_WINTER_FROM,
        CONF_TOU_WINTER_TO,
        CONF_TOU_WINTER_RATE_LOW,
        CONF_TOU_WINTER_RATE_STANDARD,
        CONF_TOU_WINTER_RATE_PEAK,
    }
)
_TARIFF_KEYS = _MANUAL_KEYS | {CONF_TOU_TARIFF}
# The same idea for the retail price: a postal code belongs to the estimate,
# factor and surcharge to the formula, and neither to "off".
_RETAIL_KEYS = frozenset(
    {
        CONF_POSTAL_CODE,
        CONF_RETAIL_FACTOR,
        CONF_RETAIL_SURCHARGE,
        CONF_RETAIL_FORMULA_YEAR,
        CONF_RETAIL_INPUT,
        CONF_RETAIL_CHANGES,
    }
)
_KEPT_RETAIL_KEYS = {
    RETAIL_SOURCE_OFF: frozenset(),
    RETAIL_SOURCE_ESTIMATE: frozenset({CONF_POSTAL_CODE}),
    RETAIL_SOURCE_FORMULA: frozenset(
        {
            CONF_RETAIL_FACTOR,
            CONF_RETAIL_SURCHARGE,
            CONF_RETAIL_FORMULA_YEAR,
            CONF_RETAIL_INPUT,
            CONF_RETAIL_CHANGES,
        }
    ),
}
_KEPT_TARIFF_KEYS = {
    TOU_SOURCE_OFF: frozenset(),
    TOU_SOURCE_MANUAL: _MANUAL_KEYS,
    TOU_SOURCE_DATAHUB: frozenset({CONF_TOU_TARIFF}),
}


class EnergyPriceForecastConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure Energy Price Forecast EU through the UI."""

    # 2: horizons above MAX_HORIZON_HOURS are clamped - 168 was offered for a
    #    while although the forecast never produced more than 120 hours.
    # 3: the retail checkbox became a choice of source: off, the API's
    #    estimate, or the user's own formula.
    # The network tariff of 1.7.0 only added keys, and a missing key means
    # "off", so it needs no version of its own - and 1.6.0 still loads the
    # entry after a rollback, ignoring what it does not know.
    VERSION = 3

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """The own price source (1.21.0) has its own small dialog."""
        return OwnPriceSourceOptionsFlow()

    def __init__(self) -> None:
        # What the steps have collected; saved as one entry at the end.
        self._data: dict[str, Any] = {}
        # When reconfiguring: the entry the last step updates.
        self._entry: config_entries.ConfigEntry | None = None
        self._half_hourly_note_shown = False
        # Fetched once per dialog, not on every redisplay of a step.
        self._tariffs: list[DatahubTariff] | None = None
        self._operators: list[Operator] | None = None
        self._prefill_note = ""
        # Later formulas: those still to be shown, those already confirmed,
        # and whether the user asked for another one.
        self._open_changes: list[FormulaChange] = []
        self._kept_changes: list[FormulaChange] = []
        self._add_change = False

    async def _async_check(self, data: dict[str, Any]) -> str | None:
        """Reach the API with these settings, and name what went wrong."""
        try:
            await _validate_input(self.hass, data)
        except EnergyPriceForecastAuthError:
            return "invalid_auth"
        except EnergyPriceForecastModelUnavailable:
            return "model_unavailable"
        except EnergyPriceForecastRetailUnavailable:
            return "retail_unavailable"
        except EnergyPriceForecastConnectionError:
            return "cannot_connect"
        except EnergyPriceForecastInvalidResponse:
            return "invalid_response"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        normalized: dict[str, Any] | None = None
        if user_input is not None:
            normalized = _normalize_input(user_input)
            await self.async_set_unique_id(normalized[CONF_MARKET])
            self._abort_if_unique_id_configured()
            error = (
                _validate_retail_selection(normalized)
                or _validate_tariff_selection(normalized)
                or _validate_market_selection(normalized)
                or _validate_horizon_selection(normalized)
                or _validate_cheapest_hours_selection(normalized)
                or await self._async_check(normalized)
                or await self._async_check_retail_if_complete(normalized)
            )
            if error is None:
                self._data = normalized
                return await self._async_next_step()
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=_schema(normalized or user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        self._entry = entry
        errors: dict[str, str] = {}
        defaults = dict(entry.data)
        defaults[CONF_API_KEY] = ""

        if user_input is not None:
            normalized = _normalize_input(user_input)
            if CONF_API_KEY not in normalized and entry.data.get(CONF_API_KEY):
                normalized[CONF_API_KEY] = entry.data[CONF_API_KEY]
            duplicate = next(
                (
                    candidate
                    for candidate in self._async_current_entries()
                    if candidate.entry_id != entry.entry_id
                    and candidate.unique_id == normalized[CONF_MARKET]
                ),
                None,
            )
            if duplicate is not None:
                errors["base"] = "already_configured"
            else:
                error = (
                    _validate_retail_selection(normalized)
                    or _validate_tariff_selection(normalized)
                    or _validate_market_selection(normalized)
                    or _validate_horizon_selection(normalized)
                    or _validate_cheapest_hours_selection(normalized)
                    or await self._async_check(normalized)
                    or await self._async_check_retail_if_complete(normalized)
                )
                if error is None:
                    # The retail details and the tariff are asked in the
                    # steps after this one; what is stored now is what they
                    # start from.
                    kept = _TARIFF_KEYS | _RETAIL_KEYS
                    stored = {k: v for k, v in entry.data.items() if k in kept}
                    self._data = {**stored, **normalized}
                    await self._async_settle_formula()
                    return await self._async_next_step()
                errors["base"] = error
            defaults.update(user_input)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_schema(defaults),
            errors=errors,
            description_placeholders={
                "formula": await self._async_formula_note(dict(entry.data))
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The API refused the stored key - expired, revoked or mistyped."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new key, or for none at all.

        Leaving the field empty is a real answer: it drops the key and keeps
        the entry running on public access, with its shorter horizon, instead
        of leaving it stopped until a new key is bought.
        """
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(entry.data)
            key = str(user_input.get(CONF_API_KEY, "")).strip()
            if key:
                data[CONF_API_KEY] = key
            else:
                data.pop(CONF_API_KEY, None)
            error = await self._async_check(data)
            if error is None:
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_API_KEY, default=""): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            description_placeholders={"market": str(entry.data.get(CONF_MARKET))},
            errors=errors,
        )

    async def _async_check_retail(self, data: dict[str, Any]) -> str | None:
        """Ask the API whether it can price this market and postal code."""
        try:
            await _validate_retail_access(self.hass, data)
        except EnergyPriceForecastRetailUnavailable:
            return "retail_unavailable"
        except EnergyPriceForecastModelUnavailable:
            return "model_unavailable"
        except EnergyPriceForecastAuthError:
            return "invalid_auth"
        except EnergyPriceForecastConnectionError:
            return "cannot_connect"
        except EnergyPriceForecastInvalidResponse:
            return "invalid_response"
        return None

    async def _async_check_retail_if_complete(
        self, data: dict[str, Any]
    ) -> str | None:
        """Probe the estimate as soon as everything it needs is known.

        In Germany that is only after the postal-code step, so there is
        nothing to probe here yet.
        """
        if data.get(CONF_RETAIL_SOURCE) != RETAIL_SOURCE_ESTIMATE:
            return None
        if data.get(CONF_MARKET) in POSTAL_CODE_MARKETS:
            return None
        return await self._async_check_retail(data)

    async def _async_next_step(self) -> ConfigFlowResult:
        """Ask for what the chosen retail source needs, then the tariff."""
        source = self._data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF)
        if (
            source == RETAIL_SOURCE_ESTIMATE
            and self._data.get(CONF_MARKET) in POSTAL_CODE_MARKETS
        ):
            return await self.async_step_retail_postal()
        if source == RETAIL_SOURCE_FORMULA:
            if self._formula_mode() == RETAIL_INPUT_NET:
                return await self.async_step_retail_net()
            return await self.async_step_retail_formula()
        return await self._async_tariff_step()

    async def async_step_retail_postal(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The postal code the German estimate needs, and nothing else."""
        errors: dict[str, str] = {}
        if user_input is not None:
            postal_code = str(user_input.get(CONF_POSTAL_CODE, "")).strip()
            error = _validate_postal_code(postal_code)
            if error is None:
                error = await self._async_check_retail(
                    {**self._data, CONF_POSTAL_CODE: postal_code}
                )
            if error is None:
                self._data[CONF_POSTAL_CODE] = postal_code
                return await self._async_tariff_step()
            errors["base"] = error
        return self.async_show_form(
            step_id="retail_postal",
            data_schema=_postal_schema({**self._data, **(user_input or {})}),
            errors=errors,
        )

    def _formula_mode(self) -> str:
        """Net for a new formula, otherwise the way it was typed before."""
        stored = self._data.get(CONF_RETAIL_INPUT)
        if stored in (RETAIL_INPUT_NET, RETAIL_INPUT_GROSS):
            return stored
        # A formula from before 1.25.0 was typed as factor and surcharge, and
        # those are the numbers its owner will look for.
        known = CONF_RETAIL_FACTOR in self._data or CONF_RETAIL_SURCHARGE in self._data
        return RETAIL_INPUT_GROSS if known else RETAIL_INPUT_NET

    async def _async_market_today(self, data: Mapping[str, Any]) -> date:
        """Today where the prices are, which is where a formula starts."""
        zone = await dt_util.async_get_time_zone(
            MARKET_TIME_ZONES.get(str(data.get(CONF_MARKET, "")), DEFAULT_TIME_ZONE)
        )
        return dt_util.now(zone or dt_util.UTC).date()

    async def _async_settle_formula(self) -> None:
        """Make the formula in force today the first one.

        Once a "valid from" day has passed, the numbers before it are
        history. The form should open with the ones in use now, and only the
        changes still ahead should follow it.
        """
        changes = stored_changes(self._data)
        if not changes:
            return
        today = await self._async_market_today(self._data)
        dates = formula_dates(self._data, dt_util.UTC)
        factor, surcharge = dates.on(today)
        self._data[CONF_RETAIL_FACTOR] = factor
        self._data[CONF_RETAIL_SURCHARGE] = surcharge
        self._data[CONF_RETAIL_CHANGES] = store_changes(dates.upcoming(today))

    async def _async_formula_note(self, data: dict[str, Any]) -> str:
        """The formula in use, for the first page of the reconfigure dialog.

        The numbers are only asked for on the next page, and looking them up
        should not need a click into the unknown.
        """
        if data.get(CONF_RETAIL_SOURCE) != RETAIL_SOURCE_FORMULA:
            return ""
        texts = await async_get_translations(
            self.hass, self.hass.config.language, "selector", [DOMAIN]
        )
        mode = data.get(CONF_RETAIL_INPUT, RETAIL_INPUT_GROSS)
        prefix = f"component.{DOMAIN}.selector.retail_formula_note.options."
        unit = _price_unit(data)

        def line(key: str, factor: float, surcharge: float, start: str = "") -> str:
            vat, net = to_net(factor, surcharge)
            text = texts.get(f"{prefix}{key}_{mode}", "")
            for name, value in (
                ("factor", f"{factor:.10g}"),
                ("surcharge", f"{surcharge:.10g}"),
                ("vat", f"{vat:.10g}"),
                ("net", f"{net:.10g}"),
                ("unit", unit),
                ("date", start),
            ):
                text = text.replace(f"[{name}]", value)
            return f"\n\n{text}" if text else ""

        today = await self._async_market_today(data)
        dates = formula_dates(data, dt_util.UTC)
        return line("now", *dates.on(today)) + "".join(
            line("later", change.factor, change.surcharge, change.start.isoformat())
            for change in dates.upcoming(today)
        )

    async def async_step_retail_net(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The formula as a bill states it: a VAT rate and a net amount."""
        return await self._async_formula_form(
            "retail_net", RETAIL_INPUT_NET, user_input
        )

    async def async_step_retail_formula(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The formula as factor and surcharge including VAT."""
        return await self._async_formula_form(
            "retail_formula", RETAIL_INPUT_GROSS, user_input
        )

    async def _async_formula_form(
        self, step_id: str, mode: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        factor = float(self._data.get(CONF_RETAIL_FACTOR, DEFAULT_RETAIL_FACTOR))
        surcharge = float(
            self._data.get(CONF_RETAIL_SURCHARGE, DEFAULT_RETAIL_SURCHARGE)
        )
        if user_input is not None:
            factor, surcharge = _typed_formula(mode, user_input)
            error = _validate_formula(self._data, factor, surcharge)
            if error is None:
                self._data[CONF_RETAIL_FACTOR] = factor
                self._data[CONF_RETAIL_SURCHARGE] = surcharge
                self._data[CONF_RETAIL_INPUT] = mode
                if user_input.get(CONF_RETAIL_SWITCH):
                    # Nothing is saved yet: the same formula, shown the other
                    # way round, so the user sees what became of the numbers.
                    if mode == RETAIL_INPUT_NET:
                        self._data[CONF_RETAIL_INPUT] = RETAIL_INPUT_GROSS
                        return await self.async_step_retail_formula()
                    self._data[CONF_RETAIL_INPUT] = RETAIL_INPUT_NET
                    return await self.async_step_retail_net()
                # Saving the numbers checks them for this year (1.24.1).
                self._data[CONF_RETAIL_FORMULA_YEAR] = dt_util.now().year
                self._open_changes = list(stored_changes(self._data))
                self._kept_changes = []
                self._add_change = bool(user_input.get(CONF_RETAIL_ADD_CHANGE))
                return await self._async_next_change()
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=_formula_schema(mode, factor, surcharge),
            errors=errors,
            description_placeholders={"unit": _price_unit(self._data)},
        )

    async def _async_next_change(self) -> ConfigFlowResult:
        """Walk through the later formulas, then go on with the setup."""
        if self._open_changes or self._add_change:
            return await self.async_step_retail_change()
        if self._kept_changes:
            self._data[CONF_RETAIL_CHANGES] = store_changes(self._kept_changes)
        else:
            self._data.pop(CONF_RETAIL_CHANGES, None)
        return await self._async_tariff_step()

    async def async_step_retail_change(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """One formula with the day it starts on: change it, drop it, add more."""
        errors: dict[str, str] = {}
        mode = self._formula_mode()
        today = await self._async_market_today(self._data)
        if self._open_changes:
            change = self._open_changes[0]
        else:
            # Start from the latest numbers: usually only one item changes.
            last = self._kept_changes[-1] if self._kept_changes else None
            change = FormulaChange(
                next_start(today, self._kept_changes),
                last.factor if last else self._data[CONF_RETAIL_FACTOR],
                last.surcharge if last else self._data[CONF_RETAIL_SURCHARGE],
            )
        if user_input is not None:
            error = None
            if not user_input.get(CONF_RETAIL_REMOVE_CHANGE):
                change = FormulaChange(
                    date.fromisoformat(user_input[CONF_RETAIL_VALID_FROM]),
                    *_typed_formula(mode, user_input),
                )
                if change.start <= today:
                    error = "retail_change_not_ahead"
                elif any(kept.start == change.start for kept in self._kept_changes):
                    error = "retail_change_same_day"
                else:
                    error = _validate_formula(
                        self._data, change.factor, change.surcharge
                    )
                if error is None:
                    self._kept_changes.append(change)
                    self._kept_changes.sort(key=lambda item: item.start)
            if error is None:
                more = bool(user_input.get(CONF_RETAIL_ADD_CHANGE))
                if self._open_changes:
                    self._open_changes.pop(0)
                    self._add_change = self._add_change or more
                else:
                    self._add_change = more
                return await self._async_next_change()
            errors["base"] = error
        return self.async_show_form(
            step_id="retail_change",
            data_schema=_change_schema(mode, change),
            errors=errors,
            description_placeholders={"unit": _price_unit(self._data)},
        )

    async def _async_tariff_step(self) -> ConfigFlowResult:
        """Ask for the network tariff if one was chosen, otherwise save."""
        source = self._data.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF)
        if source == TOU_SOURCE_DATAHUB:
            return await self.async_step_tariff_lookup()
        if source == TOU_SOURCE_MANUAL:
            if self._data.get(CONF_MARKET) in PREFILL_MARKETS:
                return await self.async_step_tariff_prefill()
            return await self.async_step_tariff_windows()
        return self._async_save()

    def _needs_half_hourly_note(self) -> bool:
        """Whether this flow should explain Great Britain's half hours.

        Shown once, and only where it is news: on a new entry for GB, or on a
        reconfigure that moves an entry to GB. Reconfiguring an entry that was
        already British says nothing new and would just cost a click.
        """
        if self._data.get(CONF_MARKET) != "GB":
            return False
        if self._half_hourly_note_shown:
            return False
        if self._entry is None:
            return True
        return self._entry.data.get(CONF_MARKET) != "GB"

    async def async_step_half_hourly_note(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Acknowledge the note, then save what the flow already collected."""
        self._half_hourly_note_shown = True
        return self._async_save()

    def _async_save(self) -> ConfigFlowResult:
        # Hung on the one exit every path reaches, so no branch can skip it.
        if self._needs_half_hourly_note():
            return self.async_show_form(
                step_id="half_hourly_note",
                data_schema=vol.Schema({}),
            )
        source = self._data.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF)
        kept = _KEPT_TARIFF_KEYS.get(source, frozenset())
        retail = self._data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF)
        kept_retail = set(_KEPT_RETAIL_KEYS.get(retail, frozenset()))
        if self._data.get(CONF_MARKET) not in POSTAL_CODE_MARKETS:
            # Only asked for where the grid fee is local, so a market change
            # does not leave a German postal code on a Dutch estimate.
            kept_retail.discard(CONF_POSTAL_CODE)
        data = {
            key: value
            for key, value in self._data.items()
            if (key not in _TARIFF_KEYS or key in kept)
            and (key not in _RETAIL_KEYS or key in kept_retail)
        }
        if self._entry is not None:
            return self.async_update_reload_and_abort(
                self._entry, unique_id=data[CONF_MARKET], data=data
            )
        return self.async_create_entry(
            title=f"Energy Price Forecast EU ({data[CONF_MARKET]})", data=data
        )

    async def async_step_tariff_prefill(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Norway: start from the collected tariff of the user's operator."""
        if user_input is not None:
            chosen = next(
                (
                    operator
                    for operator in self._operators or []
                    if operator.gln == user_input.get(CONF_TOU_OPERATOR)
                ),
                None,
            )
            if chosen is not None:
                # The collection states whole hours; windows stored as text
                # before would otherwise win over what was just chosen.
                self._data.pop(CONF_TOU_LOW_WINDOWS, None)
                self._data.pop(CONF_TOU_PEAK_WINDOWS, None)
                self._data.update(prefill(chosen))
                # Its own paragraph under the step's text; without a
                # chosen operator the text simply ends.
                self._prefill_note = f"\n\n{chosen.name}, {chosen.updated}"
            return await self.async_step_tariff_windows()

        if self._operators is None:
            try:
                self._operators = await async_load_operators(
                    async_get_clientsession(self.hass),
                    str(self._data.get(CONF_MARKET, "")),
                )
            except CollectionUnavailable:
                self._operators = []
        if not self._operators:
            # Nothing to start from: the fields are typed in by hand.
            return await self.async_step_tariff_windows()

        options: list[SelectOptionDict] = []
        seen: set[str] = set()
        for operator in self._operators:
            if operator.gln in seen:
                continue
            seen.add(operator.gln)
            options.append(
                SelectOptionDict(
                    value=operator.gln,
                    label=f"{operator.name} ({operator.updated})"
                    # Seasonal or several special periods: prefilled only
                    # in part, which the step's description explains.
                    + (" \u26a0" if operator.uncertain else ""),
                )
            )
        return self.async_show_form(
            step_id="tariff_prefill",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_TOU_OPERATOR): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            description_placeholders={"source": ATTRIBUTION},
        )

    async def async_step_tariff_windows(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """When the network is cheap, when it is expensive, and in which months."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                windows = _normalize_windows(user_input)
            except InvalidWindows:
                error: str | None = "tou_windows_invalid"
            else:
                error = _validate_windows(windows)
            if error is None:
                for key in _HOUR_WINDOW_KEYS:
                    self._data.pop(key, None)
                self._data.update(windows)
                return await self.async_step_tariff_rates()
            errors["base"] = error
        return self.async_show_form(
            step_id="tariff_windows",
            data_schema=_windows_schema({**self._data, **(user_input or {})}),
            errors=errors,
            description_placeholders={"prefill": self._prefill_note},
        )

    async def async_step_tariff_rates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The amounts, for exactly the windows and seasons chosen before."""
        if user_input is not None:
            self._data.update(_normalize_rates(user_input))
            return self._async_save()
        return self.async_show_form(
            step_id="tariff_rates",
            data_schema=_rates_schema(self._data),
            description_placeholders={"unit": _price_unit(self._data)},
        )

    async def async_step_tariff_lookup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Denmark: the operator's published tariff, looked up once a day."""
        if user_input and user_input.get(CONF_TOU_TARIFF):
            self._data[CONF_TOU_TARIFF] = user_input[CONF_TOU_TARIFF]
            return self._async_save()

        if self._tariffs is None:
            try:
                self._tariffs = await async_list_household_tariffs(
                    async_get_clientsession(self.hass), dt_util.now().date()
                )
            except DatahubError:
                self._tariffs = None
        if not self._tariffs:
            # Nothing to choose from. Submitting this empty form asks again.
            self._tariffs = None
            return self.async_show_form(
                step_id="tariff_lookup",
                data_schema=vol.Schema({}),
                errors={"base": "datahub_unavailable"},
            )

        options = [
            SelectOptionDict(value=tariff.value, label=tariff.label)
            for tariff in self._tariffs
        ]
        stored = self._data.get(CONF_TOU_TARIFF)
        field = (
            vol.Required(CONF_TOU_TARIFF, default=stored)
            if stored in {option["value"] for option in options}
            else vol.Required(CONF_TOU_TARIFF)
        )
        return self.async_show_form(
            step_id="tariff_lookup",
            data_schema=vol.Schema(
                {
                    field: SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
        )


# The own price source (1.21.0). Problems the user can overrule by saving
# the same sensor a second time: they come from a comparison that can be
# wrong on an odd day, or from a source that is only momentarily empty. A
# unit or a currency that does not fit is never mixed, whatever is clicked.
_OVERRULABLE = frozenset(
    {
        "own_published_mismatch",
        "own_forecast_mismatch",
        "own_no_prices",
        "own_unavailable",
        "own_service_failed",
    }
)
_OWN_STATUS_ERRORS = {
    STATUS_ENTITY_MISSING: "own_entity_missing",
    STATUS_UNAVAILABLE: "own_unavailable",
    STATUS_UNKNOWN_FORMAT: "own_unknown_format",
    STATUS_UNIT_UNKNOWN: "own_unit_unknown",
    STATUS_CURRENCY_MISMATCH: "own_currency_mismatch",
    STATUS_NO_PRICES: "own_no_prices",
    STATUS_SERVICE_FAILED: "own_service_failed",
}


def _own_source_schema(current: str | None) -> vol.Schema:
    # Only sensors of the two integrations whose format is understood, so
    # the list is short and nothing else can be picked by mistake.
    key = (
        vol.Optional(CONF_OWN_PRICE_ENTITY, description={"suggested_value": current})
        if current
        else vol.Optional(CONF_OWN_PRICE_ENTITY)
    )
    return vol.Schema(
        {
            key: EntitySelector(
                EntitySelectorConfig(
                    filter=[
                        {"integration": "nordpool", "domain": "sensor"},
                        {"integration": "entsoe", "domain": "sensor"},
                    ]
                )
            )
        }
    )


class OwnPriceSourceOptionsFlow(config_entries.OptionsFlow):
    """One small dialog: the own price source, checked before it is saved.

    Kept apart from the main settings on purpose. It is optional, most
    people never need it, and the main dialog is long enough.
    """

    def __init__(self) -> None:
        # The sensor and the problem last shown, so saving the same sensor
        # again overrules a problem from _OVERRULABLE.
        self._rejected: tuple[str, str] | None = None
        self._units = {"source_unit": "-", "series_unit": "-"}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self.config_entry.data.get(CONF_MARKET) in FORECAST_ONLY_MARKETS:
            return await self.async_step_own_source_forecast_only(user_input)
        return await self.async_step_own_source(user_input)

    async def async_step_own_source(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_own_source_step("own_source", user_input)

    async def async_step_own_source_forecast_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_own_source_step(
            "own_source_forecast_only", user_input
        )

    async def _async_own_source_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = self.config_entry.options.get(CONF_OWN_PRICE_ENTITY)
        if user_input is not None:
            entity = str(user_input.get(CONF_OWN_PRICE_ENTITY) or "").strip()
            if not entity:
                return self.async_create_entry(data={})
            error = await self._async_check(entity)
            if error is None or (
                error in _OVERRULABLE and self._rejected == (entity, error)
            ):
                return self.async_create_entry(data={CONF_OWN_PRICE_ENTITY: entity})
            self._rejected = (entity, error)
            errors["base"] = error
            current = entity
        return self.async_show_form(
            step_id=step_id,
            data_schema=_own_source_schema(current),
            errors=errors,
            description_placeholders=self._units,
        )

    async def _async_check(self, entity: str) -> str | None:
        """Read the sensor once, the way the integration will, and judge it.

        Without a loaded entry there is no series to compare with; then the
        sensor is taken as it is and the diagnostics report on it later.
        """
        entry = self.config_entry
        if entry.state is not config_entries.ConfigEntryState.LOADED:
            return None
        coordinator = entry.runtime_data
        series = getattr(coordinator, "api_price_series", None)
        if not isinstance(series, dict):
            return None
        unit = series.get("unit")
        source = OwnPriceSource(self.hass, entity, coordinator.zone)
        slots = await source.async_read(unit, dt_util.utcnow())
        self._units = {
            "source_unit": str(source.unit or "-"),
            "series_unit": str(unit or "-"),
        }
        if source.status != STATUS_OK:
            return _OWN_STATUS_ERRORS.get(source.status)
        problem = level_check(slots, series.get("entries"), series_currency(unit))
        return f"own_{problem}" if problem else None
