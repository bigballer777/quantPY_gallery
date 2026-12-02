"""Cboe's published VIX closes, used only to check our result."""
import io

import pandas as pd
import requests

URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{name}_History.csv"


def fetch_index_history(name: str = "VIX") -> pd.Series:
    """Daily published closes of a Cboe index (VIX, VIX1D, VIX9D, ...), indexed by date."""
    r = requests.get(URL.format(name=name), timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"Cboe {name} history: HTTP {r.status_code}")
    history = pd.read_csv(io.StringIO(r.text))
    history.columns = [c.strip().upper() for c in history.columns]
    history["DATE"] = pd.to_datetime(history["DATE"])
    return history.set_index("DATE")["CLOSE"]


def fetch_vix_history() -> pd.Series:
    """Daily published VIX closes, indexed by date."""
    return fetch_index_history("VIX")
