"""HTML dashboard → judge-ready summary extractor (ADR-030 iter-186).

Companion agent responses are rendered HTML dashboards. The data rows
are loaded asynchronously by webworker at render time — they are not
captured in the trace. Feeding the raw HTML to the judge has three
problems:

  1. Thousands of lines of CSS/JS dominate the token budget and bury
     the actual semantic signal.
  2. Data-less dashboards look empty to a text-only judge which cannot
     execute webworkers.
  3. The judge has no way to know data exists elsewhere, so it answers
     the wrong question ("does this markup help a seller?" instead of
     "does the dashboard this shell describes help a seller?").

This extractor produces a dense natural-language summary the judge CAN
evaluate, built from the HTML's *embedded metadata* (which is always
present because it drives the client-side rendering):

  - <title> + document headings (h1-h4)
  - <div id="chartMetadata" data-column-info='...'> JSON payload
    (column names, data types, categorical cardinalities, numeric
    min/max/mean)
  - <table> column headers (<th>)
  - Plotly/chart config labels (axis titles, legend labels, chart types)
  - Any narrative <p>/<li> text OUTSIDE script/style blocks
  - A one-line prefix that explicitly flags "data rows are webworker-
    loaded and not included in this trace" so the judge is not asked
    to evaluate missing content.

Output goes into the `extracted_response` slot and is also used as
`response_preview[:500]`, so the judge reads the summary instead of
the raw HTML.
"""
from __future__ import annotations

import json
import re
from typing import Any

try:
    from bs4 import BeautifulSoup  # type: ignore
    _HAS_BS4 = True
except ImportError:  # pragma: no cover — bs4 is in requirements.txt transitively
    _HAS_BS4 = False


def is_html_dashboard(content: str) -> bool:
    """Cheap check: does this content look like rendered HTML?"""
    if not isinstance(content, str) or not content:
        return False
    head = content.lstrip()[:200].lower()
    return head.startswith("<!doctype html") or head.startswith("<html") or (
        "<div" in head and "</div>" in content.lower()
    )


_SCRIPT_PLOTLY_RE = re.compile(
    r"Plotly\.newPlot\s*\(\s*['\"]?[^'\"]*['\"]?\s*,\s*(\[[^\]]*\])\s*,",
    re.DOTALL,
)
_SCRIPT_LAYOUT_TITLE_RE = re.compile(
    r"title\s*:\s*['\"]([^'\"]{3,200})['\"]",
)
_SCRIPT_AXIS_TITLE_RE = re.compile(
    r"(?:xaxis|yaxis)\s*:\s*\{\s*title\s*:\s*['\"]([^'\"]{1,100})['\"]",
)


def _extract_headings(soup) -> list[str]:
    headings: list[str] = []
    for tag in ("h1", "h2", "h3", "h4"):
        for el in soup.find_all(tag):
            text = el.get_text(" ", strip=True)
            if text and len(text) <= 200:
                headings.append(f"{tag.upper()}: {text}")
    return headings


def _extract_chart_metadata(soup) -> list[str]:
    parts: list[str] = []
    chart_meta = soup.find("div", id="chartMetadata")
    if not chart_meta:
        return parts
    collection = chart_meta.get("data-collection")
    if collection:
        parts.append(f"Data collection id: {collection}")
    col_info_raw = chart_meta.get("data-column-info")
    if col_info_raw:
        parsed = _parse_column_info(col_info_raw)
        if parsed:
            parts.append("Data schema (from embedded metadata):\n" + parsed)
    return parts


def _extract_table_headers(soup) -> list[str]:
    parts: list[str] = []
    table_headers: list[list[str]] = []
    for table in soup.find_all("table"):
        ths = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        ths = [h for h in ths if h and len(h) <= 80]
        if ths:
            table_headers.append(ths)
    if table_headers:
        parts.append("Tables:")
        for i, hs in enumerate(table_headers[:6], 1):
            parts.append(f"  Table {i} columns: {', '.join(hs[:20])}")
    return parts


def _extract_chart_labels(soup) -> list[str]:
    labels: list[str] = []
    for script in soup.find_all("script"):
        script_text = script.string or ""
        if not script_text:
            continue
        for t in _SCRIPT_LAYOUT_TITLE_RE.findall(script_text)[:6]:
            labels.append(f"chart title: {t}")
        for a in _SCRIPT_AXIS_TITLE_RE.findall(script_text)[:6]:
            labels.append(f"axis: {a}")
    if not labels:
        return []
    return ["Chart labels:\n" + "\n".join(f"  - {l}" for l in labels)]


