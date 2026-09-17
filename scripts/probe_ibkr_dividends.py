#!/usr/bin/env python
"""
Does IBKR's generic tick 456 actually give us anything for THIS portfolio?

A throwaway diagnostic, deliberately outside app/ - nothing in the application
imports it and nothing depends on `ib_async` being installed. It exists to
answer three questions that cannot be answered by reading documentation, before
anyone writes an integration or buys a market-data subscription:

  1. Does tick 456 return a projected 12-month dividend for the Korean, Hong
     Kong and Japanese holdings - the ones where the trailing figure is worst -
     or only for the US ones?

  2. Does it work on DELAYED data? IBKR gives delayed quotes free for many
     exchanges. If the dividend tick flows on delayed data, no subscription is
     needed and the whole question is moot. If it needs live data, three
     international bundles are the price of admission. This is the single most
     valuable thing the probe can tell us.

  3. Does IBKR have a forecast for these particular names at all? A blank
     projected figure with a populated trailing one means its estimate is no
     better than the one we already compute from Yahoo.

The field layout is NOT in question - IBKR documents it, and `ib_async` parses
it into `Dividends(past12Months, next12Months, nextDate, nextAmount)`, which
matches the documented order exactly:

    "0.83,0.92,20130219,0.23"
     |    |    |        `- next single dividend amount
     |    |    `---------- next dividend date
     |    `--------------- sum of dividends for the NEXT 12 months  <- the point
     `-------------------- sum of dividends for the past 12 months

    https://www.interactivebrokers.com/docs/tws-api/doc/market-data-live/
        available-tick-types/ib-dividends

That same page carries the one trap this probe has to work around: "To receive
dividend information it is sometimes necessary to DIRECT-ROUTE rather than
smart-route market data requests." A SMART-routed request returning nothing
therefore proves nothing, so every symbol is tried both ways before it is
recorded as unavailable.

Usage:

    .venv/bin/pip install ib_async        # or: pip install -e '.[ibkr]'

Then start TWS or IB Gateway - signed in with your ORDINARY brokerage
credentials, there is no separate API account - and under
Configure > API > Settings:

    [x] Enable ActiveX and Socket Clients
    [x] Read-Only API                     <- recommended, see below

    .venv/bin/python scripts/probe_ibkr_dividends.py

Sign in with the LIVE account rather than paper. A paper account will connect
happily, but does not necessarily carry the live market-data subscriptions, so a
blank result there would say nothing about what the real account can see - which
is the entire question. Note also that IBKR allows one session per username, so
starting Gateway will sign you out of TWS or the mobile app.

This script only reads: it requests contract details and market data, places no
orders, and writes nothing to the database. Read-Only API is still worth
enabling - it makes that a property of the connection rather than a promise
about the code, which is the right way round when the account is a live one.
"""

import argparse
import asyncio
import sys
from dataclasses import dataclass

try:
    from ib_async import IB, Contract
except ImportError:  # pragma: no cover - the whole point is that this is optional
    sys.exit(
        "ib_async is not installed. This probe is optional and deliberately not a\n"
        "dependency of the app:\n\n"
        "    .venv/bin/pip install ib_async\n"
    )


# TWS and Gateway, live and paper. Tried in order; the first that accepts a
# connection wins, and the probe reports which it used.
DEFAULT_PORTS = [
    (7496, "TWS live"),
    (7497, "TWS paper"),
    (4001, "Gateway live"),
    (4002, "Gateway paper"),
]

# Yahoo's exchange suffix -> what IBKR wants. These are the codes this probe
# TRIES FIRST; when one fails to resolve, it falls back to a bare
# symbol+currency lookup and prints whatever IBKR matched instead - so a wrong
# guess here shows up as a correction in the output rather than as a dead end.
EXCHANGE_BY_SUFFIX = {
    "KQ": ("KSE", "KRW"),    # KOSDAQ - IBKR routes Korean equities via KSE
    "KS": ("KSE", "KRW"),    # KOSPI
    "HK": ("SEHK", "HKD"),
    "T": ("TSEJ", "JPY"),    # Tokyo
}

# Market data modes worth testing, in the order that answers question 2 fastest.
MARKET_DATA_MODES = [(3, "delayed"), (1, "live")]

