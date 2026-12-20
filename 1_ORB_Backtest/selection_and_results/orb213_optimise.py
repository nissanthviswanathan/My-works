"""Find the ORB set-up that does best in 2025-26 on the 213-stock pool (106 old + 107 new), and show how it did in 2022-24.
Engine unchanged (range 09:15-09:29, entry range +/- 3% R, target 2R, stop 1R trailing half, square-off 15:12).
Money: Rs 20,000 per trade x 5 = 1 lakh exposure, fixed (no compounding), Rs 20/order. No slippage.
Search space (all decided with data known at the time of the trade):
  stock pick  : all 213, or each month the top N (10/20/35/50) by trailing W-day (60/120/250) avg (high-low)/close,
                among stocks whose trailing 60-day median turnover >= T (0/50/100/200 crore)
  direction   : any, or only with the market's 09:30 move (equal-weight move of the 106 stocks vs previous close)
  range size  : opening range >= X% of the 09:15 open (0, 0.8 ... 2.0)
  entry time  : any, by 10:30, by 12:00
Period 2022-01-03 .. 2026-11-17 (end of the 106-stock data). Ranked on 2025-26.
Usage: python orb213_optimise.py <project-files dir> <bt_parts dir> <out dir>
"""
import glob, itertools, os, sys
import numpy as np, pandas as pd

root, parts, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
END, CAP = "2026-11-17", 20_000

old = pd.read_csv(f"{root}/orb_backtest/trades.csv")
new = pd.concat([pd.read_csv(p) for p in glob.glob(f"{parts}/*.trades.csv")])
t = pd.concat([old, new[~new.symbol.isin(old.symbol.unique())]])
t["date"] = t.date.astype(str); t = t[t.date <= END].reset_index(drop=True)
t["year"] = t.date.str[:4].astype(int); t["month"] = t.date.str[:7]
t["s"] = np.where(t.side == "BUY", 1, -1)
t["em"] = t.entry_time.str[:2].astype(int) * 60 + t.entry_time.str[3:5].astype(int)

f_old = pd.read_csv(f"{root}/orb_backtest/filters/features.csv", usecols=["date", "symbol", "or_pct", "mkt_move"])
dn = pd.concat([pd.read_csv(p) for p in glob.glob(f"{parts}/*.daily.csv")])
orp = pd.concat([f_old[["date", "symbol", "or_pct"]], dn[~dn.symbol.isin(f_old.symbol.unique())][["date", "symbol", "or_pct"]]])
orp["date"] = orp.date.astype(str)
t = t.merge(orp, on=["date", "symbol"], how="left")
t["mkt_move"] = t.date.map(f_old.groupby("date").mkt_move.first())
t["with_mkt"] = (t.s * t.mkt_move > 0).values

do = pd.read_csv(f"{root}/orb_stock_selection/daily_traits.csv", usecols=["date", "symbol", "h", "l", "c", "turnover"])
daily = pd.concat([do, dn[~dn.symbol.isin(do.symbol.unique())][["date", "symbol", "h", "l", "c", "turnover"]]])
daily["date"] = daily.date.astype(str); daily = daily.sort_values(["symbol", "date"])
daily["rng"] = (daily.h - daily.l) / daily.c
g = daily.groupby("symbol")
for W in (60, 120, 250):
    daily[f"atr{W}"] = g.rng.transform(lambda x: x.rolling(W, min_periods=int(W * .8)).mean().shift(1))
daily["turn60"] = g.turnover.transform(lambda x: x.rolling(60, min_periods=40).median().shift(1)) / 1e7
daily["month"] = daily.date.str[:7]
pick_day = daily[daily.date.isin(daily.groupby("month").date.min().values)]
key = t.month + "|" + t.symbol


def pick_mask(W, N, T):
    p = pick_day[pick_day.turn60 >= T].dropna(subset=[f"atr{W}"])
    p = p[p.groupby("month")[f"atr{W}"].rank(ascending=False) <= N]
    return key.isin(set(p.month + "|" + p.symbol)).values


days = pd.Index(sorted(t.date.unique()))
pnl = t.net_pnl.values; yr = t.year.values; dt = t.date.values


def stats(m, lo, hi):
    sel = m & (yr >= lo) & (yr <= hi)
    x = pnl[sel]
    if len(x) < 30:
        return None
    d = pd.Series(x).groupby(dt[sel]).agg(["sum", "size"])
    dd_days = days[(days.str[:4].astype(int) >= lo) & (days.str[:4].astype(int) <= hi)]
    daily_p = d["sum"].reindex(dd_days, fill_value=0)
    eq = daily_p.cumsum()
    yrs = len(dd_days) / 248
    cap = d["size"].max() * CAP
    loss = -x[x < 0].sum()
    return dict(trades=len(x), trades_yr=len(x) / yrs, pf=x[x > 0].sum() / loss if loss else np.nan,
                net_L=x.sum() / 1e5, net_L_yr=x.sum() / 1e5 / yrs, win=(x > 0).mean() * 100, avg=x.mean(),
                maxdd_L=(eq - eq.cummax()).min() / 1e5, capital_L=cap / 1e5, ret_yr=x.sum() / cap / yrs * 100,
                sharpe=daily_p.mean() / daily_p.std() * np.sqrt(248) if daily_p.std() > 0 else np.nan,
                ret_dd=x.sum() / yrs / -min((eq - eq.cummax()).min(), -1))


picks = [("all 213", np.ones(len(t), bool))] + [
    (f"top {N} by {W}d range, turnover>={T}cr", pick_mask(W, N, T))
    for W, N, T in itertools.product((60, 120, 250), (10, 20, 35, 50), (0, 50, 100, 200))]
dirs = [("any", np.ones(len(t), bool)), ("with market", t.with_mkt.values)]
orv = t.or_pct.fillna(0).values
ors = [(x, orv >= x / 100) for x in (0, 0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0)]
ems = [("any", np.ones(len(t), bool)), ("by 10:30", t.em.values <= 630), ("by 12:00", t.em.values <= 720)]

rows = []
for (pn, pm), (dn_, dm), (ox, om), (en, emk) in itertools.product(picks, dirs, ors, ems):
    m = pm & dm & om & emk
    a, b = stats(m, 2025, 2026), stats(m, 2022, 2024)
    if a is None or b is None:
        continue
    rows.append(dict(pick=pn, direction=dn_, min_range_pct=ox, entry=en,
                     **{f"{k}_2526": v for k, v in a.items()}, **{f"{k}_2224": v for k, v in b.items()}))
res = pd.DataFrame(rows)
res.to_csv(f"{out}/grid_all.csv", index=False)
print(len(res), "combinations")
