"""The downloadable chart and card must match the documented copy-paste examples."""

from pathlib import Path
import re

import yaml

ROOT = Path(__file__).parent.parent


def test_chart_is_valid_and_matches_the_docs():
    example = (ROOT / "examples/price-chart-comparison.yaml").read_text(encoding="utf-8")
    readme = (ROOT / "docs" / "dashboard.md").read_text(encoding="utf-8")
    cards = [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", readme, re.S)]
    card = yaml.safe_load(example)
    assert card in cards
    assert card["all_series_config"]["extend_to"] is False
    assert len(card["series"]) == 3
    assert card["series"][2]["stroke_dash"] == 5
    assert "raw_forecast_reference" in card["series"][2]["data_generator"]


def test_card_is_valid_and_matches_the_docs():
    example = (ROOT / "examples/price-card.yaml").read_text(encoding="utf-8")
    readme = (ROOT / "docs" / "dashboard.md").read_text(encoding="utf-8")
    cards = [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", readme, re.S)]
    card = yaml.safe_load(example)

    assert card in cards
    assert card["type"] == "sections"
    # Price, plan, chart, CO2 and the measured figures - the whole answer on one view.
    assert len(card["sections"]) == 6


def test_the_card_draws_the_comparable_forecast_and_no_fixed_currency():
    example = (ROOT / "examples/price-card.yaml").read_text(encoding="utf-8")
    card = yaml.safe_load(example)
    chart = card["sections"][3]["cards"][1]
    by_name = {entity["name"]: entity for entity in chart["entities"]}
    reference = by_name["Forecast before publication"]

    # The line that is held against the published quality figures.
    assert "final_value" in reference["filters"][0]["fn"]
    assert reference["line"]["dash"] == "dash"
    # Cents only where the market settles in euro; everyone else keeps theirs.
    assert "unit_of_measurement" in example
    assert example.count("u[:3] == 'EUR'") >= 5
    # Every tile says something when a figure is not there yet.
    assert "still learning" in example


def test_the_card_offers_the_longer_horizon_only_to_who_lacks_it():
    example = (ROOT / "examples/price-card.yaml").read_text(encoding="utf-8")
    footer = yaml.safe_load(example)["sections"][-1]["cards"][-1]["content"]

    assert "energypriceforecast.eu/en/private-pro/" in footer
    assert "14 days free" in footer
    # Found by its icon rather than its entity ID, which follows the HA language.
    assert "'mdi:clock-check-outline'" in footer
    # Anyone who already has 120 hours does not see an advert.
    assert "float < 120" in footer


def test_the_card_bands_the_evenings_marked_as_possible_spikes():
    example = (ROOT / "examples/price-card.yaml").read_text(encoding="utf-8")
    chart = yaml.safe_load(example)["sections"][3]["cards"][1]
    spike = {entity["name"]: entity for entity in chart["entities"]}["Price spike possible"]

    # A band on the hidden 0..1 axis, like the cheap hours - never a price.
    assert spike["yaxis"] == "y2"
    assert spike["fill"] == "tozeroy"
    assert "spike_possible === true" in spike["filters"][0]["fn"]
    assert "raw_forecast" in spike["filters"][0]["fn"]
    # The caption owns up to what it is.
    assert "often a false alarm" in example


def test_the_card_charts_with_the_plotly_file_and_keeps_the_apexcharts_one():
    """The charts moved from apexcharts-card to plotly-graph-card in December 2026."""
    plotly = yaml.safe_load((ROOT / "examples/price-chart-plotly.yaml").read_text(encoding="utf-8"))
    apex = yaml.safe_load((ROOT / "examples/price-chart-apexcharts.yaml").read_text(encoding="utf-8"))
    card = yaml.safe_load((ROOT / "examples/price-card.yaml").read_text(encoding="utf-8"))
    chart = dict(card["sections"][3]["cards"][1])
    assert chart.pop("grid_options") == {"columns": "full"}
    # One chart, kept in one place: the card embeds the file as it is.
    assert chart == plotly
    assert apex["type"] == "custom:apexcharts-card"
    # The same series as the apexcharts chart, plus the Now marker.
    names = [entity["name"] for entity in plotly["entities"]]
    assert names == [series["name"] for series in apex["series"]] + ["Now"]


def test_the_plotly_chart_is_valid_yaml_with_the_dashboard_series():
    example = (ROOT / "examples/price-chart-plotly.yaml").read_text(encoding="utf-8")
    chart = yaml.safe_load(example)
    assert chart["type"] == "custom:plotly-graph"
    # YAML 1.1 reads a bare y as true; plotly needs the axis name.
    axes = {entity["yaxis"] for entity in chart["entities"]}
    assert axes == {"y", "y2"}
    assert chart["entities"][-1]["y"] == [0, 1]
    assert chart["layout"]["yaxis2"]["overlaying"] == "y"
    for entity in chart["entities"][:-1]:
        assert entity["filters"][0]["fn"].startswith("({ meta }) =>")


def test_the_docs_paste_the_plotly_chart_and_keep_the_apexcharts_one():
    readme = (ROOT / "docs" / "dashboard.md").read_text(encoding="utf-8")
    cards = [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", readme, re.S)]
    plotly = yaml.safe_load((ROOT / "examples/price-chart-plotly.yaml").read_text(encoding="utf-8"))
    assert plotly in cards
    # The apexcharts-card version of the dashboard chart stays one link away.
    assert "(../examples/price-chart-apexcharts.yaml)" in readme
    assert "(../examples/price-chart-comparison-plotly.yaml)" in readme
    # The recommended card comes first; apexcharts-card is the fallback.
    assert readme.index("custom:plotly-graph") < readme.index("custom:apexcharts-card")


def test_the_three_line_plotly_chart_matches_the_apexcharts_one():
    plotly = yaml.safe_load((ROOT / "examples/price-chart-comparison-plotly.yaml").read_text(encoding="utf-8"))
    apex = yaml.safe_load((ROOT / "examples/price-chart-comparison.yaml").read_text(encoding="utf-8"))
    names = [entity["name"] for entity in plotly["entities"]]
    assert names == [series["name"] for series in apex["series"]] + ["Now"]
    assert [e["entity"] for e in plotly["entities"][:-1]] == ["sensor.CHANGE_ME"] * 3
    assert {entity["yaxis"] for entity in plotly["entities"]} == {"y", "y2"}


def test_the_score_chart_is_plotly_and_draws_the_outlook():
    text = (ROOT / "docs" / "entities.md").read_text(encoding="utf-8")
    blocks = [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", text, re.S)]
    charts = [b for b in blocks if isinstance(b, dict) and b.get("type") == "custom:plotly-graph"]
    assert len(charts) == 1
    chart = charts[0]
    outlook = {entity["name"]: entity for entity in chart["entities"]}["Outlook"]
    assert "score_series" in outlook["filters"][0]["fn"]
    assert chart["layout"]["yaxis"]["range"] == [0, 100]
    assert "apexcharts" not in text


def test_the_dashboard_shows_the_co2_card_as_it_is_published():
    view = yaml.safe_load((ROOT / "examples/price-card.yaml").read_text(encoding="utf-8"))
    single = (ROOT / "examples/co2-bars-24h-plotly.yaml").read_text(encoding="utf-8")
    expected = yaml.safe_load(
        single.replace(
            "sensor.CHANGE_ME", "sensor.energy_price_forecast_eu_de_co2_forecast_series"
        )
    )
    del expected["title"]
    cards = [card for section in view["sections"] for card in section["cards"]]
    assert {**expected, "grid_options": {"columns": "full"}} in cards


def test_the_price_charts_end_where_the_prices_end():
    for name in ("price-chart-plotly", "price-chart-nine-days-plotly"):
        chart = yaml.safe_load((ROOT / f"examples/{name}.yaml").read_text(encoding="utf-8"))
        for field in ("hours_to_show", "time_offset"):
            assert chart[field].startswith("$ex {")
            assert "raw_forecast" in chart[field]
