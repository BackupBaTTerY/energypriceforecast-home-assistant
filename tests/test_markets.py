"""Every market the dialog offers must be usable end to end.

Only constants and the zone database are read, so this runs without the
pytest-homeassistant-custom-component plugin.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from custom_components.energypriceforecast.const import (
    DEFAULT_TIME_ZONE,
    FORECAST_ONLY_MARKETS,
    MARKETS,
    MARKET_TIME_ZONES,
    NEW_MODEL_ONLY_MARKETS,
)

# Added in 1.8.0, after the API started serving them.
NEW_IN_1_8 = ("BG", "ES", "GR", "PT", "RO", "SK")


@pytest.mark.parametrize("market", NEW_IN_1_8)
def test_the_markets_added_in_1_8_are_offered(market) -> None:
    assert market in MARKETS


# Added in 1.22.0, after the API opened them on 20 November 2026.
NEW_IN_1_22 = ("HR", "HU", "SI")


@pytest.mark.parametrize("market", NEW_IN_1_22)
def test_the_markets_added_in_1_22_are_offered(market) -> None:
    assert market in MARKETS


def test_croatia_gets_only_the_forecast_hungary_and_slovenia_real_prices() -> None:
    """Hungary and Slovenia come with licensed exchange prices, Croatia not.

    Only the wording of the own-price-source dialog depends on it, but that
    wording tells a Croatian user the source is the only way to real prices.
    """
    assert "HR" in FORECAST_ONLY_MARKETS
    assert "HU" not in FORECAST_ONLY_MARKETS
    assert "SI" not in FORECAST_ONLY_MARKETS


def test_the_41_zones_and_the_four_that_need_the_new_model() -> None:
    """Added in 1.25.0; the API passes on no exchange prices for them."""
    assert len(MARKETS) == 41
    assert NEW_MODEL_ONLY_MARKETS == {"EE", "LV", "LT", "IE"}
    assert NEW_MODEL_ONLY_MARKETS <= set(MARKETS)
    assert NEW_MODEL_ONLY_MARKETS <= FORECAST_ONLY_MARKETS


def test_every_market_has_its_own_clock() -> None:
    """A tariff window is stated in the market's local time.

    Without an entry a market falls back to Central European Time, which is
    an hour wrong for Portugal and an hour wrong the other way for Finland,
    Greece, Bulgaria and Romania - and nothing would say so.
    """
    missing = sorted(set(MARKETS) - set(MARKET_TIME_ZONES))

    assert not missing, f"no time zone for {missing}"


def test_no_time_zone_for_a_market_that_does_not_exist() -> None:
    assert not sorted(set(MARKET_TIME_ZONES) - set(MARKETS))


@pytest.mark.parametrize("zone", sorted({*MARKET_TIME_ZONES.values(), DEFAULT_TIME_ZONE}))
def test_every_zone_is_a_real_one(zone) -> None:
    try:
        ZoneInfo(zone)
    except ZoneInfoNotFoundError as err:  # pragma: no cover - only on a broken tzdata
        pytest.fail(f"{zone}: {err}")


@pytest.mark.parametrize(
    ("market", "zone"),
    [
        # The four that are not on Central European Time, as the API reports
        # them - these are the ones a wrong default would silently shift.
        ("PT", "Europe/Lisbon"),
        ("GR", "Europe/Athens"),
        ("BG", "Europe/Sofia"),
        ("RO", "Europe/Bucharest"),
        ("FI", "Europe/Helsinki"),
        ("ES", "Europe/Madrid"),
        ("SK", "Europe/Bratislava"),
        ("HR", "Europe/Zagreb"),
        ("HU", "Europe/Budapest"),
        ("SI", "Europe/Ljubljana"),
        ("EE", "Europe/Tallinn"),
        ("LV", "Europe/Riga"),
        ("LT", "Europe/Vilnius"),
        ("IE", "Europe/Dublin"),
    ],
)
def test_the_zones_that_are_easy_to_get_wrong(market, zone) -> None:
    assert MARKET_TIME_ZONES[market] == zone
