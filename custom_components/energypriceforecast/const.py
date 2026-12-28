"""Constants for Energy Price Forecast EU."""

from typing import Final

DOMAIN: Final = "energypriceforecast"
NAME: Final = "Energy Price Forecast EU"

# Sent as the User-Agent, so the API can tell which version a request came
# from. Must equal manifest.json's version - test_version.py enforces that,
# because this drifted to 0.1.0 for ten releases and every request from
# every user was mislabelled the whole time.
VERSION: Final = "2.0.0"
DEFAULT_API_URL: Final = (
    "https://api.energypriceforecast.eu/api/v1/home-assistant/summary"
)
PRICES_API_URL: Final = (
    "https://api.energypriceforecast.eu/api/v1/home-assistant/prices"
)
DEFAULT_HORIZON_HOURS: Final = 48

# The second forecast model, up to nine days instead of five. The same two
# endpoints under /api/v2/, with the same field names plus a few new ones.
# A choice, never a silent switch: an entry without the key is on the current
# model, and the new one is not replaced by the old when it is unavailable.
NEW_MODEL_API_URL: Final = (
    "https://api.energypriceforecast.eu/api/v2/home-assistant/summary"
)
NEW_MODEL_PRICES_API_URL: Final = (
    "https://api.energypriceforecast.eu/api/v2/home-assistant/prices"
)
CONF_FORECAST_MODEL: Final = "forecast_model"
# Stored as the API version, because "current" and "new" stop being true
# one day while a stored value has to keep meaning the same thing.
FORECAST_MODEL_CURRENT: Final = "v1"
FORECAST_MODEL_NEW: Final = "v2"
FORECAST_MODELS: Final[tuple[str, ...]] = (
    FORECAST_MODEL_CURRENT,
    FORECAST_MODEL_NEW,
)
DEFAULT_FORECAST_MODEL: Final = FORECAST_MODEL_CURRENT

# The horizons the config flow offers, and the ceiling everything else clamps
# to. The API accepts hours=168 as a request parameter, but the current model
# never produces more than 120 hours of data. Offering more for it would
# promise coverage that never arrives, and the "Allowed horizon" diagnostic
# sensor would then contradict the value the user just picked.
HORIZON_HOURS_OPTIONS: Final[tuple[int, ...]] = (24, 48, 72, 120)
MAX_HORIZON_HOURS: Final = 120
# Only with the new model; the form refuses them for the current one. 240 is
# what the API calls "everything": the forecast ends with the ninth day, so
# the used horizon is some hours less, depending on the time of day.
NEW_MODEL_HORIZON_HOURS_OPTIONS: Final[tuple[int, ...]] = (168, 240)

DEFAULT_WINDOW_HOURS: Final = 4
DEFAULT_UPDATE_INTERVAL_MINUTES: Final = 30
MIN_UPDATE_INTERVAL_MINUTES: Final = 15
MAX_UPDATE_INTERVAL_MINUTES: Final = 120

