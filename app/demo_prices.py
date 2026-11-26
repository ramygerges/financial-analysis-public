"""
Real stocks' prices for the public demo, frozen.

The demo's portfolio is real stocks (app/demo_data.py's PORTFOLIO), measured
against the S&P 500 and carried between currencies at Yahoo's exchange rates.
At a public URL those prices come from here rather than from Yahoo:
`scripts/record_demo_prices.py` asks Yahoo once for every chart the demo shows
and keeps them in `demo_prices.json.gz`, and while PUBLIC_DEMO is on the Yahoo
client answers from that file instead of the network (`YahooClient._get`).

Why frozen rather than live: a visitor's page view never becomes a request to
Yahoo on their behalf, the demo keeps working from cloud servers Yahoo turns
away, and every visitor sees the same returns. The cost is that the real
stocks' prices stop at the day they were recorded, which the banner says.

A chart is kept as Yahoo sent it, less what nothing here reads (open, high,
low and volume): its `meta`, the day stamps, the closes, and the dividend and
split events. A symbol not recorded is one Yahoo "doesn't have", which every
page already handles.
"""

import gzip
import json
from datetime import date
from functools import lru_cache
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("demo_prices.json.gz")


@lru_cache
def _snapshot() -> dict:
    try:
        with gzip.open(SNAPSHOT, "rt", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return {"recorded": None, "charts": {}}


def recorded_on() -> str | None:
    """The day the snapshot was taken, as YYYY-MM-DD, or None without one."""
    return _snapshot().get("recorded")


def recorded_label() -> str | None:
    """The day the snapshot was taken, as the banner says it: 24 November 2026."""
    recorded = recorded_on()
    if not recorded:
        return None
    day = date.fromisoformat(recorded)
    return f"{day.day} {day:%B %Y}"


def chart(symbol: str) -> dict | None:
    """Yahoo's chart answer for `symbol` as recorded - {"chart": {"result": [...]}} - or None."""
    result = _snapshot()["charts"].get(symbol.strip().upper())
    return None if result is None else {"chart": {"result": [result], "error": None}}


def trim(result: dict) -> dict:
    """One chart result as the snapshot keeps it: what app/services/yahoo_client.py reads, and no more."""
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0] or {}
    # Six significant figures: Yahoo's closes are floats like 46.38999938964844,
    # and the noise is most of the file. Significant figures, not decimals, so
    # a yen rate of 0.006412 keeps its precision.
    closes = [None if close is None else float(f"{close:.6g}") for close in quote.get("close") or []]
    return {
        "meta": result.get("meta") or {},
        "timestamp": result.get("timestamp") or [],
        "indicators": {"quote": [{"close": closes}]},
        "events": result.get("events") or {},
    }