IB_DIVIDENDS_TICK = "456"


@dataclass
class Probe:
    ticker: str          # as the portfolio stores it, e.g. "054950.KQ"
    symbol: str          # as IBKR wants it, e.g. "054950"
    exchange: str
    currency: str


def to_probe(ticker: str) -> Probe:
    ticker = ticker.strip().upper()
    if "." in ticker:
        symbol, suffix = ticker.rsplit(".", 1)
        exchange, currency = EXCHANGE_BY_SUFFIX.get(suffix, ("SMART", "USD"))
        return Probe(ticker, symbol, exchange, currency)
    # No suffix: a US listing. SMART lets IBKR pick the venue.
    return Probe(ticker, ticker, "SMART", "USD")


def held_tickers() -> list[str]:
    """
    The portfolio's own tickers, so the probe covers exactly the exchanges that
    matter. Falls back to nothing rather than inventing a list - a probe against
    symbols you do not hold would answer the wrong question.
    """
    try:
        from app.db.engine import get_engine
        from app.db.repositories import portfolio as repo

        with get_engine().connect() as conn:
            return repo.held_tickers(conn)
    except Exception as exc:
        print(f"  (could not read holdings from the database: {exc})")
        return []


async def resolve(ib: IB, probe: Probe) -> tuple[Contract | None, str]:
    """
    Turn a portfolio ticker into an IBKR contract.

    Tries the mapped exchange first, then a bare symbol+currency lookup. The
    second attempt is what makes a wrong exchange code in EXCHANGE_BY_SUFFIX a
    printed correction rather than a false negative.
    """
    attempts = [
        Contract(secType="STK", symbol=probe.symbol, exchange=probe.exchange, currency=probe.currency),
        Contract(secType="STK", symbol=probe.symbol, currency=probe.currency),
    ]
    for index, contract in enumerate(attempts):
        try:
            details = await ib.reqContractDetailsAsync(contract)
        except Exception as exc:
            return None, f"lookup failed: {exc}"
        if details:
            found = details[0].contract
            note = "" if index == 0 else f" (matched via bare lookup on {found.exchange})"
            if found.exchange != probe.exchange and index == 0:
                note = f" (IBKR says {found.exchange}, we guessed {probe.exchange})"
            return found, note
    return None, "no contract found"


def routes_for(contract: Contract) -> list[tuple[Contract, str]]:
    """
    The ways to ask for this contract's market data, best first.

    IBKR's own documentation says direct-routing is SOMETIMES required for the
    dividend tick, without saying when - so a SMART-routed blank is not evidence
    of anything. Both are tried, and the probe reports which one produced the
    answer.
    """
    routes = [(contract, contract.exchange or "?")]
    direct = contract.primaryExchange or ""
    if contract.exchange == "SMART" and direct:
        alternative = Contract(
            secType=contract.secType,
            conId=contract.conId,
            symbol=contract.symbol,
            exchange=direct,
            currency=contract.currency,
        )
        routes.append((alternative, f"{direct} (direct)"))
    return routes


async def _await_tick(ib: IB, contract: Contract, seconds: float):
    """The tick arrives well after the price ticks, so poll rather than sleep."""
    ticker = ib.reqMktData(contract, IB_DIVIDENDS_TICK, snapshot=False, regulatorySnapshot=False)
    try:
        deadline = asyncio.get_running_loop().time() + seconds
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.25)
            if getattr(ticker, "dividends", None):
                return ticker.dividends
        return None
    finally:
        ib.cancelMktData(contract)


async def dividends_for(ib: IB, contract: Contract, seconds: float) -> tuple[object | None, str]:
    """Try each route in turn; the first that answers wins."""
    for routed, label in routes_for(contract):
        dividends = await _await_tick(ib, routed, seconds)
        if dividends:
            return dividends, label
    return None, ""


