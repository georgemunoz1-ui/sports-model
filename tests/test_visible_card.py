"""Readback regressions use saved-source expectations and independently edited output bytes."""
import json
from xml.etree import ElementTree as ET
import pytest

from scripts.visible_card import verify_visible_card, write_visible_card


def saved_rows():
    return [
        {"league": "cfb", "event_id": "football-1", "away": "Toledo", "home": "Buffalo",
         "start_utc": "2026-12-05T17:00:00Z", "verified_pregame": False,
         "model_favorite": "Toledo 55.1%", "simulation_favorite": "Toledo 55.1%",
         "market_favorite": "Toledo 72.2%", "spread_forecast": "Buffalo +7.5 · 63.8%",
         "total_forecast": "Over 48.5 · 57.4%", "score_comparison": "Agreement", "winner_probability": .551},
        {"league": "mls", "event_id": "soccer-1", "away": "A & B | Youth", "home": "<Club> [R]",
         "start_utc": "2026-12-05T18:00:00Z", "verified_pregame": True,
         "model_favorite": "Draw 40.0%", "simulation_favorite": "<Club> [R] 38.0%",
         "market_favorite": "Market unavailable", "spread_forecast": "Line unavailable",
         "total_forecast": "Under 2.5 · 54.2%", "score_comparison": "Score estimate unavailable", "winner_probability": .40},
    ]


def admit_display(path, day, rows):
    from scripts import forecast_provenance as provenance
    producer = provenance.execution()
    stages = {}
    for row in rows:
        stage = stages.setdefault(row["league"], {"fixtures": [], "sources": {}})
        source = provenance.source("https://fixture.invalid/scoreboard", day + "T08:00Z",
                                   "a" * 64, day + "T09:00Z")
        source_id = provenance.fingerprint(source)
        stage["sources"][source_id] = source
        stage["fixtures"].append({"event_id": row["event_id"], "source_ids": [source_id],
                                  "availability_observations": []})
    receipt = provenance.publication(day, producer, stages, rows)
    (path / "provenance.json").write_text(json.dumps(receipt))


def render(tmp_path):
    data = saved_rows()
    admit_display(tmp_path, "2026-12-05", data)
    write_visible_card(tmp_path, "2026-12-05", "RESEARCH", list(data[0]), data)
    return data


def test_serialized_card_coverage_and_escaping(tmp_path):
    rows = render(tmp_path)
    assert verify_visible_card(tmp_path, rows) == {"html_rows": 2, "markdown_rows": 2}
    assert "&lt;Club&gt; [R] 38.0%" in (tmp_path / "board.html").read_text()
    assert "A &amp; B &#124; Youth" in (tmp_path / "board-summary.md").read_text()
    page = ET.parse(tmp_path / "board.html")
    headers = [node.text for node in page.findall("./body/table/thead/tr/th")]
    soccer = [node.text for node in page.findall("./body/table/tbody/tr")[1]]
    by_heading = dict(zip(headers, soccer, strict=True))
    assert by_heading["Model favors"] == "Draw 40.0%"
    assert by_heading["Simulation favors"] == "<Club> [R] 38.0%"
    assert by_heading["Market favors"] == "Market unavailable"
    assert by_heading["Spread / handicap forecast"] == "Line unavailable"
    assert by_heading["Total forecast"] == "Under 2.5 · 54.2%"


@pytest.mark.parametrize("name,before,after", [
    ("board.html", "Buffalo +7.5 · 63.8%", "Toledo -7.5 · 63.8%"),
    ("board.html", "Over 48.5 · 57.4%", "Under 48.5 · 57.4%"),
    ("board.html", "Buffalo +7.5 · 63.8%", "Buffalo +7.5 · 36.2%"),
    ("board.html", "Toledo 55.1%", "Buffalo 44.9%"),
    ("board.html", "&lt;Club&gt; [R] 38.0%", "Draw 38.0%"),
    ("board.html", "Toledo 72.2%", "Toledo 55.1%"),
    ("board.html", "Simulation favors", "Home wins"),
    ("board.html", "<table>", '<table hidden="hidden">'),
    ("board.html", "<td>Buffalo +7.5", '<td style="display:none">Buffalo +7.5'),
    ("board.html", "<body>", '<body aria-hidden="true">'),
    ("board.html", "<style>", "<style>table{display:none}"),
    ("board.html", "<table>", "<details><table>"),
    ("board.html", "<td>football-1</td>", "<td>soccer-1</td>"),
    ("board-summary.md", "Buffalo +7.5 · 63.8%", "Toledo -7.5 · 63.8%"),
    ("board-summary.md", "Under 2.5 · 54.2%", "Under 3.5 · 54.2%"),
    ("board-summary.md", "Toledo 55.1%", "55.1%"),
    ("board-summary.md", "Market favors", "Market"),
    ("board-summary.md", "## Winner", "<!-- ## Winner"),
    ("board-summary.md", "football-1", "soccer-1"),
])
def test_visible_mutation_fails(tmp_path, name, before, after):
    rows = render(tmp_path)
    path = tmp_path / name
    original = path.read_text()
    assert before in original
    path.write_text(original.replace(before, after, 1))
    with pytest.raises(ValueError):
        verify_visible_card(tmp_path, rows)


@pytest.mark.parametrize("action", ["remove-summary", "remove-row", "duplicate-row"])
@pytest.mark.parametrize("name", ["board.html", "board-summary.md"])
def test_visible_coverage_mutation_fails(tmp_path, action, name):
    rows = render(tmp_path)
    path = tmp_path / name
    original = path.read_text()
    if name.endswith("md"):
        start = original.index("| League") if action == "remove-summary" else original.index("| cfb")
        stop = len(original) if action == "remove-summary" else original.index("\n", start) + 1
    else:
        start = original.index("<table>") if action == "remove-summary" else original.index("<tr><td>")
        end = "</table>" if action == "remove-summary" else "</tr>"
        stop = original.index(end, start) + len(end)
    fragment = original[start:stop]
    path.write_text(original[:start] + (fragment * 2 if action == "duplicate-row" else "") + original[stop:])
    with pytest.raises(ValueError):
        verify_visible_card(tmp_path, rows)


def test_empty_board_still_requires_visible_headers(tmp_path):
    admit_display(tmp_path, "2026-12-05", [])
    write_visible_card(tmp_path, "2026-12-05", "EMPTY", [], [])
    assert verify_visible_card(tmp_path, [])["html_rows"] == 0


def test_no_unnamed_or_blank_source_favorites(tmp_path):
    rows = saved_rows()
    rows[0]["market_favorite"] = " "
    admit_display(tmp_path, "2026-12-05", rows)
    with pytest.raises(ValueError, match="market_favorite"):
        write_visible_card(tmp_path, "2026-12-05", "RESEARCH", [], rows)
