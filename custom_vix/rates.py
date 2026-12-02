"""Risk-free rate from the U.S. Treasury yield curve (via FRED), following Cboe's bounded cubic spline."""
import numpy as np
import pandas as pd
import requests
from dotenv import dotenv_values, find_dotenv
from scipy.interpolate import CubicSpline

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
CMT_DAYS = {"1 Mo": 30, "2 Mo": 60, "3 Mo": 91, "6 Mo": 182, "1 Yr": 365, "2 Yr": 730,
            "3 Yr": 1095, "5 Yr": 1825, "7 Yr": 2555, "10 Yr": 3650, "20 Yr": 7300, "30 Yr": 10950}
# FRED has no 2-month series; Cboe's spline just skips missing maturities.
FRED_SERIES = {"1 Mo": "DGS1MO", "3 Mo": "DGS3MO", "6 Mo": "DGS6MO", "1 Yr": "DGS1",
               "2 Yr": "DGS2", "3 Yr": "DGS3", "5 Yr": "DGS5", "7 Yr": "DGS7", "10 Yr": "DGS10",
               "20 Yr": "DGS20", "30 Yr": "DGS30"}


def api_key() -> str:
    """The FRED key from the .env file at the repo root."""
    return dotenv_values(find_dotenv())["FRED_API_KEY"]


def fetch_series(series_id: str, start: str, end: str, api_key: str) -> pd.Series:
    """One FRED series as a float Series indexed by date; missing days become NaN."""
    params = {"series_id": series_id, "api_key": api_key, "file_type": "json",
              "observation_start": start, "observation_end": end}
    r = requests.get(FRED_URL, params=params, timeout=60)
    if r.status_code != 200:  # not raise_for_status: its message would print the URL, and the key with it
        raise RuntimeError(f"FRED {series_id}: HTTP {r.status_code}")
    obs = r.json()["observations"]
    values = [float(o["value"]) if o["value"] != "." else np.nan for o in obs]
    return pd.Series(values, index=pd.to_datetime([o["date"] for o in obs]))


def fetch_curves(start: str, end: str, api_key: str) -> pd.DataFrame:
    """Daily Treasury yields in percent: dates down, maturities across."""
    return pd.DataFrame({label: fetch_series(sid, start, end, api_key) for label, sid in FRED_SERIES.items()})


def last_curve_before(curves: pd.DataFrame, trade_date: str) -> pd.Series:
    """Yields of the last business day before the trade date, which is what Cboe uses."""
    before = curves[curves.index < pd.Timestamp(trade_date)].dropna(how="all")
    if before.empty:
        raise ValueError("no Treasury curve before the trade date")
    return before.iloc[-1]


def bey_bounds(t: np.ndarray, y: np.ndarray, days: float) -> tuple[float, float]:
    """Lower and upper limit for the yield at `days`: neighbours inside the curve, lines before it."""
    if days > t[-1]:
        return y[-1], y[-1]
    if days >= t[0]:
        i = min(np.searchsorted(t, days, side="right") - 1, len(t) - 2)
        return min(y[i], y[i + 1]), max(y[i], y[i + 1])
    up = [j for j in range(1, len(t)) if y[j] >= y[0]]
    down = [j for j in range(1, len(t)) if y[j] <= y[0]]
    slope_lo = (y[up[0]] - y[0]) / (t[up[0]] - t[0]) if up else 0.0
    slope_hi = (y[down[0]] - y[0]) / (t[down[0]] - t[0]) if down else 0.0
    return y[0] + slope_lo * (days - t[0]), y[0] + slope_hi * (days - t[0])


def cmt_rate(yields: pd.Series, days: float) -> float:
    """Continuously compounded rate for `days`: natural cubic spline, bounded, BEY to APY to ln."""
    y = yields.dropna()
    t = np.array([CMT_DAYS[m] for m in y.index], dtype=float)
    y = y.to_numpy(dtype=float)
    bey = CubicSpline(t, y, bc_type="natural")(days)
    lower, upper = bey_bounds(t, y, days)
    bey = np.clip(bey, lower, upper) / 100
    apy = (1 + bey / 2) ** 2 - 1
    return float(np.log(1 + apy))
