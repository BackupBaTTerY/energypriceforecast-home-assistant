"""The table of German entity IDs must match what Home Assistant creates."""

from pathlib import Path
import json
import re
import unicodedata

ROOT = Path(__file__).parent.parent
TRANSLATIONS = ROOT / "custom_components/energypriceforecast/translations"

try:
    from homeassistant.util import slugify
except ImportError:  # local runs without Home Assistant (Windows)
    def slugify(text: str) -> str:
        text = unicodedata.normalize("NFKD", text.replace("ß", "ss"))
        text = text.encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _names(language: str) -> dict[tuple[str, str], str]:
    entity = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))["entity"]
    return {
        (platform, key): value["name"]
        for platform in ("sensor", "binary_sensor")
        for key, value in entity[platform].items()
    }


def test_the_german_entity_id_table_lists_every_entity_as_home_assistant_names_it():
    doc = (ROOT / "docs/entities.md").read_text(encoding="utf-8")
    section = doc.split("## Entity IDs on a German instance", 1)[1]
    rows = re.findall(r"^\| (.+?) \| (sensor|binary_sensor) \| `_([a-z0-9_]+)` \| `_([a-z0-9_]+)` \|$",
                      section, re.M)
    english, german = _names("en"), _names("de")
    expected = [
        (english[key], key[0], slugify(english[key]), slugify(german[key]))
        for key in english
    ]
    assert sorted(rows) == sorted(expected)


def test_the_docs_spell_german_ids_as_home_assistant_does():
    # Home Assistant drops the dots of an umlaut (gunstig), it does not spell
    # it out (guenstig); an ID written the second way matches nothing.
    for path in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"`[^`]*_[a-z_]*(guenst|gruen|naechst|veroeff|moegl)[^`]*`", text), path


def test_the_dashboard_view_says_it_is_no_card_and_keeps_its_old_link():
    doc = (ROOT / "docs/dashboard.md").read_text(encoding="utf-8")
    assert '<a id="a-card-that-answers-what-to-do-now-1130"></a>' in doc
    assert "### A dashboard view that answers what to do now *(1.13.0)*" in doc
    assert "Unknown type encountered: sections" in doc
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "#a-card-that-answers" not in readme
    assert readme.count("#a-dashboard-view-that-answers-what-to-do-now-1130") == 2
