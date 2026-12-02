# custom_vix

**Question.** Can I compute the 30-day implied volatility that Cboe publishes as the VIX from raw SPX option quotes alone, with no option-pricing model, and match the published number?

**Result.** Yes. Over the 20 trading days from 3 November to 1 December 2026, the custom VIX is within 0.0091 vol points of Cboe's published close, with a mean absolute gap of 0.0033. Cboe publishes two decimals, so a gap of about 0.005 is the floor. One expiry, 31 December 2026, is skipped by hand. Without that exception the result is within 0.01 on 17 of the 20 days and off by up to 0.18 on the last three.

![Custom VIX against the published VIX](results/custom_vix_vs_published.png)

| Rule | Days within 0.01 | Mean absolute gap | Largest gap |
|---|---|---|---|
| Documented rule as written | 17 of 20 | 0.0200 | 0.1789 |
| 31 Dec 2026 skipped | 20 of 20 | 0.0033 | 0.0091 |

Daily numbers are in [`results/custom_vix_vs_published.csv`](results/custom_vix_vs_published.csv). The full walk-through, with every step explained, is [`custom_vix.ipynb`](custom_vix.ipynb).

**Other horizons and tickers.** The same code reproduces four more Cboe indexes: two other horizons on the S&P 500 (the same 20 days), and two indexes on a stock and an ETF (the last 10 days).

| Index | Underlying and horizon | What differs from the VIX | Largest gap | Mean absolute gap |
|---|---|---|---|---|
| VIX9D | SPX, 9 days | Nothing but the target | 0.0375 | 0.0149 |
| VIX1D | SPX, 1 day | SPXW only, and time counted in business minutes (a 405-minute session, a 252-session year) | 0.0050 | 0.0027 |
| VXEEM | EEM (emerging-markets ETF), 30 days | American-style options; monthly (third-Friday) expiries only | 0.0131 | 0.0029 |
| VXAPL | AAPL, 30 days | American-style options; every listed expiry, weeklies included | 0.0049 | 0.0022 |

The expiry rules for VXEEM and VXAPL are inferred by testing three candidate sets against ten dates; the wrong ones miss by 0.2 to 10 vol points. They are not read from Cboe's documents.

For the 1-day index the notebook also shows the expected move it implies for the next session, set against what the S&P 500 actually did (18 sessions, one of them a 6-standard-deviation miss: an illustration, not a test).

## The idea

The VIX is a model-free estimate of the variance the market expects in the S&P 500 over the next 30 days. For each of two expiries that bracket 30 days, the out-of-the-money options (puts below the forward, calls above it) are added up with a weight of 1/K², scaled by the strike spacing. The two variances are blended to exactly 30 days and annualised. There is no Black-Scholes model and no volatility surface anywhere in the calculation.

## Data

| Source | What it provides | Notes |
|---|---|---|
| iVolatility (REST API) | End-of-day option chains (SPX, EEM, AAPL): bid, ask, strike, expiry, root | Licensed. Never committed. Cached locally in `data/`, which git ignores |
| FRED | U.S. Treasury constant-maturity yields for the risk-free rate, and S&P 500 closes | Free API key. FRED has no 2-month Treasury series |
| Cboe | Published closes of VIX, VIX9D, VIX1D, VXEEM and VXAPL (public CSVs) | Used only as the answer key |

API keys live in a `.env` file at the repository root (see `.env.example`). The two Cboe methodology documents that define the calculation are not included. They are *Volatility Index Methodology: Cboe Volatility Index* and *Cboe Volatility Index Mathematics Methodology*.

## Method