CONF_MARKET: Final = "market"
CONF_HORIZON_HOURS: Final = "horizon_hours"
CONF_WINDOW_HOURS: Final = "window_hours"
CONF_API_KEY: Final = "api_key"
# Until 1.6.0 retail pricing was a checkbox. Only the migration still reads it.
CONF_RETAIL_PRICING: Final = "retail_pricing"
# Where the retail price comes from: nowhere, the API's estimate, or the
# user's own formula (day-ahead x factor + surcharge, see retail_formula.py).
CONF_RETAIL_SOURCE: Final = "retail_source"
RETAIL_SOURCE_OFF: Final = "off"
RETAIL_SOURCE_ESTIMATE: Final = "estimate"
RETAIL_SOURCE_FORMULA: Final = "formula"
RETAIL_SOURCES: Final[tuple[str, ...]] = (
    RETAIL_SOURCE_OFF,
    RETAIL_SOURCE_ESTIMATE,
    RETAIL_SOURCE_FORMULA,
)
CONF_RETAIL_FACTOR: Final = "retail_factor"
DEFAULT_RETAIL_FACTOR: Final = 1.0
# Above 0, or the order of the hours - and every plan built on it - would
# stop meaning anything. 10 leaves room for any VAT and then some.
MIN_RETAIL_FACTOR: Final = 0.01
MAX_RETAIL_FACTOR: Final = 10.0
# Per kWh including VAT, in the unit of the price sensors. Wide enough for
# koruna and krona as well as euro, and negative for contracts with a
# discount on the day-ahead price.
CONF_RETAIL_SURCHARGE: Final = "retail_surcharge"
# The local year in which factor and surcharge were last saved or confirmed
# (1.24.1). Grid fees and levies usually change on 1 January; from then on a
# notice under Settings > Repairs asks to check them (formula_check.py).
CONF_RETAIL_FORMULA_YEAR: Final = "retail_formula_year"
# How the formula was typed (1.25.0): as a VAT rate and a net amount, the way
# a bill lists it, or as factor and surcharge. Both are stored as factor and
# surcharge; this only decides which form opens. Entries from before have no
# such key and keep the form they were set up in.
CONF_RETAIL_INPUT: Final = "retail_input"
RETAIL_INPUT_NET: Final = "net"
RETAIL_INPUT_GROSS: Final = "gross"
# Later formulas, each with the local day it starts on (formula_dates.py).
CONF_RETAIL_CHANGES: Final = "retail_changes"
# Only fields of the setup dialog, never stored.
CONF_RETAIL_VAT: Final = "retail_vat"
CONF_RETAIL_NET: Final = "retail_net_amount"
CONF_RETAIL_SWITCH: Final = "retail_switch_input"
CONF_RETAIL_ADD_CHANGE: Final = "retail_add_change"
CONF_RETAIL_VALID_FROM: Final = "retail_valid_from"
CONF_RETAIL_REMOVE_CHANGE: Final = "retail_remove_change"
# The factor's limits, read as a VAT rate.
MIN_RETAIL_VAT: Final = -99.0
MAX_RETAIL_VAT: Final = 900.0
# Bills are in cents, the price sensors in euro. No household pays 2 EUR/kWh
# on top of the exchange price, so an amount above that was typed in cents.
MAX_PLAUSIBLE_SURCHARGE: Final[dict[str, float]] = {
    "EUR": 2.0,
    "CHF": 2.0,
    "GBP": 2.0,
}
DEFAULT_RETAIL_SURCHARGE: Final = 0.0
MIN_RETAIL_SURCHARGE: Final = -100.0
MAX_RETAIL_SURCHARGE: Final = 100.0

# Grid charges that change with the time of day, new in 1.7.0. They belong
# inside the factor, because a price sheet states them without VAT - see
# time_of_use.py, which also lists which markets have them.
CONF_TOU_SOURCE: Final = "tou_source"
TOU_SOURCE_OFF: Final = "off"
TOU_SOURCE_MANUAL: Final = "manual"
# Denmark is the one market that publishes every operator's tariff in
# machine-readable form, so there it can be looked up instead of typed.
TOU_SOURCE_DATAHUB: Final = "datahub"
TOU_SOURCES: Final[tuple[str, ...]] = (
    TOU_SOURCE_OFF,
    TOU_SOURCE_MANUAL,
    TOU_SOURCE_DATAHUB,
)
# Where the published Danish tariffs apply, and where the Norwegian
# collection can prefill the fields the user then checks.
DATAHUB_MARKETS: Final[frozenset[str]] = frozenset({"DK1", "DK2"})
PREFILL_MARKETS: Final[frozenset[str]] = frozenset(
    {"NO1", "NO2", "NO3", "NO4", "NO5"}
)

CONF_TOU_LOW_START: Final = "tou_low_start"
CONF_TOU_LOW_END: Final = "tou_low_end"
CONF_TOU_PEAK_START: Final = "tou_peak_start"
CONF_TOU_PEAK_END: Final = "tou_peak_end"
# Since 1.19.0 the windows are text, several per level and on the quarter
# hour ("06:00-08:00, 17:15-20:45"). The four whole hours above are only
# read, from entries set up before.
CONF_TOU_LOW_WINDOWS: Final = "tou_low_windows"
CONF_TOU_PEAK_WINDOWS: Final = "tou_peak_windows"
CONF_TOU_WEEKEND: Final = "tou_weekend"
CONF_TOU_RATE_LOW: Final = "tou_rate_low"
CONF_TOU_RATE_STANDARD: Final = "tou_rate_standard"
CONF_TOU_RATE_PEAK: Final = "tou_rate_peak"
CONF_TOU_WINTER: Final = "tou_winter"
CONF_TOU_WINTER_FROM: Final = "tou_winter_from"
CONF_TOU_WINTER_TO: Final = "tou_winter_to"
CONF_TOU_WINTER_RATE_LOW: Final = "tou_winter_rate_low"
CONF_TOU_WINTER_RATE_STANDARD: Final = "tou_winter_rate_standard"
CONF_TOU_WINTER_RATE_PEAK: Final = "tou_winter_rate_peak"
CONF_TOU_TARIFF: Final = "tou_tariff"
# Only asked in the dialog, never stored: which Norwegian operator's
# collected tariff the fields should start from.
CONF_TOU_OPERATOR: Final = "tou_operator"

