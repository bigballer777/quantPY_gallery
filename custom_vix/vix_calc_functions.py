"""Constant-maturity implied volatility (30 days by default) from an option chain, following the Cboe VIX methodology.

The chain is a DataFrame with columns: expiry, minutes, strike, cp ("C" or "P"), bid, ask.
`minutes` is the time from the snapshot to that expiry's settlement (same value on every row of an expiry).
"""
import numpy as np
import pandas as pd

MIN_PER_YEAR = 525_600
MIN_30D = 43_200


def pick_terms(minutes: pd.Series, target_minutes: int = MIN_30D) -> tuple:
    """Near term: the latest expiry within the target. Next term: the first expiry after it."""
    minutes = minutes[minutes > 0]  # an expiry with no time left cannot be used
    near = minutes[minutes <= target_minutes]
    nxt = minutes[minutes > target_minutes]
    if near.empty or nxt.empty:
        raise ValueError(f"need one expiry within {target_minutes} minutes and one beyond")
    return near.idxmax(), nxt.idxmin()


def forward(quotes: pd.DataFrame, rate: float, t: float) -> float:
    """Forward price from put-call parity, at the strike where |call - put| is smallest."""
    valid = quotes[quotes["bid"] <= quotes["ask"]]
    by_strike = valid.pivot(index="strike", columns="cp", values="mid").dropna()
    if by_strike.empty:
        raise ValueError("no strike has both a call and a put")
    diff = by_strike["C"] - by_strike["P"]
    k_star = diff.abs().idxmin()
    return float(k_star + np.exp(rate * t) * diff[k_star])


def find_k0(quotes: pd.DataFrame, f: float) -> float:
    """First strike at or below the forward."""
    below = quotes.loc[quotes["strike"] <= f, "strike"]
    if below.empty:
        raise ValueError("no strike at or below the forward")
    return float(below.max())


def walk_out(side: pd.DataFrame) -> list[tuple[float, float]]:
    """Go through quotes ordered away from K0: skip zero bid or ask, stop after two in a row."""
    kept, zeros = [], 0
    for strike, bid, ask, mid in zip(side["strike"], side["bid"], side["ask"], side["mid"]):
        if bid == 0 or ask == 0:
            zeros += 1
            if zeros == 2:
                break
            continue
        zeros = 0
        kept.append((strike, mid))
    return kept


def select_strip(quotes: pd.DataFrame, k0: float) -> pd.DataFrame:
    """Strike and price of the out-of-the-money options used in the sum, sorted by strike."""
    at_k0 = quotes[quotes["strike"] == k0]
    if sorted(at_k0["cp"]) != ["C", "P"] or (at_k0["bid"] > at_k0["ask"]).any():
        raise ValueError("K0 needs one valid call and one valid put")
    puts = quotes[(quotes["cp"] == "P") & (quotes["strike"] < k0)].sort_values("strike", ascending=False)
    calls = quotes[(quotes["cp"] == "C") & (quotes["strike"] > k0)].sort_values("strike")
    puts, calls = walk_out(puts), walk_out(calls)
    if not puts or not calls:
        raise ValueError("no valid out-of-the-money puts or calls")
    strip = puts + [(k0, at_k0["mid"].mean())] + calls
    return pd.DataFrame(sorted(strip), columns=["strike", "price"])


def strike_widths(strikes: np.ndarray) -> np.ndarray:
    """Half the gap between the two neighbours; at the ends, the gap to the one neighbour."""
    return np.gradient(strikes)


def expiry_variance(quotes: pd.DataFrame, rate: float, minutes: int, minutes_per_year: int = MIN_PER_YEAR) -> dict:
    """Variance of one expiry from its strip, plus the numbers behind it."""
    t = minutes / minutes_per_year
    f = forward(quotes, rate, t)
    k0 = find_k0(quotes, f)
    strip = select_strip(quotes, k0)
    k = strip["strike"].to_numpy()
    q = strip["price"].to_numpy()
    total = (strike_widths(k) / k**2 * np.exp(rate * t) * q).sum()
    variance = 2 / t * total - (f / k0 - 1) ** 2 / t
    return {"minutes": int(minutes), "t": t, "rate": float(rate), "forward": f, "k0": k0,
            "variance": float(variance), "n_strikes": len(strip)}


def blend_to_target(near: dict, nxt: dict, target_minutes: int = MIN_30D) -> float:
    """Interpolate the two variances to the target maturity and annualize; returns vol in percent."""
    n1, n2 = near["minutes"], nxt["minutes"]
    w1 = (n2 - target_minutes) / (n2 - n1)
    w2 = (target_minutes - n1) / (n2 - n1)
    total = near["t"] * near["variance"] * w1 + nxt["t"] * nxt["variance"] * w2
    return float(100 * np.sqrt(total * MIN_PER_YEAR / target_minutes))


def vix_from_chain(chain: pd.DataFrame, rate_for, target_days: float = 30) -> dict:
    """Implied vol in VIX points for the target maturity, with per-term details. rate_for(minutes) gives the rate."""
    target_minutes = round(target_days * 1440)
    chain = chain.dropna(subset=["bid", "ask"])
    chain = chain.assign(mid=(chain["bid"] + chain["ask"]) / 2)
    minutes = chain.groupby("expiry")["minutes"].first()
    out = {}
    for name, expiry in zip(["near", "next"], pick_terms(minutes, target_minutes)):
        m = int(minutes[expiry])
        out[name] = expiry_variance(chain[chain["expiry"] == expiry], rate_for(m), m)
        out[name]["expiry"] = str(expiry)
    out["vix"] = blend_to_target(out["near"], out["next"], target_minutes)
    return out
