"""Fix flows for the notices under Settings > Repairs."""
from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant

from .formula_check import ISSUE_TRANSLATION_KEY, FormulaCheckRepairFlow


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, Any] | None,
) -> RepairsFlow:
    """The yearly formula check is the only notice that can be fixed here."""
    if issue_id.startswith(f"{ISSUE_TRANSLATION_KEY}_"):
        return FormulaCheckRepairFlow((data or {}).get("entry_id"))
    return ConfirmRepairFlow()