1. Keep the expiries Cboe uses: AM-settled SPX plus PM-settled SPXW that expire at the end of the week, minus any SPXW sharing a date with an SPX.
2. Measure time to expiry in minutes. SPX settles at 9:30, SPXW at 16:00. The snapshot is the 16:00 close.
3. Near term: the latest candidate within 30 days. Next term: the first one after it.
4. Risk-free rate: the previous business day's Treasury curve, a bounded natural cubic spline, converted to a continuously compounded rate.
5. Forward price from put-call parity at the strike where the call and put mid-quotes are closest.
6. K0 is the first strike at or below the forward.
7. Strip: puts below K0 and calls above it, moving outwards. Skip a zero bid or ask and stop after two in a row. At K0, average the put and call.
8. Variance per expiry: `2/T * sum(dK / K^2 * exp(R*T) * Q) - (F/K0 - 1)^2 / T`.
9. Blend the two variances to 30 days, annualise, take the square root, multiply by 100.

## Validation

- **Cboe's worked example.** The functions reproduce the sample calculation in Cboe's index methodology document: forwards, K0 and both variances to nine digits, and a VIX of 13.9278 against the printed 13.927842. That check used Cboe's own sample data, which is not stored here.
- **Twenty days of real data.** The table above. 26 November (Thanksgiving) is left out because iVolatility has no chain for it, and 27 November uses a 13:00 snapshot because markets closed early.
- **The 31 December exception.** On four dates the published VIX is reproduced only if the 31 December 2026 expiry is left out and 8 January 2027 is used as the next term. Snapshot time, rates, quote quality and month-end or quarter-end rules were each checked and do not explain it. Holiday Thursdays such as 24 December are used normally. I could not find a documented reason. One unverified idea is that Cboe's holiday calendar did not yet include 1 January 2027. The exception is one explicit setting (`skip` in `pick_candidates`), and the notebook reports results with and without it.

## Limits

- The 31 December exception is empirical. It rests on four dates and may disappear once that expiry has passed. Twenty days in one market regime is evidence, not proof.
- iVolatility's end-of-day quotes are treated as 16:00 (13:00 on the half day). Cboe computes its close up to 16:15. A shift of up to 30 minutes moves the number by less than 0.01.
- Cboe uses quotes from its own exchange. iVolatility's are consolidated. The index-level and series-level filters Cboe applies to live values are not applied to an end-of-day snapshot.
- Without the 2-month Treasury point the spline is slightly different from Cboe's. A one percentage point change in the rate moves the VIX by about 0.008.
- The mean gap is -0.003. Rounding in the published numbers and small timing differences are the likely causes. I did not chase it further.
- The 1-day index is replicated at the close only, not intraday. Trading days are inferred from SPXW expiry dates, and early-close days are listed by hand.
- The VXEEM and VXAPL expiry rules are inferred from ten dates and are unproven for others. Third-Friday holiday shifts such as Good Friday are not handled. Matching Cboe's definition is not the same as the number being exact for American-style options.
- End-of-day only, horizons of 1, 9 and 30 days, SPX plus two benchmark tickers. This is not a live index.
- Not investment advice, and not for use with real money. See the [LICENSE](../LICENSE).

## Rerun

From the repository root, once:

```
python3 -m venv .venv && .venv/bin/pip install -r custom_vix/requirements.txt
```

Put `IVOL_API_KEY` and `FRED_API_KEY` in `.env`, then:

```
cd custom_vix && ../.venv/bin/jupyter nbconvert --to notebook --execute --inplace custom_vix.ipynb
```

The first run makes about 7 iVolatility requests per trade date: roughly 150 for the 30-day parts, another 150 for the 9-day and 1-day parts, and 80 for the EEM and AAPL checks. It also makes 23 FRED requests. After that, `data/` serves the cache.

## Files

| File | Job |
|---|---|
| `custom_vix.ipynb` | The walk-through and the results. The only place anything is run |
| `vix_calc_functions.py` | The VIX mathematics, one small function per rule, for any target maturity |
| `ivol_data.py` | Fetch and cache iVolatility chains, pick Cboe's candidate expiries, add calendar or business minutes to expiry |
| `rates.py` | Treasury yields from FRED and Cboe's bounded cubic spline |
| `cboe_data.py` | Cboe's published index closes (VIX, VIX9D, VIX1D) |
| `pipeline.py` | Glue: one date from raw pull to VIX or VIX1D, and the same over many dates |
| `results/` | The results table and chart |
| `requirements.txt` | Pinned packages |
