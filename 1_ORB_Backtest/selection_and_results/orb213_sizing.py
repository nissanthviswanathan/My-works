"""How to split the Rs 2 lakh across the 10 monthly ORB stocks instead of Rs 20k each.
Stock pick unchanged (monthly top 10 by 60-day range among stocks with >= Rs 100 cr turnover), engine unchanged.
Margin for a trade = 20k x weight; P&L scales with position size, charges stay Rs 40 per trade. No slippage.
Monthly weights (fixed on the first day of the month from data up to the day before), normalised so the 10
weights average 1 (total Rs 2 L), each capped at 2x (Rs 40k) and floored at 0.25x (Rs 5k):
  equal            1 each
  vol              proportional to 60-day average range (more money to more volatile stocks)
  inv_vol          proportional to 1 / 60-day range
  vol_rank         10 for the most volatile ... 1 for the least
  turnover         proportional to 60-day median turnover
  sqrt_turnover    proportional to sqrt(turnover)
  edge_R_W         proportional to the stock's own past ORB result: mean R per trade over the previous W trading
                   days (all its ORB trades, whether or not it was picked), weight = max(meanR, 0) + 0.02
  edge_pf_W        proportional to max(past PF - 0.8, 0.05)
Per-trade sizing (margin changes trade by trade, capped Rs 40k, floored 5k; capital = biggest day's total margin):
  risk_parity      same rupee risk on every trade: margin proportional to 1 / opening-range %, scaled so
                   the average margin is 20k
Usage: python orb213_sizing.py <project-files dir> <bt_parts dir> <out dir> <yahoo daily csv>
"""
import sys
import numpy as np, pandas as pd
root, parts, out, ydaily = sys.argv[1:5]
sys.argv = ["x", root, parts, out]
src = open(__file__.replace("orb213_sizing.py", "orb213_optimise.py")).read().split("picks = [")[0]
ns = {}; exec(src, ns)
t, pick_day, days, CAP = ns["t"], ns["pick_day"], ns["days"], ns["CAP"]

t["Rres"] = t.s * (t.exit - t.entry) / t.range
t["gross"] = t.net_pnl + 40
# trailing ORB edge per stock at each month start (trades strictly before the month)
t = t.sort_values(["symbol", "date"]).reset_index(drop=True)
months = sorted(t.month.unique())
day_idx = {d: i for i, d in enumerate(days)}
t["di"] = t.date.map(day_idx)
month_first_di = {m: day_idx[min(d for d in days if d.startswith(m))] for m in months}

pool = pick_day[pick_day.turn60 >= 100].dropna(subset=["atr60"]).copy()
pool["rk"] = pool.groupby("month").atr60.rank(ascending=False)
pk = pool[pool.rk <= 10][["month", "symbol", "atr60", "turn60", "rk"]].copy()


def past_edge(sym, m, W):
    lo = month_first_di[m] - W; hi = month_first_di[m]
    x = t[(t.symbol == sym) & (t.di >= lo) & (t.di < hi)]
    if len(x) < 20:
        return np.nan, np.nan
    loss = -x.net_pnl[x.net_pnl < 0].sum()
    return x.Rres.mean(), (x.net_pnl[x.net_pnl > 0].sum() / loss if loss > 0 else 3)


for W in (60, 120, 250):
    e = [past_edge(s, m, W) for s, m in zip(pk.symbol, pk.month)]
    pk[f"eR{W}"] = [a for a, _ in e]; pk[f"ePF{W}"] = [b for _, b in e]


def norm(raw, grp, cap=2.0, floor=0.25):
    w = raw.copy()
    for _ in range(20):
        w = w / w.groupby(grp).transform("mean")
        w = w.clip(floor, cap)
    return w / w.groupby(grp).transform("mean")


schemes = {"equal": pd.Series(1.0, index=pk.index), "vol": pk.atr60, "inv_vol": 1 / pk.atr60,
           "vol_rank": 11 - pk.rk, "turnover": pk.turn60, "sqrt_turnover": np.sqrt(pk.turn60)}
for W in (60, 120, 250):
    schemes[f"edge_R_{W}"] = pk[f"eR{W}"].fillna(0).clip(lower=0) + 0.02
    schemes[f"edge_pf_{W}"] = (pk[f"ePF{W}"].fillna(1) - 0.8).clip(lower=0.05)
W_ = pd.DataFrame({k: norm(v.astype(float), pk.month) for k, v in schemes.items()})
W_["month"], W_["symbol"] = pk.month.values, pk.symbol.values

tr = t.merge(W_, on=["month", "symbol"], how="inner")
tr = tr[tr.date >= "2022-04-01"]
# per-trade risk parity: margin ~ 1/or_pct, scaled so mean margin over the trades known so far ~ 20k
orp = tr.or_pct.clip(lower=0.002)
k = (1 / orp).expanding().median().shift(1).fillna((1 / orp).iloc[:50].median())
tr["risk_parity"] = (1 / orp / k).clip(0.25, 2.0)

alld = days[days >= tr.date.min()]


def stats(x, w):
    p = x.gross * x[w] - 40
    marg = x[w] * CAP
    d = pd.DataFrame({"p": p, "m": marg, "date": x.date}).groupby("date").agg(p=("p", "sum"), m=("m", "sum"))
    dd = alld[(alld >= x.date.min()) & (alld <= x.date.max())]
    dp = d.p.reindex(dd, fill_value=0); eq = dp.cumsum()
    cap = max(d.m.max(), 200_000) if w != "risk_parity" else d.m.max()
    yrs = len(dd) / 248; loss = -p[p < 0].sum()
    return dict(trades=len(x), pf=p[p > 0].sum() / loss, net_L=p.sum() / 1e5, capital_L=cap / 1e5,
                ret_yr=p.sum() / cap / yrs * 100, sharpe=dp.mean() / dp.std() * np.sqrt(248),
                maxdd_L=(eq - eq.cummax()).min() / 1e5, win=(p > 0).mean() * 100)


rows = []
for w in list(schemes) + ["risk_parity"]:
    for lab, lo, hi in (("all", "2022", "2026"), ("2022-24", "2022", "2024"), ("2025-26", "2025", "2026")):
        x = tr[(tr.date.str[:4] >= lo) & (tr.date.str[:4] <= hi)]
        rows.append(dict(method=w, period=lab, **stats(x, w)))
    for y in range(2022, 2027):
        rows.append(dict(method=w, period=str(y), **stats(tr[tr.year == y], w)))
res = pd.DataFrame(rows).round(3); res.to_csv(f"{out}/sizing_compare.csv", index=False)
pd.set_option("display.width", 250)
piv = res.pivot(index="method", columns="period", values=["ret_yr", "pf", "sharpe", "maxdd_L"]).round(2)
print(piv[[("ret_yr", "2022-24"), ("ret_yr", "2025-26"), ("pf", "2022-24"), ("pf", "2025-26"), ("sharpe", "2022-24"), ("sharpe", "2025-26"), ("maxdd_L", "all")]].sort_values(("ret_yr", "2025-26"), ascending=False).to_string())
print(res.pivot(index="method", columns="period", values="ret_yr")[["2022", "2023", "2024", "2025", "2026"]].round(0).to_string())
W_.to_csv(f"{out}/monthly_weights.csv", index=False)
tr.to_pickle(f"{out}/_tr.pkl")
