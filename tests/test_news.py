"""The news sensor and its feed (1.24.0)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import mock_restore_cache

from custom_components.energypriceforecast.news import (
    MAX_STATE_LENGTH,
    NEWS_HISTORY,
    NEWS_URL,
    NewsError,
    async_fetch_feed,
    attributes_of,
    feed_language,
    parse_feed,
    state_of,
)

from .test_sensor import _setup_entry

DOMAIN = "energypriceforecast"
ENTITY_ID = "sensor.energy_price_forecast_eu_de_news"
FETCH = "custom_components.energypriceforecast.sensor.async_fetch_feed"


def _item(n: int, **extra) -> dict:
    return {
        "id": f"note-{n}",
        "date": f"2026-12-{n:02d}",
        "tag": "DE",
        "title": f"Note {n}",
        "summary": f"Summary {n}",
        "details": [f"Detail {n}"],
        "url": "https://energypriceforecast.eu/?lang=en&tab=updates",
        "url_label": None,
        "language": "en",
        **extra,
    }


def _feed(*numbers: int) -> dict:
    return {
        "schema": 1,
        "language": "en",
        "source": "https://energypriceforecast.eu/?lang=en&tab=updates",
        "items": [_item(n) for n in numbers],
    }


@pytest.mark.parametrize(
    ("ha_language", "expected"),
    [
        ("de", "de"),
        ("en-GB", "en"),
        ("pt-BR", "pt"),
        ("nb", "nb"),
        ("no", "nb"),
        ("nn", "nb"),
        ("zh-Hans", "en"),
        (None, "en"),
    ],
)
def test_feed_language_follows_home_assistant(ha_language, expected) -> None:
    assert feed_language(ha_language) == expected


def test_parse_feed_sorts_newest_first_and_skips_half_empty_notes() -> None:
    payload = _feed(3, 9, 5)
    payload["items"].append({"id": "no-title", "date": "2026-12-31"})
    payload["items"].append("not an object")
    feed = parse_feed(payload)
    assert [item["id"] for item in feed.items] == ["note-9", "note-5", "note-3"]
    assert state_of(feed) == "Note 9"


def test_parse_feed_rejects_an_unknown_schema() -> None:
    with pytest.raises(NewsError, match="schema"):
        parse_feed({**_feed(1), "schema": 2})
    with pytest.raises(NewsError):
        parse_feed(["not", "a", "feed"])


def test_state_is_cut_to_what_home_assistant_accepts() -> None:
    feed = parse_feed({**_feed(), "items": [_item(1, title="x" * 400)]})
    state = state_of(feed)
    assert len(state) == MAX_STATE_LENGTH
    assert state.endswith("…")


def test_attributes_carry_the_newest_note_and_a_short_history() -> None:
    feed = parse_feed(_feed(*range(1, 11)))
    attributes = attributes_of(feed)
    assert attributes["news_id"] == "note-10"
    assert attributes["summary"] == "Summary 10"
    assert attributes["details"] == ["Detail 10"]
    assert [item["id"] for item in attributes["items"]] == [
        f"note-{n}" for n in range(10, 10 - NEWS_HISTORY, -1)
    ]


async def test_fetch_sends_the_etag_and_reads_not_modified(hass, aioclient_mock) -> None:
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    url = NEWS_URL.format(language="de")
    aioclient_mock.get(url, json=_feed(1), headers={"ETag": '"abc"'})
    payload, etag = await async_fetch_feed(async_get_clientsession(hass), "de")
    assert payload["items"][0]["id"] == "note-1"
    assert etag == '"abc"'

    aioclient_mock.clear_requests()
    aioclient_mock.get(url, status=304)
    payload, etag = await async_fetch_feed(async_get_clientsession(hass), "de", '"abc"')
    assert payload is None
    assert etag == '"abc"'
    assert aioclient_mock.mock_calls[0][3]["If-None-Match"] == '"abc"'

    aioclient_mock.clear_requests()
    aioclient_mock.get(url, status=500)
    with pytest.raises(NewsError, match="500"):
        await async_fetch_feed(async_get_clientsession(hass), "de")


async def test_news_sensor_is_off_until_turned_on(hass) -> None:
    fetch = AsyncMock(return_value=(_feed(1), None))
    with patch(FETCH, new=fetch):
        entry = await _setup_entry(hass)
        await hass.async_block_till_done(wait_background_tasks=True)

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_news")
    assert entity_id is not None
    assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None
    fetch.assert_not_called()


def _enable_news(hass):
    def _register(entry) -> None:
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry.entry_id}_news",
            config_entry=entry,
            suggested_object_id="energy_price_forecast_eu_de_news",
        )

    return _register


async def test_news_sensor_shows_the_newest_note_in_the_instance_language(hass) -> None:
    hass.config.language = "de"
    fetch = AsyncMock(return_value=(_feed(4, 7), '"v1"'))
    with patch(FETCH, new=fetch):
        await _setup_entry(hass, before_setup=_enable_news(hass))
        await hass.async_block_till_done(wait_background_tasks=True)

    assert fetch.await_args.args[1] == "de"
    state = hass.states.get(ENTITY_ID)
    assert state.state == "Note 7"
    assert state.attributes["news_id"] == "note-7"
    assert state.attributes["url"].startswith("https://energypriceforecast.eu/")
    assert [item["id"] for item in state.attributes["items"]] == ["note-7", "note-4"]


async def test_news_sensor_keeps_its_note_when_the_feed_fails(hass) -> None:
    fetch = AsyncMock(return_value=(_feed(2), '"v1"'))
    with patch(FETCH, new=fetch):
        await _setup_entry(hass, before_setup=_enable_news(hass))
        await hass.async_block_till_done(wait_background_tasks=True)
        sensor = hass.data["sensor"].get_entity(ENTITY_ID)
        assert sensor is not None
        fetch.side_effect = NewsError("HTTP 503")
        await sensor.async_refresh_news()
        assert hass.states.get(ENTITY_ID).state == "Note 2"

        # Not modified: the same note, and the ETag goes back with the request.
        fetch.side_effect = None
        fetch.return_value = (None, '"v1"')
        await sensor.async_refresh_news()
        assert fetch.await_args.args[2] == '"v1"'
        assert hass.states.get(ENTITY_ID).state == "Note 2"


async def test_news_sensor_restores_the_last_note_after_a_restart(hass) -> None:
    mock_restore_cache(
        hass,
        [State(ENTITY_ID, "Old note", {"news_id": "note-old", "title": "Old note"})],
    )
    fetch = AsyncMock(side_effect=NewsError("offline"))
    with patch(FETCH, new=fetch):
        await _setup_entry(hass, before_setup=_enable_news(hass))
        await hass.async_block_till_done(wait_background_tasks=True)

    state = hass.states.get(ENTITY_ID)
    assert state.state == "Old note"
    assert state.attributes["news_id"] == "note-old"