async def run(host: str, port: int | None, client_id: int, seconds: float) -> int:
    ib = IB()

    # Every IBKR error, kept so a "no data" result can say WHY - code 354 is an
    # absent subscription, 200 an unresolvable contract, and the difference is
    # the whole point of running this.
    errors: list[str] = []
    ib.errorEvent += lambda reqId, code, msg, *_: (
        errors.append(f"[{code}] {msg}") if code not in (2104, 2106, 2107, 2158, 2119) else None
    )

    candidates = [(port, "specified")] if port else DEFAULT_PORTS
    for candidate, label in candidates:
        try:
            await ib.connectAsync(host, candidate, clientId=client_id, timeout=6)
            print(f"Connected to {host}:{candidate} ({label})\n")
            break
        except Exception:
            continue
    else:
        print(
            "Could not connect to TWS or IB Gateway on any of "
            f"{', '.join(str(p) for p, _ in candidates)}.\n\n"
            "Start TWS or IB Gateway, log in, and enable:\n"
            "  Configure > API > Settings > 'Enable ActiveX and Socket Clients'\n"
            "Check the port there matches one of the above."
        )
        return 1

    try:
        tickers = held_tickers()
        if not tickers:
            print("No holdings found - nothing to probe.")
            return 1
        probes = [to_probe(t) for t in tickers]
        print(f"Probing {len(probes)} holding(s): {', '.join(p.ticker for p in probes)}\n")

        # Resolve once; contract details do not depend on the data mode.
        resolved: dict[str, tuple[Contract | None, str]] = {}
        print("CONTRACT RESOLUTION")
        for probe in probes:
            contract, note = await resolve(ib, probe)
            resolved[probe.ticker] = (contract, note)
            if contract:
                print(f"  {probe.ticker:12} -> {contract.symbol} on {contract.exchange} "
                      f"({contract.currency}), conId={contract.conId}{note}")
            else:
                print(f"  {probe.ticker:12} -> UNRESOLVED: {note}")
        print()

        for mode, mode_name in MARKET_DATA_MODES:
            ib.reqMarketDataType(mode)
            print(f"TICK 456 WITH {mode_name.upper()} DATA (reqMarketDataType={mode})")
            print(f"  {'ticker':12} {'trailing 12m':>14} {'PROJECTED 12m':>15} {'next date':>11} {'next amt':>10}   raw")
            for probe in probes:
                contract, _ = resolved[probe.ticker]
                if contract is None:
                    print(f"  {probe.ticker:12} {'-':>14} {'-':>15} {'-':>11} {'-':>10}   (unresolved)")
                    continue
                before = len(errors)
                dividends, route = await dividends_for(ib, contract, seconds)
                if dividends is None:
                    reason = errors[before] if len(errors) > before else "no tick within the timeout"
                    print(f"  {probe.ticker:12} {'-':>14} {'-':>15} {'-':>11} {'-':>10}   {reason}")
                    continue
                fmt = lambda v: f"{v:,.4f}" if isinstance(v, (int, float)) else str(v or "-")
                print(
                    f"  {probe.ticker:12} {fmt(dividends.past12Months):>14} "
                    f"{fmt(dividends.next12Months):>15} {str(dividends.nextDate or '-'):>11} "
                    f"{fmt(dividends.nextAmount):>10}   via {route}"
                )
            print()

        if errors:
            print("IBKR MESSAGES (deduplicated)")
            for message in dict.fromkeys(errors):
                print(f"  {message}")
            print()

        print("HOW TO READ THIS")
        print("  A PROJECTED 12m figure on DELAYED data  -> no subscription needed; build it.")
        print("  Projected only on LIVE data             -> needs the paid bundle for that exchange.")
        print("  '[354] Requested market data is not subscribed' -> that exchange is not covered.")
        print("  Blank projected but a trailing figure   -> IBKR has no forecast for that name;")
        print("                                             it would be no better than what we have.")
        print("  'via <EXCHANGE> (direct)'               -> that symbol needs direct routing, which")
        print("                                             a real integration would have to do too.")
        return 0
    finally:
        ib.disconnect()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None, help="Default: try 7496, 7497, 4001, 4002.")
    parser.add_argument("--client-id", type=int, default=987, help="Any id not already in use by TWS.")
    parser.add_argument("--seconds", type=float, default=8.0, help="How long to wait for each tick.")
    args = parser.parse_args()
    return asyncio.run(run(args.host, args.port, args.client_id, args.seconds))


if __name__ == "__main__":
    raise SystemExit(main())