# Per kWh, without VAT, in the unit of the price sensors. A network charge
# is never negative, but a discount the operator books separately can be,
# and Danish operators do exactly that.
MIN_TOU_RATE: Final = -10.0
MAX_TOU_RATE: Final = 10.0
DEFAULT_TOU_WINTER_FROM: Final = 11
DEFAULT_TOU_WINTER_TO: Final = 3

# A tariff window is stated in the market's own clock, not in the clock of
# whoever configured Home Assistant, and not every market is on Central
# European Time: Portugal and Ireland are an hour behind it, Finland, Greece,
# Bulgaria, Romania and the Baltic states an hour ahead. Each entry is the
# zone the API itself reports for that market, so a window of "22 to 6" means the same hours here as on the
# grid operator's price sheet. test_markets.py keeps the list complete.
MARKET_TIME_ZONES: Final[dict[str, str]] = {
    "AT": "Europe/Vienna",
    "BE": "Europe/Brussels",
    "BG": "Europe/Sofia",
    "CH": "Europe/Zurich",
    "CZ": "Europe/Prague",
    "DE": "Europe/Berlin",
    "DK1": "Europe/Copenhagen",
    "DK2": "Europe/Copenhagen",
    "EE": "Europe/Tallinn",
    "ES": "Europe/Madrid",
    "FI": "Europe/Helsinki",
    "FR": "Europe/Paris",
    "GB": "Europe/London",
    "GR": "Europe/Athens",
    "HR": "Europe/Zagreb",
    "HU": "Europe/Budapest",
    "IE": "Europe/Dublin",
    "ITN": "Europe/Rome",
    "IT_CNOR": "Europe/Rome",
    "IT_CSUD": "Europe/Rome",
    "IT_SUD": "Europe/Rome",
    "IT_CALA": "Europe/Rome",
    "IT_SICI": "Europe/Rome",
    "IT_SARD": "Europe/Rome",
    "LT": "Europe/Vilnius",
    "LV": "Europe/Riga",
    "NL": "Europe/Amsterdam",
    "NO1": "Europe/Oslo",
    "NO2": "Europe/Oslo",
    "NO3": "Europe/Oslo",
    "NO4": "Europe/Oslo",
    "NO5": "Europe/Oslo",
    "PL": "Europe/Warsaw",
    "PT": "Europe/Lisbon",
    "RO": "Europe/Bucharest",
    "SE1": "Europe/Stockholm",
    "SE2": "Europe/Stockholm",
    "SE3": "Europe/Stockholm",
    "SE4": "Europe/Stockholm",
    "SI": "Europe/Ljubljana",
    "SK": "Europe/Bratislava",
}
# Only reached by a market added to MARKETS without a zone, which the tests
# refuse - and by then Central European Time is the likeliest guess.
DEFAULT_TIME_ZONE: Final = "Europe/Brussels"
CONF_POSTAL_CODE: Final = "postal_code"

# How often the contract prices a new slot. The exchange has moved to quarter
# hours, but a large part of the dynamic contracts still bills the hourly mean
# of those quarters: such a household never pays a quarter-hour price, so
# ranking quarters would be noise for them. The market's own resolution stays
# the default, because that is what every entry configured so far was getting.
CONF_PRICE_RESOLUTION: Final = "price_resolution"
PRICE_RESOLUTION_QUARTER_HOURLY: Final = "quarter_hourly"
PRICE_RESOLUTION_HOURLY: Final = "hourly"
PRICE_RESOLUTIONS: Final[tuple[str, ...]] = (
    PRICE_RESOLUTION_QUARTER_HOURLY,
    PRICE_RESOLUTION_HOURLY,
)
DEFAULT_PRICE_RESOLUTION: Final = PRICE_RESOLUTION_QUARTER_HOURLY
CONF_LOCAL_CURRENCY: Final = "local_currency"
DEFAULT_LOCAL_CURRENCY: Final = False
CONF_UPDATE_INTERVAL_MINUTES: Final = "update_interval_minutes"
CONF_CHEAPEST_HOURS_COUNT: Final = "cheapest_hours_count"
DEFAULT_CHEAPEST_HOURS_COUNT: Final = 0
MAX_CHEAPEST_HOURS_COUNT: Final = 48

