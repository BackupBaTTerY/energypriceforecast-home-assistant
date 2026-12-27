"""Key-parity checks between strings.json and every translations/*.json.

A missing key falls back to the English default at runtime, which is easy
to miss when adding a new config-flow field or entity without updating
every language file. This test only touches JSON files, not
homeassistant, so it does not need the pytest-homeassistant-custom-component
plugin.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

COMPONENT_DIR = Path(__file__).parent.parent / "custom_components" / "energypriceforecast"
TRANSLATIONS_DIR = COMPONENT_DIR / "translations"

# These sections are required to match exactly: they drive the config-flow
# UI and entity names, so a missing key is a visible bug. data_description
# is included too - it was once excluded as "supplementary", which is how
# the reconfigure step silently shipped with no help text at all while the
# user step had it for every field.
REQUIRED_SECTIONS = (
    ("config", "step", "user", "data"),
    ("config", "step", "user", "data_description"),
    ("config", "step", "reconfigure", "data"),
    ("config", "step", "reconfigure", "data_description"),
    ("config", "error"),
    ("config", "abort"),
    # The dropdown's option labels: without them the choice reads "formula".
    ("selector", "retail_source", "options"),
    ("selector", "forecast_model", "options"),
    ("selector", "horizon_hours", "options"),
    ("selector", "tou_source", "options"),
    ("selector", "tou_weekend", "options"),
    # The retail steps: a missing label would show the raw key.
    ("config", "step", "retail_postal", "data"),
    ("config", "step", "retail_formula", "data"),
    ("config", "step", "retail_formula", "data_description"),
    # The net form and the "valid from" page of 1.25.0.
    ("config", "step", "retail_net", "data"),
    ("config", "step", "retail_net", "data_description"),
    ("config", "step", "retail_change", "data"),
    ("config", "step", "retail_change", "data_description"),
    ("selector", "retail_formula_note", "options"),
    # The network tariff steps of 1.7.0: a missing label shows the raw key.
    ("config", "step", "tariff_prefill", "data"),
    ("config", "step", "tariff_windows", "data"),
    ("config", "step", "tariff_windows", "data_description"),
    ("config", "step", "tariff_rates", "data"),
    ("config", "step", "tariff_rates", "data_description"),
    ("config", "step", "tariff_lookup", "data"),
    ("entity", "sensor"),
    ("entity", "binary_sensor"),
    # The Repairs notice of 1.23.0: without it the notice has no words.
    ("issues", "late_prices"),
    # The yearly formula check of 1.24.1, with its confirm step.
    ("issues", "formula_check"),
    ("issues", "formula_check_net"),
)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _get(data: dict, path: tuple[str, ...]) -> dict:
    for part in path:
        data = data[part]
    return data


def _translation_files() -> list[Path]:
    return sorted(TRANSLATIONS_DIR.glob("*.json"))


def test_at_least_one_translation_file_exists() -> None:
    assert _translation_files()


def test_every_translation_file_is_valid_json() -> None:
    for path in _translation_files():
        _load(path)  # raises if invalid


def test_translations_have_every_required_key_from_strings_json() -> None:
    strings = _load(COMPONENT_DIR / "strings.json")

    for translation_path in _translation_files():
        translation = _load(translation_path)
        for section in REQUIRED_SECTIONS:
            expected_keys = set(_get(strings, section).keys())
            actual_keys = set(_get(translation, section).keys())
            missing = expected_keys - actual_keys
            assert not missing, (
                f"{translation_path.name} is missing keys {sorted(missing)} "
                f"under {'.'.join(section)}"
            )


# Fields whose meaning is not self-evident from the label alone: the
# block/plan settings interact with each other (N must fit inside X) and
# have non-obvious behaviour (plans lock in, no partial plans). Shipping
# either config-flow step without help text for these leaves users
# guessing, which is what happened once already - see REQUIRED_SECTIONS.
FIELDS_NEEDING_HELP_TEXT = (
    "cheapest_hours_count",
    "cheapest_hours_window_hours",
    "cheapest_hours_start_hour",
    "weekend_hours_count",
)


def test_window_fields_show_how_to_write_several_windows() -> None:
    """The format stands at the field, not only in the text above the form."""
    example = re.compile(r"\d\d:\d\d-\d\d:\d\d, \d\d:\d\d-\d\d:\d\d")
    for path in [COMPONENT_DIR / "strings.json", *_translation_files()]:
        step = _get(_load(path), ("config", "step", "tariff_windows"))
        for field in ("tou_low_windows", "tou_peak_windows"):
            assert example.search(step["data_description"][field]), (
                f"{path.name}: {field} shows no example with two windows"
            )
        # The source of prefilled values follows the text only when there is one.
        assert step["description"].endswith(".{prefill}"), path.name


def test_plan_settings_are_explained_in_both_config_steps() -> None:
    for path in [COMPONENT_DIR / "strings.json", *_translation_files()]:
        data = _load(path)
        for step in ("user", "reconfigure"):
            descriptions = _get(data, ("config", "step", step, "data_description"))
            for field in FIELDS_NEEDING_HELP_TEXT:
                assert descriptions.get(field), (
                    f"{path.name}: no help text for {field} in the {step} step"
                )


def test_translations_do_not_have_unknown_extra_keys() -> None:
    """Catch typos: a key that exists nowhere in strings.json is dead weight."""
    strings = _load(COMPONENT_DIR / "strings.json")

    for translation_path in _translation_files():
        translation = _load(translation_path)
        for section in REQUIRED_SECTIONS:
            expected_keys = set(_get(strings, section).keys())
            actual_keys = set(_get(translation, section).keys())
            extra = actual_keys - expected_keys
            assert not extra, (
                f"{translation_path.name} has keys {sorted(extra)} under "
                f"{'.'.join(section)} that do not exist in strings.json"
            )
