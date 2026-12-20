"""Pick stocks by last month's ORB result ("trade what worked last month") vs the 60-day-range pick, on the 213 pool.
Engine unchanged; Rs 20k x 5 per trade, fixed; no slippage.
Charges: Zerodha intraday equity, per trade (both orders):
  brokerage min(0.03% x order value, Rs 20) per order; STT 0.025% of sell value; NSE txn 0.00297% of turnover;
  SEBI Rs 10 per crore of turnover; stamp duty 0.003% of buy value; GST 18% on brokerage + NSE txn + SEBI.
Rules compared (all decided on the first trading day of the month with data up to the day before):
  range       : top N by 60-day avg range among stocks with >= Rs 100 cr turnover (current rule)
  mom_L       : top N by total ORB net P&L over the previous L months (L = 1, 3, 6), all 213 stocks
  mom_L_liq   : same, only stocks with >= Rs 100 cr turnover
  combo_K_L   : top K (20/30) by 60-day range among >= 100 cr stocks, then top N of those by past L-month ORB P&L
  N = 10 and 20. A stock must have traded >= 10 ORB trades in the lookback to be ranked by P&L.
Usage: python orb213_momentum.py <project-files dir> <bt_parts dir> <out dir>
"""
import sys, itertools
import numpy as np, pandas as pd
root, parts, out = sys.argv[1:4]
sys.argv = ["x", root, parts, out]
src = open(__file__.replace("orb213_momentum.py", "orb213_optimise.py")).read().split("picks = [")[0]
ns = {}; exec(src, ns)
t, pick_day, days, CAP = ns["t"], ns["pick_day"], ns["days"], ns["CAP"]

# Zerodha charges
buy_px = np.where(t.s == 1, t.entry, t.exit); sell_px = np.where(t.s == 1, t.exit, t.entry)
bv, sv = buy_px * t.qty, sell_px * t.qty
brok = np.minimum(0.0003 * bv, 20) + np.minimum(0.0003 * sv, 20)
txn = 0.0000297 * (bv + sv); sebi = 10 / 1e7 * (bv + sv)
t["charges_z"] = brok + 0.00025 * sv + txn + sebi + 0.00003 * bv + 0.18 * (brok + txn + sebi)
t["net"] = t.gross_pnl - t.charges_z
print("avg Zerodha charges per trade: Rs", round(t.charges_z.mean(), 1), "| avg gross", round(t.gross_pnl.mean(), 1))

months = sorted(t.month.unique())
mp = t.groupby(["month", "symbol"]).agg(p=("net", "sum"), n=("net", "size")).reset_index()
P = mp.pivot(index="month", columns="symbol", values="p").reindex(months).fillna(0)
Nn = mp.pivot(index="month", columns="symbol", values="n").reindex(months).fillna(0)
pd_ = pick_day.set_index(["month", "symbol"])


def past(L):
    return P.rolling(L, min_periods=L).sum().shift(1), Nn.rolling(L, min_periods=L).sum().shift(1)


sel = {}   # rule -> set of "month|symbol"
for N in (10, 20):
    rows = []
    for m in months:
        d = pick_day[(pick_day.month == m) & (pick_day.turn60 >= 100)].dropna(subset=["atr60"])
        rows += [f"{m}|{s}" for s in d.nlargest(N, "atr60").symbol]
    sel[f"range top{N}"] = set(rows)
    for L in (1, 3, 6):
        pp, nn = past(L)
        for liq in (False, True):
            rows = []
            for m in months:
                if pp.loc[m].isna().all():
                    continue
                sc = pp.loc[m][nn.loc[m] >= 10]
                if liq:
                    ok = set(pick_day[(pick_day.month == m) & (pick_day.turn60 >= 100)].symbol)
                    sc = sc[sc.index.isin(ok)]
                rows += [f"{m}|{s}" for s in sc.nlargest(N).index]
            sel[f"mom {L}m top{N}" + (" (>=100cr)" if liq else "")] = set(rows)
        for K in (20, 30):
            if K <= N:
                continue
            rows = []
            for m in months:
                if pp.loc[m].isna().all():
                    continue
                d = pick_day[(pick_day.month == m) & (pick_day.turn60 >= 100)].dropna(subset=["atr60"]).nlargest(K, "atr60")
                sc = pp.loc[m].reindex(d.symbol).fillna(-1e9)
                rows += [f"{m}|{s}" for s in sc.nlargest(N).index]
            sel[f"range top{K} -> best {N} by {L}m ORB P&L"] = set(rows)

key = (t.month + "|" + t.symbol).values
START = "2022-07-01"   # all rules (6-month lookback included) have picks from here


def stats(x, lo, hi):
    x = x[(x.date >= lo) & (x.date <= hi)]
    dd = days[(days >= lo) & (days <= hi)]
    d = x.groupby("date").agg(p=("net", "sum"), n=("net", "size"))
    dp = d.p.reindex(dd, fill_value=0); eq = dp.cumsum()
    cap = d.n.max() * CAP; yrs = len(dd) / 248; loss = -x.net[x.net < 0].sum()
    return dict(trades=len(x), win=(x.net > 0).mean() * 100, pf=x.net[x.net > 0].sum() / loss, net_L=x.net.sum() / 1e5,
                capital_L=cap / 1e5, ret_yr=x.net.sum() / cap / yrs * 100, sharpe=dp.mean() / dp.std() * np.sqrt(248),
                maxdd_L=(eq - eq.cummax()).min() / 1e5)


res = []
for name, s in sel.items():
    x = t[np.isin(key, list(s))]
    r = {"rule": name}
    for lab, lo, hi in (("all", START, "2026-12-31"), ("2224", START, "2024-12-31"), ("2526", "2025-01-01", "2026-12-31")):
        r.update({f"{k}_{lab}": v for k, v in stats(x, lo, hi).items()})
    for y in range(2022, 2027):
        st = stats(x, max(START, f"{y}-01-01"), f"{y}-12-31"); r[f"ret_{y}"] = st["ret_yr"]; r[f"pf_{y}"] = st["pf"]
    res.append(r)
res = pd.DataFrame(res).sort_values("ret_yr_2526", ascending=False)
res.round(3).to_csv(f"{out}/momentum_compare.csv", index=False)
pd.set_option("display.width", 300); pd.set_option("display.max_colwidth", 45)
print(res[["rule", "trades_all", "pf_2224", "pf_2526", "ret_yr_2224", "ret_yr_2526", "sharpe_2526", "maxdd_L_all", "capital_L_all",
           "ret_2022", "ret_2023", "ret_2024", "ret_2025", "ret_2026"]].round(2).to_string(index=False))
# how persistent is ORB P&L month to month?
pp, nn = past(1)
pr = []
for m in months[1:]:
    a = pp.loc[m]; b = P.loc[m]; ok = (nn.loc[m] >= 10) & (Nn.loc[m] >= 10)
    if ok.sum() > 30:
        pr.append(a[ok].rank().corr(b[ok].rank()))
print("avg month-to-month rank correlation of stock ORB P&L:", round(np.nanmean(pr), 3))
