"""Render and read back the two user-facing summaries of a saved research card."""
from html import escape, unescape
from pathlib import Path
from scripts.quote_clock_counts import clock_notice
from xml.etree import ElementTree as ET


COLUMNS = (
    ("league", "League"), ("event_id", "Event ID"), ("away", "First-listed team"),
    ("home", "Designated home team"), ("start_utc", "Start (UTC)"),
    ("verified_pregame", "Verified pregame"), ("model_favorite", "Model favors"),
    ("simulation_favorite", "Simulation favors"), ("market_favorite", "Market favors"),
    ("spread_forecast", "Spread / handicap forecast"), ("total_forecast", "Total forecast"),
    ("score_comparison", "Winner model and projected score"),
)
FORECAST_FIELDS = {key for key, _ in COLUMNS[6:]}
NOTICE = "Locally validated only until this exact artifact has hosted verification. Research forecasts. Wagering authority OFF. Official units 0.0."
PANEL_HTML = '<p><a href="simulation-view.html">View eight matchup panels, verified score draws where available, and market comparisons</a></p>'
PANEL_MD = '[View eight matchup panels, verified score draws where available, and market comparisons](simulation-view.html)'
SUMMARY = "Winner, spread and total comparisons"
CSS = """body{font:16px/1.5 system-ui,sans-serif;margin:1.5rem;color:#172d35;background:white}
table{border-collapse:collapse;margin:0 0 1.5rem}th,td{padding:.45rem .6rem;text-align:left;
vertical-align:top;border-bottom:1px solid #ccd6d9}th{background:#edf4f5}td{min-width:5rem}"""
LABELS = {
    "winner": "Model-selected outcome", "winner_probability": "Probability of model-selected outcome",
    "simulated_winner_probability": "Simulation probability of model-selected outcome",
    "projected_winner_margin": "Projected margin for model-selected outcome",
}


def _plain(value):
    return " ".join(str(value).split()) if value is not None else "Unavailable"


def visible_values(row):
    if not row.get("league") or not row.get("event_id"):
        raise ValueError("Missing visible-card event identity")
    if not isinstance(row["verified_pregame"], bool):
        raise ValueError("Missing pregame verification flag")
    for key in FORECAST_FIELDS:
        if not isinstance(row[key], str) or not row[key].strip():
            raise ValueError(f"{row['event_id']}: missing visible {key}")
    return tuple(
        ("Yes" if row[key] else "No") if key == "verified_pregame" else _plain(row[key])
        for key, _ in COLUMNS
    )


def _table(title, labels, records):
    headers = "".join(f'<th scope="col">{escape(label)}</th>' for label in labels)
    body = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in records)
    return (f"<table><caption>{escape(title)}</caption><thead><tr>{headers}</tr></thead>"
            f"<tbody>{body}</tbody></table>")


def _md_text(text):
    """A cell is literal visible text. Escape GFM markup before joining with pipes."""
    entities = {ord(char): f"&#{ord(char)};" for char in "\\|`[]*_~"}
    return escape(text, quote=False).translate(entities)


def _md_row(values):
    return "| " + " | ".join(_md_text(cell) for cell in values) + " |"


