"""Read-only NSE quotes for the local INR paper ledger."""
import math
import os
import re
import time
from collections.abc import Iterable
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas_market_calendars as calendars
from dotenv import dotenv_values
from filelock import FileLock, Timeout
import requests
from requests.exceptions import RequestException

from database import DB, read_market, write_market

ENV_FILE = Path(__file__).with_name(".env")
IST = ZoneInfo("Asia/Kolkata")
DEFAULT_WATCHLIST = "RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK,SBIN,ITC,LT,MARUTI,BHARTIARTL"


class MarketDataError(RuntimeError):
    """Safe to show in the dashboard or a tool error."""


def nse_symbol(symbol: str) -> str:
    ticker = symbol.strip().upper().removeprefix("NSE:")
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]{0,29}", ticker):
        raise ValueError("Expected an NSE equity symbol such as NSE:INFY.")
    return f"NSE:{ticker}"


_watchlist = dotenv_values(ENV_FILE).get("NSE_WATCHLIST") or os.getenv("NSE_WATCHLIST", DEFAULT_WATCHLIST)
WATCHLIST = tuple(dict.fromkeys(nse_symbol(item) for item in _watchlist.split(",")))
if len(WATCHLIST) > 500:
    raise ValueError("NSE_WATCHLIST supports up to 500 symbols.")


@lru_cache(maxsize=2)
def _session(day: date):
    schedule = calendars.get_calendar("NSE").schedule(start_date=day, end_date=day)
    if schedule.empty:
        return None
    return schedule.iloc[0]["market_open"], schedule.iloc[0]["market_close"]


def is_market_open() -> bool:
    now = datetime.now(IST)
    session = _session(now.date())
    return session is not None and session[0] <= now < session[1]


def _fetch_quotes(symbols: list[str]) -> dict[str, float]:
    # Pick up the new daily session without restarting the dashboard or scheduler.
    config = dotenv_values(ENV_FILE)
    token = config.get("ZERODHA_ACCESS_TOKEN") or os.getenv("ZERODHA_ACCESS_TOKEN")
    key = config.get("ZERODHA_API_KEY") or os.getenv("ZERODHA_API_KEY")
    if not key or not token:
        raise MarketDataError("Missing Kite session. Run uv run zerodha_login.py.")
    try:
        response = requests.get(
            "https://api.kite.trade/quote",
            params={"i": symbols},
            headers={"X-Kite-Version": "3", "Authorization": f"token {key}:{token}"},
            timeout=8,
            allow_redirects=False,
        )
        if response.status_code in (401, 403):
            raise MarketDataError("Kite access denied. Check your data plan and run uv run zerodha_login.py.")
        response.raise_for_status()
        payload = response.json()
    except (RequestException, ValueError):
        raise MarketDataError("Kite quotes unavailable. Check connectivity and market data access.") from None
    if (not isinstance(payload, dict) or payload.get("status") != "success"
            or not isinstance(payload.get("data"), dict)):
        raise MarketDataError("Invalid Kite quote response. Skip this trade.")
    quotes = payload["data"]

    prices = {}
    now = datetime.now(IST)
    trading = is_market_open()
    for symbol in symbols:
        quote = quotes.get(symbol)
        if not isinstance(quote, dict):
            continue
        price = quote.get("last_price")
        if type(price) not in (float, int) or not math.isfinite(price) or price <= 0:
            continue
        if trading:
            try:
                timestamp = datetime.strptime(quote["timestamp"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
            except (KeyError, TypeError, ValueError):
                continue
            if not -30 <= (now - timestamp).total_seconds() <= 300:
                continue
        prices[symbol] = float(price)
    return prices


def get_share_prices(symbols: Iterable[str]) -> dict[str, float]:
    """Share one short-lived snapshot across account, market and UI processes."""
    requested = {nse_symbol(symbol) for symbol in symbols}
    if not requested:
        return {}
    # Keep previously held stocks priceable after a watchlist change.
    batch = sorted(requested.union(WATCHLIST))
    if len(batch) > 500:
        batch = sorted(requested)
    if len(batch) > 500:
        raise MarketDataError("Too many instruments for one Kite snapshot.")
    try:
        with FileLock(f"{DB}.quotes.lock", timeout=12):
            snapshot = read_market("NSE")
            if (not snapshot or snapshot["symbols"] != batch
                    or not 0 <= time.time() - snapshot["time"] < 5):
                prices = _fetch_quotes(batch)
                write_market("NSE", {"symbols": batch, "time": time.time(), "prices": prices})
            else:
                prices = snapshot["prices"]
    except Timeout:
        raise MarketDataError("Kite quote refresh timed out. Skip this trade.") from None

    missing = requested.difference(prices)
    if missing:
        raise MarketDataError("Missing or invalid Kite price for " + ", ".join(sorted(missing)))
    return {symbol: prices[symbol] for symbol in requested}


def get_share_price(symbol: str) -> float:
    symbol = nse_symbol(symbol)
    if symbol not in WATCHLIST:
        raise ValueError("Choose a symbol from the NSE paper watchlist.")
    return get_share_prices([symbol])[symbol]


if __name__ == "__main__":
    try:
        print(f"Paper trading • {WATCHLIST[0]} ₹{get_share_price(WATCHLIST[0]):,.2f}")
    except MarketDataError as error:
        raise SystemExit(str(error)) from None
