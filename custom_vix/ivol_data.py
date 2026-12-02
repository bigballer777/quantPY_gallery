"""Fetch SPX option chains from iVolatility (end of day), cache them, and shape them for the VIX calculation."""
import io
import time
from pathlib import Path

import pandas as pd
import requests
from dotenv import dotenv_values, find_dotenv

BASE = "https://restapi.ivolatility.com"
CHAIN_PATH = "/equities/eod/stock-opts-by-param"
DATA_DIR = Path(__file__).parent / "data"
SETTLE_HOUR = {"SPX": 9.5, "SPXW": 16.0}  # SPX settles at the 9:30 open, SPXW at the 16:00 close (ET)
SESSION_MINUTES = 405  # one regular session, 9:30 to 16:15
EXPIRY_DAY_MINUTES = 390  # 9:30 to the 16:00 SPXW settlement


def api_key() -> str:
    """The iVolatility key from the .env file at the repo root."""
    return dotenv_values(find_dotenv())["IVOL_API_KEY"]


def get_json(url: str, key: str, **params):
    """GET a JSON reply. The error text leaves out the URL, so the key never shows."""
    r = requests.get(url, params={"apiKey": key, **params}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"iVolatility HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def download_side(symbol: str, trade_date: str, cp: str, dte_from: int, dte_to: int, key: str) -> pd.DataFrame:
    """One side of the chain (calls or puts): status call, info call, then the csv.gz file."""
    reply = get_json(BASE + CHAIN_PATH, key, symbol=symbol, tradeDate=trade_date, dteFrom=dte_from,
                     dteTo=dte_to, moneynessFrom=-100, moneynessTo=100, cp=cp)
    if reply["status"]["recordsFound"] == 0:
        raise ValueError(f"iVolatility has no {cp} rows for {symbol} on {trade_date} (market closed?)")
    if reply["data"]:  # up to 500 rows come back inline
        return pd.DataFrame(reply["data"])
    for _ in range(20):  # larger results are prepared as a file, which can take a moment
        file = get_json(reply["status"]["urlForDetails"], key)[0]["data"][0]
        if "urlForDownload" in file:
            raw = requests.get(file["urlForDownload"], params={"apiKey": key}, timeout=120).content
            return pd.read_csv(io.BytesIO(raw), compression="gzip")
        time.sleep(2)
    raise TimeoutError("iVolatility file was not ready after 40 seconds")


def fetch_chain(symbol: str, trade_date: str, dte_from: int = 20, dte_to: int = 50) -> pd.DataFrame:
    """Raw calls and puts for one trade date. Read from data/ if already pulled."""
    path = DATA_DIR / f"{symbol}_{trade_date}_{dte_from}-{dte_to}.csv.gz"
    if path.exists():
        return pd.read_csv(path)
    key = api_key()
    sides = [download_side(symbol, trade_date, cp, dte_from, dte_to, key) for cp in ("C", "P")]
    chain = pd.concat(sides, ignore_index=True)
    DATA_DIR.mkdir(exist_ok=True)
    chain.to_csv(path, index=False)
    return chain


def clean_chain(raw: pd.DataFrame) -> pd.DataFrame:
    """Rename the columns we use, add the option root (SPX, SPXW, ...) and parse the expiry date."""
    chain = raw.rename(columns={"expiration_date": "expiry", "price_strike": "strike",
                                "call_put": "cp", "Bid": "bid", "Ask": "ask"})
    chain["root"] = chain["option_symbol"].str.extract(r"^([A-Z]+)", expand=False)
    chain["expiry"] = pd.to_datetime(chain["expiry"])
    return chain[["expiry", "root", "strike", "cp", "bid", "ask"]]


def pick_candidates(chain: pd.DataFrame, last_day: str, skip: tuple = (), end_of_week_only: bool = True) -> pd.DataFrame:
    """Cboe's universe: SPX plus the last SPXW expiry of each week, minus SPXW sharing a date with an SPX.

    `last_day` is the last calendar day the pull covers, so a week cut short by the pull is not trusted.
    `skip` lists expiry dates to leave out by hand, for a case the documented rule does not explain.
    `end_of_week_only=False` keeps every SPXW expiry, the daily ones too, for horizons much shorter than 30 days.
    """
    spx = chain[chain["root"] == "SPX"]
    weekly = chain[chain["root"] == "SPXW"]
    week = weekly["expiry"].dt.to_period("W")
    week_over = week.dt.end_time.dt.normalize() <= pd.Timestamp(last_day)
    end_of_week = weekly["expiry"] == weekly.groupby(week)["expiry"].transform("max")
    if not end_of_week_only:
        end_of_week, week_over = True, True
    keep = end_of_week & week_over & ~weekly["expiry"].isin(spx["expiry"]) & ~weekly["expiry"].isin(pd.to_datetime(list(skip)))
    return pd.concat([spx, weekly[keep]])


def pick_equity_candidates(chain: pd.DataFrame, expiries: str = "all") -> pd.DataFrame:
    """Stock and ETF options: every expiry, only Fridays, or only the standard monthly (third Friday) ones."""
    friday = chain["expiry"].dt.weekday == 4
    keep = {"all": chain["expiry"].notna(), "fridays": friday, "monthly": friday & chain["expiry"].dt.day.between(15, 21)}
    return chain[keep[expiries]]


def add_minutes(chain: pd.DataFrame, snapshot: str) -> pd.DataFrame:
    """Minutes from the snapshot to each expiry's settlement (SPX 9:30, everything else 16:00); drops the root column."""
    settle = chain["expiry"] + pd.to_timedelta(chain["root"].map(SETTLE_HOUR).fillna(16.0), unit="h")
    minutes = ((settle - pd.Timestamp(snapshot)).dt.total_seconds() // 60).astype(int)
    return chain.assign(minutes=minutes).drop(columns="root")


def add_business_minutes(chain: pd.DataFrame, trade_date: str, early_close_minutes: dict = None) -> pd.DataFrame:
    """SPXW expiries after the trade date, with regular-session minutes from that day's close to settlement.

    The expiry day counts 390 minutes, each full trading day before it counts 405. Weekends and holidays count
    nothing. The SPXW expiry dates in the chain stand in for the trading days.
    `early_close_minutes` maps an early-close expiry date to its session length, for example {"2026-11-27": 210}.
    """
    early = {pd.Timestamp(day): minutes for day, minutes in (early_close_minutes or {}).items()}
    chain = chain[(chain["root"] == "SPXW") & (chain["expiry"] > pd.Timestamp(trade_date))]
    trading_days = {day: i for i, day in enumerate(sorted(chain["expiry"].unique()))}
    expiry_day = chain["expiry"].map(lambda day: early.get(day, EXPIRY_DAY_MINUTES))
    minutes = chain["expiry"].map(trading_days) * SESSION_MINUTES + expiry_day
    return chain.assign(minutes=minutes).drop(columns="root")

