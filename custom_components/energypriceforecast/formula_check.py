"""A Repairs notice each new year to check the own formula (1.24.1).

The own formula is *day-ahead price x factor + surcharge*, and the surcharge
holds what the integration cannot know: grid fees, levies, energy tax and the
supplier's markup. Those usually change on 1 January. The formula does not
follow them, so from the first day of a new year the retail price can be
wrong without anything showing it.

So the entry remembers the local year in which its formula was last saved.
From 1 January of a later year a notice under *Settings > Repairs* asks to
check the two numbers. It can be fixed in place: confirming that they still
hold stores the new year, and changing them under *Reconfigure* does the
same. Either way the notice stays away until the next 1 January.

Entries saved before 1.24.1 have no year. They count as checked in 2026, the
year the formula was in use without one, so their first notice comes on
1 January 2027 - the change this release exists for.
"""
from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    CONF_MARKET,
    CONF_RETAIL_FACTOR,
    CONF_RETAIL_FORMULA_YEAR,
    CONF_RETAIL_SOURCE,
    CONF_RETAIL_SURCHARGE,
    DEFAULT_RETAIL_FACTOR,
    DEFAULT_RETAIL_SURCHARGE,
    DOMAIN,
    RETAIL_SOURCE_FORMULA,
)

ISSUE_TRANSLATION_KEY = "formula_check"
# Formulas saved before 1.24.1 were set up in 2026 at the latest.
UNTRACKED_FORMULA_YEAR = 2026
LEARN_MORE_URL = (
    "https://github.com/BackupBaTTerY/energypriceforecast-home-assistant"
    "/blob/main/docs/tariffs.md#check-the-formula-every-new-year-1241"
)


def issue_id(entry_id: str) -> str:
    """One notice per configured market: each has a formula of its own."""
    return f"{ISSUE_TRANSLATION_KEY}_{entry_id}"


def checked_year(data: dict[str, Any]) -> int:
    """The year the formula was last saved or confirmed."""
    value = data.get(CONF_RETAIL_FORMULA_YEAR)
    try:
        return int(value)
    except (TypeError, ValueError):
        return UNTRACKED_FORMULA_YEAR


def notice_wanted(data: dict[str, Any], year: int) -> bool:
    """Whether the formula is in use and was last checked before this year."""
    return (
        data.get(CONF_RETAIL_SOURCE) == RETAIL_SOURCE_FORMULA
        and checked_year(data) < year
    )


def placeholders(data: dict[str, Any], year: int) -> dict[str, str]:
    factor = data.get(CONF_RETAIL_FACTOR, DEFAULT_RETAIL_FACTOR)
    surcharge = data.get(CONF_RETAIL_SURCHARGE, DEFAULT_RETAIL_SURCHARGE)
    return {
        "market": str(data.get(CONF_MARKET, "")),
        # As typed: a rounded surcharge would not match the user's own note.
        "factor": f"{float(factor):.10g}",
        "surcharge": f"{float(surcharge):.10g}",
        "year": str(year),
    }


@callback
def async_update_notice(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise or clear the notice for one entry, by the local date."""
    year = dt_util.now().year
    if notice_wanted(dict(entry.data), year):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id(entry.entry_id),
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_TRANSLATION_KEY,
            translation_placeholders=placeholders(dict(entry.data), year),
            learn_more_url=LEARN_MORE_URL,
            data={"entry_id": entry.entry_id},
        )
    else:
        async_clear_notice(hass, entry)


@callback
def async_clear_notice(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry.entry_id))


class FormulaCheckRepairFlow(RepairsFlow):
    """Confirm that factor and surcharge still hold for this year."""

    def __init__(self, entry_id: str | None) -> None:
        self._entry_id = entry_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = (
            self.hass.config_entries.async_get_entry(self._entry_id)
            if self._entry_id
            else None
        )
        if entry is None:
            # Removed while the notice was open: nothing left to confirm.
            return self.async_abort(reason="entry_removed")
        year = dt_util.now().year
        if user_input is not None:
            # Saving the data reloads the entry. The notice is cleared here
            # as well, not left to the Repairs dialog that ran this flow.
            self.hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_RETAIL_FORMULA_YEAR: year}
            )
            async_clear_notice(self.hass, entry)
            return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=placeholders(dict(entry.data), year),
        )
