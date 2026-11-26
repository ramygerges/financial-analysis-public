"""
Record the public demo's frozen prices (app/demo_prices.py) from Yahoo.

Every chart a page of the demo asks for: the portfolio's real stocks, the
S&P 500 in both its forms, and the exchange rates between US dollars and the
currencies the demo's stocks and made-up companies trade in. Run it with
network access and PUBLIC_DEMO off, then commit app/demo_prices.json.gz:

    .venv/bin/python scripts/record_demo_prices.py

Run it again to move the demo's prices forward, or after adding a stock to the
demo's portfolio. A page asking for a symbol that isn't recorded logs
"Not in the public demo's price snapshot", which names what to add here.
"""

import asyncio
import gzip
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import demo_data, demo_prices
from app.config import get_settings
from app.services.benchmark import SP500_PRICE, SP500_TOTAL_RETURN
from app.services.yahoo_client import YahooClient

USD = "USD"
# Currencies a visitor's own lot might be in, on top of the demo's.
EXTRA_CURRENCIES = {"GBP", "CHF", "CAD"}


async def record() -> dict:
    stocks = sorted({lot.ticker for lot in demo_data.PORTFOLIO})
    charts: dict[str, dict] = {}
    async with YahooClient() as client:
        for symbol in [*stocks, SP500_PRICE, SP500_TOTAL_RETURN]:
            charts[symbol] = demo_prices.trim(await client._chart(symbol, events="div|split"))

        currencies = {profile.currency for profile in demo_data.PROFILES} | EXTRA_CURRENCIES
        currencies |= {chart["meta"].get("currency") for chart in charts.values()}
        for currency in sorted(c for c in currencies if c and c != USD):
            for pair in (f"{currency}{USD}=X", f"{USD}{currency}=X"):
                charts[pair] = demo_prices.trim(await client._chart(pair))
    return {"recorded": date.today().isoformat(), "charts": charts}


def main() -> None:
    if get_settings().public_demo:
        raise SystemExit("Turn PUBLIC_DEMO off to record: with it on, the Yahoo client reads the snapshot it would write.")
    snapshot = asyncio.run(record())
    with gzip.open(demo_prices.SNAPSHOT, "wt", encoding="utf-8") as file:
        json.dump(snapshot, file, separators=(",", ":"))
    size = demo_prices.SNAPSHOT.stat().st_size
    print(f"Recorded {len(snapshot['charts'])} charts on {snapshot['recorded']} into {demo_prices.SNAPSHOT.name} ({size / 1024:.0f} KB).")


if __name__ == "__main__":
    main()