def write_visible_card(output, day, status, fields, board):
    output = Path(output)
    from scripts.forecast_provenance import check_render_input
    check_render_input(output, day, board)
    heading = f"{day} — {status}"
    labels = [label for _, label in COLUMNS]
    summary_rows = [visible_values(row) for row in board]
    notice = NOTICE + " " + clock_notice(board)
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>',
        f"<title>Research daily card</title><style>{CSS}</style></head><body>",
        f"<h1>{escape(heading)}</h1><p>{escape(notice)}</p>",
        PANEL_HTML if (output / "simulation-view.html").is_file() else "",
        _table(SUMMARY, labels, summary_rows),
    ]
    # Existing native fields remain available beneath the primary comparisons.
    extra = [key for key in fields if key not in {key for key, _ in COLUMNS}]
    if extra:
        keys = ["league", "event_id", *extra]
        detail_labels = [LABELS.get(key, key.replace("_", " ").capitalize()) for key in keys]
        parts.extend(["<details><summary>Native forecast details</summary>",
                      _table("Saved native fields", detail_labels,
                             ([_plain(row.get(key)) for key in keys] for row in board)),
                      "</details>"])
    (output / "board.html").write_text("".join(parts) + "</body></html>\n", encoding="utf-8")
    lines = [f"# {_md_text(heading)}", "", notice, "", "## " + SUMMARY, "",
             _md_row(labels), _md_row("---" for _ in labels), *map(_md_row, summary_rows)]
    if (output / "simulation-view.html").is_file():
        lines.append(PANEL_MD)
    (output / "board-summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _require(check, reason):
    if not check:
        raise ValueError("VISIBLE_CARD: " + reason)


def _html_rows(path, notice):
    # The emitter owns this static HTML dialect. Only its known stylesheet and
    # structural attributes are allowed: hidden CSS or wrappers cannot silently
    # change which of two competing tables a reader sees.
    source = path.read_text(encoding="utf-8")
    if path.with_name("simulation-view.html").is_file():
        _require(source.count(PANEL_HTML) == 1 and (PANEL_HTML + "<table>") in source, "simulation view link")
        source = source.replace(PANEL_HTML, "", 1)
    prefix = "<!DOCTYPE html>"
    _require(source.startswith(prefix) and "<!" not in source[len(prefix):] and "<?" not in source,
             "unexpected HTML declaration")
    try:
        doc = ET.fromstring(source)
    except (ValueError, ET.ParseError) as exc:
        raise ValueError("VISIBLE_CARD: invalid HTML") from exc
    _require(doc.tag == "html" and [el.tag for el in doc] == ["head", "body"], "HTML document")
    head, body = doc
    _require([el.tag for el in head] == ["meta", "title", "style"] and head[2].text == CSS,
             "unexpected stylesheet or head")
    tags = [el.tag for el in body]
    _require(tags in (["h1", "p", "table"], ["h1", "p", "table", "details"]), "missing or obscured summary table")
    attrs = {"html": {"lang": "en"}, "meta": {"charset": "utf-8"}, "th": {"scope": "col"}}
    allowed = {"html", "head", "meta", "title", "style", "body", "h1", "p", "table",
               "caption", "thead", "tr", "th", "tbody", "td", "details", "summary"}
    for el in doc.iter():
        _require(el.tag in allowed and el.attrib == attrs.get(el.tag, {}), "hidden or unexpected HTML element/attribute")
        _require(not (el.tail or "").strip(), "unexpected text outside a cell")
        if len(el):
            _require(not (el.text or "").strip(), "unexpected text before a child element")
    _require(not len(head[0]) and not len(head[1]) and not len(head[2]), "unexpected head content")
    _require(not len(body[0]) and not len(body[1]) and body[1].text == notice, "missing status")
    if len(body) == 4:
        detail = body[3]
        _require([el.tag for el in detail] == ["summary", "table"] and detail[0].text == "Native forecast details"
                 and detail[1].findtext("caption") == "Saved native fields", "unexpected detail section")
    table = body[2]
    _require([el.tag for el in table] == ["caption", "thead", "tbody"] and table[0].text == SUMMARY,
             "missing comparison heading")
    _require([el.tag for el in table[1]] == ["tr"], "wrong visible header row")

    def cells(row, cell_tag):
        _require(row.tag == "tr" and all(el.tag == cell_tag and not len(el) for el in row), "invalid visible row")
        return tuple((el.text or "") for el in row)

    return cells(table[1][0], "th"), [cells(row, "td") for row in table[2]]


def _markdown_rows(path, notice):
    lines = path.read_text(encoding="utf-8").splitlines()
    if path.with_name("simulation-view.html").is_file():
        _require(lines and lines.pop() == PANEL_MD, "simulation view link")
    prefix = ["", notice, "", "## " + SUMMARY, ""]
    _require(len(lines) >= 8 and lines[0].startswith("# ") and
             _md_text(unescape(lines[0][2:])) == lines[0][2:] and lines[1:6] == prefix,
             "missing or obscured Markdown summary")
    _require(lines[7] == _md_row("---" for _ in COLUMNS), "missing Markdown table separator")

    def cells(line):
        _require(line.startswith("| ") and line.endswith(" |"), "missing Markdown table row")
        encoded = line[2:-2].split(" | ")
        values = tuple(unescape(cell) for cell in encoded)
        _require(_md_row(values) == line, "unexpected Markdown markup in a cell")
        return values

    return cells(lines[6]), [cells(line) for line in lines[8:]]


def verify_visible_card(output, expected):
    """Compare both serialized summaries with values derived from native evidence."""
    output = Path(output)
    labels = tuple(label for _, label in COLUMNS)
    wanted = {}
    for row in expected:
        values = visible_values(row)
        key = values[:2]
        _require(key not in wanted, f"duplicate saved event {key}")
        wanted[key] = values
    notice = NOTICE + " " + clock_notice(expected)
    for filename, read_rows in (("board.html", _html_rows), ("board-summary.md", _markdown_rows)):
        headers, rows = read_rows(output / filename, notice)
        _require(headers == labels, f"{filename} comparison headers")
        seen = set()
        for values in rows:
            key = values[:2]
            _require(key in wanted and key not in seen, f"{filename} extra or duplicate event {key}")
            _require(len(values) == len(labels), f"{filename} column count at {key}")
            for label, saved, visible in zip(labels, wanted[key], values):
                _require(saved == visible, f"{filename} {key} {label}: expected {saved!r}, found {visible!r}")
            seen.add(key)
        _require(seen == wanted.keys(), f"{filename} missing events {sorted(wanted.keys() - seen)}")
    return {"html_rows": len(wanted), "markdown_rows": len(wanted)}
