"""Energy Price Forecast EU integration."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date, tzinfo

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import EnergyPriceForecastApi, api_urls, requested_currency
from .const import (
    CONF_API_KEY,
    CONF_CHARGE_ENERGY_KWH,
    CONF_CHEAPEST_HOURS_COUNT,
    CONF_CHEAPEST_HOURS_START_HOUR,
    CONF_CHEAPEST_HOURS_WINDOW_HOURS,
    CONF_FORECAST_MODEL,
    CONF_HORIZON_HOURS,
    CONF_LOCAL_CURRENCY,
    CONF_MARKET,
    CONF_MAX_WAIT_DAYS,
    CONF_OWN_PRICE_ENTITY,
    CONF_POSTAL_CODE,
    CONF_PRICE_RESOLUTION,
    CONF_RETAIL_FACTOR,
    CONF_RETAIL_PRICING,
    CONF_RETAIL_SOURCE,
    CONF_RETAIL_SURCHARGE,
    CONF_TOU_SOURCE,
    CONF_TOU_TARIFF,
    CONF_UPDATE_INTERVAL_MINUTES,
    CONF_EXPENSIVE_HOURS_COUNT,
    CONF_GREENEST_HOURS_COUNT,
    CONF_WEEKEND_HOURS_COUNT,
    CONF_WINDOW_HOURS,
    DEFAULT_CHARGE_ENERGY_KWH,
    DEFAULT_CHEAPEST_HOURS_COUNT,
    DEFAULT_CHEAPEST_HOURS_START_HOUR,
    DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS,
    DEFAULT_FORECAST_MODEL,
    DEFAULT_HORIZON_HOURS,
    DEFAULT_LOCAL_CURRENCY,
    DEFAULT_MAX_WAIT_DAYS,
    DEFAULT_RETAIL_FACTOR,
    DEFAULT_PRICE_RESOLUTION,
    DEFAULT_RETAIL_SURCHARGE,
    DEFAULT_TIME_ZONE,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DEFAULT_EXPENSIVE_HOURS_COUNT,
    DEFAULT_GREENEST_HOURS_COUNT,
    DEFAULT_WEEKEND_HOURS_COUNT,
    DOMAIN,
    MARKET_TIME_ZONES,
    MAX_HORIZON_HOURS,
    PLATFORMS,
    RETAIL_SOURCE_ESTIMATE,
    RETAIL_SOURCE_OFF,
    TOU_SOURCE_DATAHUB,
    TOU_SOURCE_MANUAL,
    TOU_SOURCE_OFF,
)
from .dashboard import async_register_actions
from .coordinator import EnergyPriceForecastCoordinator
from .dk_datahub import DatahubError, async_load_rates
from .formula_check import async_clear_notice as async_clear_formula_notice
from .formula_check import async_update_notice as async_update_formula_notice
from .formula_dates import stored_changes
from .late_prices import async_clear_notice, async_update_notice
from .time_of_use import HourlyTable, TariffSource, schedule_from_config

_LOGGER = logging.getLogger(__name__)


async def _async_tariff(
    hass: HomeAssistant, entry: ConfigEntry
) -> tuple[
    TariffSource | None,
    Callable[[date], Awaitable[TariffSource | None]] | None,
    tzinfo,
]:
    """The network tariff this entry prices with, and its market's clock.

    A schedule the user typed in never changes on its own, so it is built
    once here. Denmark's published tariff does change - three times a year -
    so what is built here is a loader the coordinator calls once a day.
    """
    market = entry.data[CONF_MARKET]
    zone = (
        await dt_util.async_get_time_zone(
            MARKET_TIME_ZONES.get(market, DEFAULT_TIME_ZONE)
        )
        or dt_util.UTC
    )
    source = entry.data.get(CONF_TOU_SOURCE, TOU_SOURCE_OFF)
    if source == TOU_SOURCE_MANUAL:
        return schedule_from_config(entry.data, zone), None, zone
    if source == TOU_SOURCE_DATAHUB:
        choice = str(entry.data.get(CONF_TOU_TARIFF) or "")
        session = async_get_clientsession(hass)
        horizon = int(entry.data.get(CONF_HORIZON_HOURS, DEFAULT_HORIZON_HOURS))
        # Every hour of the forecast needs a rate, and the horizon is given
        # in hours from now, so it can reach into the day after tomorrow.
        days = -(-horizon // 24) + 1

        async def _load(day: date) -> TariffSource | None:
            try:
                rates = await async_load_rates(session, choice, day, days)
            except DatahubError as err:
                # The tariffs are published months ahead, so the table loaded
                # yesterday still covers today: a failed reload is a line in
                # the log, not something the user has to act on.
                _LOGGER.warning("Danish grid tariff could not be updated: %s", err)
                return None
            return HourlyTable(prices=rates, zone=zone, name=choice)

        return None, _load, zone
    return None, None, zone


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which exist even while no market is loaded."""
    async_register_actions(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one configured market."""
    # An entry saved before the option existed has no such key, which reads
    # as off: exactly the currency it was getting before.
    currency = requested_currency(
        entry.data[CONF_MARKET],
        entry.data.get(CONF_LOCAL_CURRENCY, DEFAULT_LOCAL_CURRENCY),
    )
    tariff, tariff_loader, zone = await _async_tariff(hass, entry)
    # An entry saved before the choice existed has no such key and stays on
    # the current model.
    model = entry.data.get(CONF_FORECAST_MODEL, DEFAULT_FORECAST_MODEL)
    base_url, prices_url = api_urls(model)
    api = EnergyPriceForecastApi(
        session=async_get_clientsession(hass),
        base_url=base_url,
        prices_url=prices_url,
        market=entry.data[CONF_MARKET],
        horizon_hours=entry.data[CONF_HORIZON_HOURS],
        window_hours=entry.data[CONF_WINDOW_HOURS],
        api_key=entry.data.get(CONF_API_KEY),
        currency=currency,
        price_resolution=entry.data.get(
            CONF_PRICE_RESOLUTION, DEFAULT_PRICE_RESOLUTION
        ),
        model=model,
    )
    coordinator = EnergyPriceForecastCoordinator(
        hass,
        api,
        entry=entry,
        retail_source=entry.data.get(CONF_RETAIL_SOURCE, RETAIL_SOURCE_OFF),
        retail_factor=entry.data.get(CONF_RETAIL_FACTOR, DEFAULT_RETAIL_FACTOR),
        retail_surcharge=entry.data.get(
            CONF_RETAIL_SURCHARGE, DEFAULT_RETAIL_SURCHARGE
        ),
        retail_changes=stored_changes(entry.data),
        postal_code=entry.data.get(CONF_POSTAL_CODE),
        update_interval_minutes=entry.data.get(
            CONF_UPDATE_INTERVAL_MINUTES, DEFAULT_UPDATE_INTERVAL_MINUTES
        ),
        cheapest_hours_count=entry.data.get(
            CONF_CHEAPEST_HOURS_COUNT, DEFAULT_CHEAPEST_HOURS_COUNT
        ),
        cheapest_hours_window_hours=entry.data.get(
            CONF_CHEAPEST_HOURS_WINDOW_HOURS, DEFAULT_CHEAPEST_HOURS_WINDOW_HOURS
        ),
        cheapest_hours_start_hour=entry.data.get(
            CONF_CHEAPEST_HOURS_START_HOUR, DEFAULT_CHEAPEST_HOURS_START_HOUR
        ),
        weekend_hours_count=entry.data.get(
            CONF_WEEKEND_HOURS_COUNT, DEFAULT_WEEKEND_HOURS_COUNT
        ),
        expensive_hours_count=entry.data.get(
            CONF_EXPENSIVE_HOURS_COUNT, DEFAULT_EXPENSIVE_HOURS_COUNT
        ),
        greenest_hours_count=entry.data.get(
            CONF_GREENEST_HOURS_COUNT, DEFAULT_GREENEST_HOURS_COUNT
        ),
        window_hours=entry.data[CONF_WINDOW_HOURS],
        charge_energy_kwh=entry.data.get(
            CONF_CHARGE_ENERGY_KWH, DEFAULT_CHARGE_ENERGY_KWH
        ),
        max_wait_days=entry.data.get(CONF_MAX_WAIT_DAYS, DEFAULT_MAX_WAIT_DAYS),
        currency=currency,
        price_resolution=entry.data.get(
            CONF_PRICE_RESOLUTION, DEFAULT_PRICE_RESOLUTION
        ),
        tariff=tariff,
        tariff_loader=tariff_loader,
        zone=zone,
        # Kept in the options, not the data: the settings dialog rewrites
        # the data as a whole, and must not drop a source set elsewhere.
        own_price_entity=entry.options.get(CONF_OWN_PRICE_ENTITY) or None,
        forecast_model=model,
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    if (unsubscribe := coordinator.async_listen_own_source()) is not None:
        entry.async_on_unload(unsubscribe)

    # While the published prices are late and no own source is set, a
    # notice under Settings > Repairs says where to set one (1.23.0).
    @callback
    def _late_prices_notice() -> None:
        async_update_notice(hass, entry, coordinator.price_series, coordinator.data)

    _late_prices_notice()
    entry.async_on_unload(coordinator.async_add_listener(_late_prices_notice))
    entry.async_on_unload(lambda: async_clear_notice(hass, entry))

    # From 1 January a notice asks to check the own formula's numbers
    # (1.24.1). Checked on every refresh, so it also appears in a new year
    # that begins while Home Assistant is running.
    @callback
    def _formula_notice() -> None:
        async_update_formula_notice(hass, entry)

    _formula_notice()
    entry.async_on_unload(coordinator.async_add_listener(_formula_notice))
    # Not cleared on unload: a restart must not bring back a notice the
    # user chose to ignore. Removing the entry clears it.
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring an older config entry up to the current schema."""
    if entry.version == 1:
        data = dict(entry.data)
        horizon = data.get(CONF_HORIZON_HOURS, DEFAULT_HORIZON_HOURS)
        try:
            horizon = int(horizon)
        except (TypeError, ValueError):
            horizon = DEFAULT_HORIZON_HOURS
        # 168 was offered as a horizon for a while, but the forecast never
        # produced more than MAX_HORIZON_HOURS of data, so the extra hours
        # never arrived. Clamping here keeps the stored value in step with
        # what the config flow now offers - an entry left at 168 would make
        # the reconfigure form raise on a value no longer in the dropdown.
        data[CONF_HORIZON_HOURS] = min(horizon, MAX_HORIZON_HOURS)
        hass.config_entries.async_update_entry(entry, data=data, version=2)
    if entry.version == 2:
        data = dict(entry.data)
        # 1.6.0 turned the retail checkbox into a choice between the API's
        # estimate and the user's own formula. A ticked box always meant the
        # estimate, and that is what it becomes - nothing about the prices, the
        # entities or the stored plans changes for whoever had it on.
        # The box itself stays until the next reconfigure. Nothing here reads
        # it again, but if 1.6.0 has to be rolled back, 1.5.x still finds it
        # and keeps the retail price on instead of dropping it without a word.
        estimate = data.get(CONF_RETAIL_PRICING, False)
        data.setdefault(
            CONF_RETAIL_SOURCE,
            RETAIL_SOURCE_ESTIMATE if estimate else RETAIL_SOURCE_OFF,
        )
        hass.config_entries.async_update_entry(entry, data=data, version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload one configured market."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove locally saved comparisons when their market is removed."""
    async_clear_notice(hass, entry)
    async_clear_formula_notice(hass, entry)
    await Store(hass, 1, f"{DOMAIN}_{entry.entry_id}_forecast_reference").async_remove()
    await Store(hass, 1, f"{DOMAIN}_{entry.entry_id}_charge_or_wait").async_remove()
