"""One trade date, from the raw iVolatility pull to the custom VIX, and the same over many dates."""
import itertools

import pandas as pd

import ivol_data
import rates
import vix_calc_functions as calc


def chain_for_date(trade_date: str, snapshot_time: str = "16:00", skip: tuple = (),
                   dte_from: int = 20, dte_to: int = 50, end_of_week_only: bool = True,
                   ticker: str = "SPX", expiries: str = "all") -> pd.DataFrame:
    """Candidate expiries for one trade date, with minutes to expiry, ready for the calculation.

    SPX follows Cboe's VIX universe. Any other ticker keeps `expiries`: "all", "fridays" or "monthly".
    """
    chain = ivol_data.clean_chain(ivol_data.fetch_chain(ticker, trade_date, dte_from, dte_to))
    if ticker == "SPX":
        last_day = pd.Timestamp(trade_date) + pd.Timedelta(days=dte_to)
        chain = ivol_data.pick_candidates(chain, last_day, skip, end_of_week_only)
    else:
        chain = ivol_data.pick_equity_candidates(chain, expiries)
    return ivol_data.add_minutes(chain, f"{trade_date} {snapshot_time}")


def custom_vix_for_date(trade_date: str, curves: pd.DataFrame, snapshot_time: str = "16:00", skip: tuple = (),
                        target_days: float = 30, dte_from: int = 20, dte_to: int = 50,
                        end_of_week_only: bool = True, ticker: str = "SPX", expiries: str = "all") -> dict:
    """Custom VIX (30 days by default) and the per-term details for one trade date."""
    chain = chain_for_date(trade_date, snapshot_time, skip, dte_from, dte_to, end_of_week_only, ticker, expiries)
    yields = rates.last_curve_before(curves, trade_date)
    return calc.vix_from_chain(chain, lambda minutes: rates.cmt_rate(yields, minutes / 1440), target_days)


def run_dates(dates: list, curves: pd.DataFrame, published: pd.Series, half_days: dict = None,
              skip: tuple = (), **options) -> pd.DataFrame:
    """Custom VIX for each date next to a published value. A date with no data keeps its message.

    `options` go to custom_vix_for_date: target_days, dte_from, dte_to, end_of_week_only, ticker, expiries.
    """
    half_days = half_days or {}
    rows = []
    for date in dates:
        row = {"date": date, "published": float(published[date])}
        try:
            out = custom_vix_for_date(date, curves, half_days.get(date, "16:00"), skip, **options)
            row.update(custom=out["vix"], diff=out["vix"] - row["published"],
                       near=out["near"]["expiry"][:10], next=out["next"]["expiry"][:10],
                       near_strikes=out["near"]["n_strikes"], next_strikes=out["next"]["n_strikes"])
        except ValueError as e:  # for example a market holiday, where iVolatility has no rows
            row["note"] = str(e)
        rows.append(row)
    return pd.DataFrame(rows).set_index("date")


BUSINESS_MIN_PER_YEAR = 102_060  # 252 sessions of 405 minutes, the year Cboe uses for the 1-day index


def vix1d_for_date(trade_date: str, curves: pd.DataFrame, early_close_minutes: dict = None, dte_to: int = 19) -> dict:
    """1-day index at the close, as Cboe defines VIX1D: next trading day's SPXW expiry, in business time.

    At the close the current day's expiry is gone, so the index is the single-term volatility of the next expiry.
    """
    chain = ivol_data.clean_chain(ivol_data.fetch_chain("SPX", trade_date, 0, dte_to))
    chain = ivol_data.add_business_minutes(chain, trade_date, early_close_minutes).dropna(subset=["bid", "ask"])
    expiry = chain.loc[chain["minutes"].idxmin(), "expiry"]
    quotes = chain[chain["expiry"] == expiry]
    quotes = quotes.assign(mid=(quotes["bid"] + quotes["ask"]) / 2)
    yields = rates.last_curve_before(curves, trade_date)
    days = (expiry - pd.Timestamp(trade_date)).days  # the rate uses calendar days
    term = calc.expiry_variance(quotes, rates.cmt_rate(yields, days), int(quotes["minutes"].iloc[0]), BUSINESS_MIN_PER_YEAR)
    return {"vix1d": 100 * term["variance"] ** 0.5, "expiry": str(expiry.date()), **term}


def run_vix1d(dates: list, curves: pd.DataFrame, published: pd.Series, early_close_minutes: dict = None) -> pd.DataFrame:
    """1-day index for each date next to Cboe's VIX1D close. A date with no data keeps its message."""
    rows = []
    for date in dates:
        row = {"date": date, "published": float(published[date])}
        try:
            out = vix1d_for_date(date, curves, early_close_minutes)
            row.update(custom=out["vix1d"], diff=out["vix1d"] - row["published"], expiry=out["expiry"],
                       minutes=out["minutes"], strikes=out["n_strikes"])
        except ValueError as e:
            row["note"] = str(e)
        rows.append(row)
    return pd.DataFrame(rows).set_index("date")


def gap_summary(gap: pd.Series) -> dict:
    """Days compared, days within 0.01, and the mean, mean absolute and largest absolute gap."""
    gap = gap.dropna()
    return {"days compared": len(gap), "days within 0.01": int((gap.abs() <= 0.01).sum()),
            "mean gap": gap.mean(), "mean absolute gap": gap.abs().mean(), "largest absolute gap": gap.abs().max()}


def all_terms(trade_date: str, curves: pd.DataFrame, snapshot_time: str = "16:00",
              dte_from: int = 20, dte_to: int = 50) -> pd.DataFrame:
    """Single-term variance for every SPX and SPXW expiry in the pull, not only Cboe's candidates."""
    chain = ivol_data.clean_chain(ivol_data.fetch_chain("SPX", trade_date, dte_from, dte_to))
    chain = chain[chain["root"].isin(["SPX", "SPXW"])]
    same_day = chain["root"].eq("SPXW") & chain["expiry"].isin(chain.loc[chain["root"] == "SPX", "expiry"])
    chain = ivol_data.add_minutes(chain[~same_day], f"{trade_date} {snapshot_time}").dropna(subset=["bid", "ask"])
    chain = chain.assign(mid=(chain["bid"] + chain["ask"]) / 2)
    yields = rates.last_curve_before(curves, trade_date)
    rows = []
    for expiry, quotes in chain.groupby("expiry"):
        minutes = int(quotes["minutes"].iloc[0])
        try:
            term = calc.expiry_variance(quotes, rates.cmt_rate(yields, minutes / 1440), minutes)
            rows.append({"expiry": expiry, "weekday": expiry.strftime("%a"), **term, "vol": 100 * term["variance"] ** 0.5})
        except ValueError:  # an expiry without a usable strip is left out
            continue
    return pd.DataFrame(rows)


def rank_pairs(terms: pd.DataFrame, published_value: float, top: int = 3) -> pd.DataFrame:
    """Blend every (near, next) pair that brackets 30 days and rank the pairs by distance to the published close."""
    rows = []
    for near, nxt in itertools.combinations(terms.to_dict("records"), 2):
        if near["minutes"] <= calc.MIN_30D < nxt["minutes"]:
            vix = calc.blend_to_target(near, nxt)
            rows.append({"near": near["expiry"].date(), "near_day": near["weekday"], "next": nxt["expiry"].date(),
                         "next_day": nxt["weekday"], "custom": vix, "diff": vix - published_value})
    return pd.DataFrame(rows).sort_values("diff", key=abs).head(top).reset_index(drop=True)