# The cheapest-hours block: a fixed, repeating period of CONF_..._WINDOW_HOURS
# hours, anchored to local midnight plus CONF_..._START_HOUR. CONF_..._COUNT
# hours are picked once per block and never re-picked once published, even if
# a later forecast update would rank them differently - see planning.py.
CONF_CHEAPEST_HOURS_WINDOW_HOURS: Final = "cheapest_hours_window_hours"
DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS: Final = 24
MIN_CHEAPEST_HOURS_WINDOW_HOURS: Final = 2
# A block can never be longer than the forecast that has to cover it, or no
# plan could ever be published for it. A whole week needs the new model; the
# form checks that for every block longer than MAX_HORIZON_HOURS.
MAX_CHEAPEST_HOURS_WINDOW_HOURS: Final = 168
CONF_CHEAPEST_HOURS_START_HOUR: Final = "cheapest_hours_start_hour"
DEFAULT_CHEAPEST_HOURS_START_HOUR: Final = 0

# The weekend plan: a separate, fixed Saturday 00:00 - Monday 00:00 block for
# loads that are specifically flexible on weekends (e.g. EV charging), picked
# and locked the same way as the regular cheapest-hours block.
CONF_WEEKEND_HOURS_COUNT: Final = "weekend_hours_count"
DEFAULT_WEEKEND_HOURS_COUNT: Final = 0
MAX_WEEKEND_HOURS_COUNT: Final = 48

# The greenest-hours plan: the same block as the cheapest-hours one, but
# picked on CO2 intensity instead of price. It deliberately shares the block
# length and start hour: how flexible a load is, is a property of the
# household, not of the number being optimised - and two independent block
# geometries would double the settings for a distinction nobody makes.
# The mirror of the cheapest-hours plan: the hours to stay out of, for a
# battery that should discharge then or a load that should not run. Same
# block, same locking; off unless a count is set, so nobody who ignores it
# gains an entity.
CONF_EXPENSIVE_HOURS_COUNT: Final = "expensive_hours_count"
DEFAULT_EXPENSIVE_HOURS_COUNT: Final = 0
MAX_EXPENSIVE_HOURS_COUNT: Final = 48

CONF_GREENEST_HOURS_COUNT: Final = "greenest_hours_count"
DEFAULT_GREENEST_HOURS_COUNT: Final = 0
MAX_GREENEST_HOURS_COUNT: Final = 48

# "Charge or wait" (2.1.0), only with the new forecast model. The energy
# turns the saving into an amount; 0 leaves the amount out.
CONF_CHARGE_ENERGY_KWH: Final = "charge_energy_kwh"
DEFAULT_CHARGE_ENERGY_KWH: Final = 0
MAX_CHARGE_ENERGY_KWH: Final = 200
CONF_MAX_WAIT_DAYS: Final = "max_wait_days"
DEFAULT_MAX_WAIT_DAYS: Final = 5
MIN_MAX_WAIT_DAYS: Final = 2
MAX_MAX_WAIT_DAYS: Final = 9

# The combined window's score arrives as 0..1 with 0 being the best window in
# the horizon - an internal ranking key that was exposed unchanged and read
# backwards by everyone. Rescaled to 0..100 with 100 being best.
COMBINED_SCORE_SCALE: Final = 100

# The combined score for now (1.5.0), see scoring.py. Its reference is the
# next 24 hours, but only as far as prices are published: over 30 days the
# frozen forecast for tomorrow's early hours ran 1.5-4.3 ct/kWh too low in
# 11 of 12 markets, enough to move the score by 18-24 points at noon in Norway.
COMBINED_SCORE_REFERENCE_HOURS: Final = 24
# Just before the auction the published prices end at midnight; fewer hours
# than this are too few to rank the present against.
COMBINED_SCORE_MIN_REFERENCE_HOURS: Final = 4
# A spread below these counts as none, so a quantity that barely moves barely
# moves the ranking. Chosen, not derived: a hydro grid sits at 20-21 g all
# day, and without a floor a tenth of a gram swung the score by 25 points.
COMBINED_SCORE_CO2_FLOOR_G_KWH: Final = 25.0
COMBINED_SCORE_PRICE_FLOOR_SHARE: Final = 0.10

PLATFORMS: Final = ["sensor", "binary_sensor"]

