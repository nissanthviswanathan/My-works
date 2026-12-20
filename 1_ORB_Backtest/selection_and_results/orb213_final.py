"""Detailed results for the chosen rule (and its 20/35-stock versions), Jan 2022 - 17 Nov 2026.
Rule: on the first trading day of each month, from the 213 stocks keep those whose median daily turnover over the
previous 60 days is >= Rs 100 crore, rank them by the average daily range (high-low)/close over the previous 60 days,
and trade plain ORB on the top N for the whole month. Every breakout is taken (no market or range filter).
Usage: python orb213_final.py <project-files dir> <bt_parts dir> <out dir> <yahoo daily csv>
"""
import sys, runpy
import numpy as np, pandas as pd
root, parts, out, ydaily = sys.argv[1:5]
sys.argv = ["x", root, parts, out]
src = open(__file__.replace("orb213_final.py", "orb213_optimise.py")).read().split("picks = [")[0]
ns = {}; exec(src, ns)
t, pick_mask, CAP, days = ns["t"], ns["pick_mask"], ns["CAP"], ns["days"]


def block(x, alldays):
    d = x.groupby("date").agg(p=("net_pnl", "sum"), n=("net_pnl", "size"))
    dp = d.p.reindex(alldays, fill_value=0); eq = dp.cumsum()
    yrs = len(alldays) / 248; cap = d.n.max() * CAP; loss = -x.net_pnl[x.net_pnl < 0].sum()
    return dict(trades=len(x), win_pct=(x.net_pnl > 0).mean() * 100, pf=x.net_pnl[x.net_pnl > 0].sum() / loss,
                avg_trade=x.net_pnl.mean(), net_rs=x.net_pnl.sum(), capital_rs=cap,
                return_pct=x.net_pnl.sum() / cap * 100, return_pct_yr=x.net_pnl.sum() / cap / yrs * 100,
                sharpe=dp.mean() / dp.std() * np.sqrt(248), maxdd_rs=(eq - eq.cummax()).min(),
                maxdd_pct_of_cap=(eq - eq.cummax()).min() / cap * 100,
                losing_months=int((x.groupby(x.date.str[:7]).net_pnl.sum() < 0).sum()), months=x.date.str[:7].nunique())


rows, yearly = [], []
for N in (10, 20, 35):
    m = pick_mask(60, N, 100)
    x = t[m].copy()
    first = x.date.min(); alld = days[days >= first]
    name = f"top {N} by 60d range, turnover>=100cr"
    for lab, lo, hi in (("2022-26 all", "2022", "2026"), ("2022-24", "2022", "2024"), ("2025-26", "2025", "2026")):
        xs = x[(x.date.str[:4] >= lo) & (x.date.str[:4] <= hi)]
        rows.append(dict(rule=name, period=lab, start=xs.date.min(), **block(xs, alld[(alld.str[:4] >= lo) & (alld.str[:4] <= hi)])))
    for y in range(2022, 2027):
        xs = x[x.year == y]
        yearly.append(dict(rule=name, year=y, **block(xs, alld[alld.str[:4] == str(y)])))
    if N == 10:
        x.to_csv(f"{out}/trades_final_top10.csv", index=False)
        eq = x.groupby("date").net_pnl.sum().reindex(alld, fill_value=0).cumsum(); eq.rename("cum_net_rs").to_csv(f"{out}/equity_final_top10.csv")
        ps = x.groupby("symbol").agg(months_picked=("month", "nunique"), trades=("net_pnl", "size"),
                                     net_rs=("net_pnl", "sum"), win_pct=("net_pnl", lambda v: (v > 0).mean() * 100)).sort_values("net_rs", ascending=False)
        ps.round(1).to_csv(f"{out}/per_stock_final_top10.csv")
        mon = x.groupby("month").agg(stocks=("symbol", lambda s: " ".join(sorted(s.unique()))), trades=("net_pnl", "size"), net_rs=("net_pnl", "sum"))
        mon.to_csv(f"{out}/monthly_final_top10.csv")
pd.DataFrame(rows).round(2).to_csv(f"{out}/final_summary.csv", index=False)
pd.DataFrame(yearly).round(2).to_csv(f"{out}/final_yearly.csv", index=False)

# picks for December 2026 from the latest daily data (Yahoo daily OHLCV up to 27 Nov 2026, same pool of 213)
y = pd.read_csv(ydaily); pool = set(t.symbol.unique())
y = y[y.symbol.isin(pool)].sort_values(["symbol", "date"])
y["rng"] = (y.high - y.low) / y.close; y["turn"] = y.close * y.volume / 1e7
last = y.groupby("symbol").tail(60).groupby("symbol").agg(rng60=("rng", "mean"), turn60=("turn", "median"), price=("close", "last"))
cur = last[last.turn60 >= 100].sort_values("rng60", ascending=False)
cur["rng60_pct"] = cur.rng60 * 100; cur = cur.drop(columns="rng60")
cur.insert(0, "rank", range(1, len(cur) + 1)); cur.round(2).head(35).to_csv(f"{out}/picks_dec2026.csv")
print(pd.DataFrame(rows).round(2).to_string()); print(pd.DataFrame(yearly).round(2).to_string())
print(ps.head(10).round(0).to_string()); print(cur.head(20).round(2).to_string())