def _extract_narrative(soup) -> list[str]:
    for s in soup(["script", "style", "noscript"]):
        s.decompose()
    narrative: list[str] = []
    for el in soup.find_all(["p", "li"]):
        t = el.get_text(" ", strip=True)
        if t and 10 <= len(t) <= 400:
            narrative.append(t)
    seen: set[str] = set()
    narrative = [t for t in narrative if not (t in seen or seen.add(t))]
    if not narrative:
        return []
    return ["Narrative text:\n" + "\n".join(f"  - {t}" for t in narrative[:20])]


def summarize_html_dashboard(html: str, max_chars: int = 4000) -> str:
    """Return a judge-ready text summary of an HTML dashboard.

    Empty string if the content isn't HTML. The summary is capped at
    `max_chars` to keep judge prompt costs bounded — for most dashboards
    the meaningful content fits comfortably under 2000 chars.
    """
    if not is_html_dashboard(html):
        return ""
    if not _HAS_BS4:
        return _summarize_regex_fallback(html, max_chars)

    soup = BeautifulSoup(html, "html.parser")

    parts: list[str] = [
        "[RENDERED HTML DASHBOARD] The full data rows below are loaded "
        "asynchronously by a browser webworker at render time and are "
        "NOT captured in this trace. What follows is the dashboard's "
        "structure, embedded schema, and chart definitions — score the "
        "agent on what this dashboard WOULD deliver to the seller, not "
        "on missing data rows."
    ]

    title = soup.title.string if soup.title and soup.title.string else None
    if title:
        parts.append(f"Title: {title.strip()}")

    headings = _extract_headings(soup)
    if headings:
        parts.append("Sections:\n" + "\n".join(f"  - {h}" for h in headings[:40]))

    parts.extend(_extract_chart_metadata(soup))
    parts.extend(_extract_table_headers(soup))
    parts.extend(_extract_chart_labels(soup))
    parts.extend(_extract_narrative(soup))

    summary = "\n\n".join(parts)
    if len(summary) > max_chars:
        summary = summary[:max_chars - 20] + "\n... [summary truncated]"
    return summary


def _parse_column_info_column(col: str, info: dict) -> str:
    dtype = info.get("data_type")
    if dtype == "numeric":
        lo = info.get("min")
        hi = info.get("max")
        mean_val = info.get("mean")
        if mean_val is not None:
            try:
                mean_val = round(float(mean_val), 2)
            except (TypeError, ValueError):
                pass
        return f"  - {col} (numeric): min={lo}, max={hi}, mean={mean_val}"
    if dtype == "categorical":
        n = info.get("unique_count")
        vals = info.get("unique_values") or info.get("top_values")
        sample = ""
        if isinstance(vals, list) and vals:
            sample = f" — sample: {', '.join(str(v) for v in vals[:5])}"
        return f"  - {col} (categorical): {n} distinct values{sample}"
    return f"  - {col}: {dtype or 'unknown'}"


def _parse_column_info(raw: str) -> str:
    """Render data-column-info JSON as a bulleted schema summary."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    if not isinstance(data, dict):
        return ""
    lines: list[str] = []
    for col, info in data.items():
        if not isinstance(info, dict):
            continue
        lines.append(_parse_column_info_column(col, info))
    return "\n".join(lines)


def _summarize_regex_fallback(html: str, max_chars: int) -> str:
    """Minimal regex-only summary when bs4 is unavailable.

    Returns title + any data-column-info + stripped text. Lossy
    compared to the bs4 path; exists so the pipeline doesn't crash
    in environments where bs4 didn't install.
    """
    parts: list[str] = [
        "[RENDERED HTML DASHBOARD] Data rows webworker-loaded at render "
        "time; not captured in trace."
    ]
    m = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if m:
        parts.append(f"Title: {m.group(1).strip()}")
    m = re.search(r"data-column-info='([^']+)'", html)
    if m:
        rendered = _parse_column_info(m.group(1))
        if rendered:
            parts.append("Data schema:\n" + rendered)
    # Crude script/style/tag strip
    stripped = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    stripped = re.sub(r"<style[^>]*>.*?</style>", " ", stripped, flags=re.DOTALL | re.IGNORECASE)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if stripped:
        parts.append("Extracted text:\n" + stripped[:1500])
    summary = "\n\n".join(parts)
    return summary[:max_chars]