# The user's own price source (1.21.0): a sensor of Nord Pool or ENTSO-e
# whose day-ahead prices replace forecast hours - see own_prices.py. Stored
# in the entry's options, set in its own small dialog.
CONF_OWN_PRICE_ENTITY: Final = "own_price_entity"
# Where the API may pass on no exchange prices at all, only its forecast.
# Only the wording of the dialog depends on it: the source is offered in
# every market, because elsewhere it is usually earlier than the API.
FORECAST_ONLY_MARKETS: Final[frozenset[str]] = frozenset(
    {
        "NO1", "NO3", "NO4", "NO5", "SE1", "SE2", "FI", "RO", "SK", "GR", "BG", "HR",
        "IT_CNOR", "IT_CSUD", "IT_SUD", "IT_CALA", "IT_SICI", "IT_SARD", "GB",
        "EE", "LV", "LT", "IE",
    }
)

# Zones only the new forecast model covers. The dialog refuses them together
# with the current model instead of switching the model behind the user's back.
NEW_MODEL_ONLY_MARKETS: Final[frozenset[str]] = frozenset({"EE", "LV", "LT", "IE"})

# Markets where the API can compute an assumption-based retail (all-in)
# price - the "estimate" retail source. Germany additionally requires a
# postal code for the grid-fee lookup; the other markets use country-wide
# default assumptions. The own formula works in every market.
# Germany prices the grid fee by postal code; every other estimate market
# uses country-wide assumptions and needs nothing beyond the market.
POSTAL_CODE_MARKETS: Final[frozenset[str]] = frozenset({"DE"})

# Markets the API marks with "price spike possible": the regional spike-risk
# index covers the Central-West-European markets that set each other's
# evening prices. Everywhere else the entity is not created.
SPIKE_HINT_MARKETS: Final[frozenset[str]] = frozenset(
    {"AT", "BE", "CZ", "DE", "DK1", "DK2", "FR", "NL"}
)
RETAIL_MARKETS: Final[frozenset[str]] = frozenset(
    {"DE", "NL", "DK1", "DK2", "AT", "NO1", "NO2", "NO3", "NO4", "NO5"}
)

# Markets whose prices the API can convert from euro into their own
# currency, at the ECB's daily reference rate. Only markets the API answers
# in euro by default are listed: Denmark and Norway get DKK and NOK without
# asking, so the option has nothing to change there - and must not change
# anything, because the currency becomes part of a stored plan's key, and a
# key that changed on upgrade would re-pick a plan halfway through its block.
LOCAL_CURRENCY_BY_MARKET: Final[dict[str, str]] = {
    "CZ": "CZK",
    "PL": "PLN",
    "SE1": "SEK",
    "SE2": "SEK",
    "SE3": "SEK",
    "SE4": "SEK",
}

# What the API answers a market in when no currency is asked for. It stores
# euro (pounds for Great Britain) and converts these markets on the way out,
# so their prices - and every amount a user types to go with them, such as a
# retail surcharge or a grid charge - are in this currency. Every market not
# listed is answered in euro.
API_DEFAULT_CURRENCY_BY_MARKET: Final[dict[str, str]] = {
    "CH": "CHF",
    "DK1": "DKK",
    "DK2": "DKK",
    "GB": "GBP",
    "NO1": "NOK",
    "NO2": "NOK",
    "NO3": "NOK",
    "NO4": "NOK",
    "NO5": "NOK",
    "RO": "RON",
}

MARKETS: Final[dict[str, str]] = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "CH": "Switzerland",
    "CZ": "Czechia",
    "DE": "Germany",
    "DK1": "Denmark DK1",
    "DK2": "Denmark DK2",
    "EE": "Estonia (new model only)",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "GB": "Great Britain",
    "GR": "Greece",
    "HR": "Croatia",
    "HU": "Hungary",
    "IE": "Ireland (new model only)",
    "ITN": "Italy North (ITN)",
    "IT_CNOR": "Italy Centre-North (IT_CNOR)",
    "IT_CSUD": "Italy Centre-South (IT_CSUD)",
    "IT_SUD": "Italy South (IT_SUD)",
    "IT_CALA": "Italy Calabria (IT_CALA)",
    "IT_SICI": "Italy Sicily (IT_SICI)",
    "IT_SARD": "Italy Sardinia (IT_SARD)",
    "LT": "Lithuania (new model only)",
    "LV": "Latvia (new model only)",
    "NL": "Netherlands",
    "NO1": "Norway NO1",
    "NO2": "Norway NO2",
    "NO3": "Norway NO3",
    "NO4": "Norway NO4",
    "NO5": "Norway NO5",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SE1": "Sweden SE1",
    "SE2": "Sweden SE2",
    "SE3": "Sweden SE3",
    "SE4": "Sweden SE4",
    "SI": "Slovenia",
    "SK": "Slovakia",
}
