"""The news feed of Energy Price Forecast EU (1.24.0).

The website publishes its update notes - new models, new markets, outages -
as one small JSON file per language: ``/updates/<language>.json``. The
news sensor reads the file in the language of the Home Assistant instance
every few hours and shows the newest message.

This module only knows the file format and how to fetch it; it does not
import Home Assistant, so its rules can be tested on their own.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from aiohttp import ClientError, ClientTimeout

from .const import VERSION

if TYPE_CHECKING:
    from aiohttp import ClientSession

_LOGGER = logging.getLogger(__name__)

NEWS_URL = "https://energypriceforecast.eu/updates/{language}.json"
NEWS_LANGUAGES = frozenset(
    {"de", "nl", "fr", "en", "da", "nb", "cs", "sv", "fi", "pl", "es", "pt", "el", "bg", "it"}
)
# The site sends the file with a ten-minute cache. Every three hours keeps a
# notice about an outage reasonably fresh at a few kilobytes a day.
NEWS_INTERVAL = timedelta(hours=3)
NEWS_TIMEOUT = ClientTimeout(total=20)
NEWS_SCHEMA = 1
# How many earlier messages the sensor carries in its ``items`` attribute.
NEWS_HISTORY = 5
# Home Assistant refuses a state longer than this.
MAX_STATE_LENGTH = 255


class NewsError(Exception):
    """The feed could not be read."""


@dataclass(frozen=True)
class NewsFeed:
    """A validated feed: ``items`` are newest first."""

    language: str
    source: str | None
    items: tuple[dict[str, Any], ...]

    @property
    def latest(self) -> dict[str, Any] | None:
        return self.items[0] if self.items else None


def feed_language(ha_language: str | None) -> str:
    """The feed language for Home Assistant's own (``de``, ``pt-BR``, ``nn``)."""
    base = str(ha_language or "").replace("_", "-").split("-", 1)[0].lower()
    if base in ("no", "nn"):
        base = "nb"
    return base if base in NEWS_LANGUAGES else "en"


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_feed(payload: Any) -> NewsFeed:
    """Check the feed and keep the fields the sensor shows.

    A message without an id, a date or a title is skipped rather than
    shown half empty. A schema this version does not know is an error: the
    sensor keeps what it had instead of guessing at a new format.
    """
    if not isinstance(payload, dict):
        raise NewsError("feed is not a JSON object")
    if payload.get("schema") != NEWS_SCHEMA:
        raise NewsError(f"unsupported feed schema {payload.get('schema')!r}")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raise NewsError("feed has no item list")
    items = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        news_id, date, title = _text(raw.get("id")), _text(raw.get("date")), _text(raw.get("title"))
        if not (news_id and date and title):
            continue
        details = raw.get("details")
        items.append(
            {
                "id": news_id,
                "date": date,
                "title": title,
                "tag": _text(raw.get("tag")),
                "summary": _text(raw.get("summary")),
                "details": [d for d in details if _text(d)] if isinstance(details, list) else [],
                "url": _text(raw.get("url")),
                "url_label": _text(raw.get("url_label")),
                "language": _text(raw.get("language")),
            }
        )
    items.sort(key=lambda item: item["date"], reverse=True)
    return NewsFeed(
        language=_text(payload.get("language")) or "en",
        source=_text(payload.get("source")),
        items=tuple(items),
    )


def state_of(feed: NewsFeed) -> str | None:
    """The sensor state: the newest title, cut to what Home Assistant allows."""
    latest = feed.latest
    if latest is None:
        return None
    title = latest["title"]
    return title if len(title) <= MAX_STATE_LENGTH else title[: MAX_STATE_LENGTH - 1] + "…"


def attributes_of(feed: NewsFeed) -> dict[str, Any]:
    """The newest message in full, plus a short list of the ones before it."""
    latest = feed.latest
    if latest is None:
        return {"news_id": None, "source": feed.source}
    return {
        "news_id": latest["id"],
        "date": latest["date"],
        "tag": latest["tag"],
        "title": latest["title"],
        "summary": latest["summary"],
        "details": latest["details"],
        "url": latest["url"],
        "url_label": latest["url_label"],
        "language": latest["language"] or feed.language,
        "source": feed.source,
        "items": [
            {
                "id": item["id"],
                "date": item["date"],
                "title": item["title"],
                "summary": item["summary"],
                "url": item["url"],
            }
            for item in feed.items[:NEWS_HISTORY]
        ],
    }


async def async_fetch_feed(
    session: ClientSession, language: str, etag: str | None = None
) -> tuple[Any | None, str | None]:
    """Fetch the feed. Returns ``(None, etag)`` when it has not changed."""
    headers = {"User-Agent": f"energypriceforecast-home-assistant/{VERSION}"}
    if etag:
        headers["If-None-Match"] = etag
    url = NEWS_URL.format(language=language)
    try:
        async with session.get(url, headers=headers, timeout=NEWS_TIMEOUT) as response:
            if response.status == 304:
                return None, etag
            if response.status != 200:
                raise NewsError(f"HTTP {response.status} for {url}")
            payload = await response.json(content_type=None)
            return payload, response.headers.get("ETag")
    except (ClientError, TimeoutError, ValueError) as err:
        raise NewsError(f"{type(err).__name__}: {err}") from err
