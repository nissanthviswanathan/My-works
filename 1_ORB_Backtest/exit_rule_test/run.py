import numpy as np, pandas as pd, os, pickle
from base import load, picks, daily_feats, charges, CAP, LEV
import strats

WANT = picks()
ALL = sorted(f[:-4] for f in os.listdir("data"))
_cache = {}
def get(sym):
    if sym not in _cache:
        z = load(sym); z.update(daily_feats(z)); z["month"] = np.array([d[:7] for d in z["dates"]])
        _cache[sym] = z
    return _cache[sym]

def market():
    if os.path.exists("mkt.pkl"): return pickle.load(open("mkt.pkl", "rb"))
    s = {}; n = {}
    for sym in ALL:
        z = load(sym); dc = z["c"][:, -1]; pc = np.r_[np.nan, dc[:-1]]
        r = z["c"] / pc[:, None] - 1
        for d, row in zip(z["dates"], r):
            if np.isnan(row).any(): continue
            if d in s: s[d] += row; n[d] += 1
            else: s[d] = row.astype(np.float64).copy(); n[d] = 1
    m = {d: s[d] / n[d] for d in s}
    pickle.dump(m, open("mkt.pkl", "wb")); return m

def run(name, fn, want=WANT, **kw):
    rows = []
    for sym, months in want.items():
        z = get(sym)
        act = np.isin(z["month"], list(months))
        res = fn(z, act, **kw)
        for d, side, i, entry, j, px, why in res:
            qty = int(CAP * LEV // entry)
            if qty <= 0: continue
            g = side * (px - entry) * qty; ch = charges(side, entry, px, qty)
            rows.append((z["dates"][d], sym, side, i, j, entry, px, qty, why, g, ch, g - ch))
    t = pd.DataFrame(rows, columns=["date", "symbol", "side", "ei", "xi", "entry", "exit", "qty", "why", "gross", "charges", "net"])
    t["strategy"] = name
    return t.sort_values(["date", "ei"]).reset_index(drop=True)

def conc(t):
    """max simultaneous open positions on any day"""
    mx = 0
    for _, g in t.groupby("date"):
        ev = sorted([(a, 1) for a in g.ei] + [(b + 0.5, -1) for b in g.xi])
        cur = 0
        for _, e in ev:
            cur += e; mx = max(mx, cur)
    return mx

ALLDAYS = None
def stats(t, lo="2022-04", hi="2026-11", cap=None):
    global ALLDAYS
    if ALLDAYS is None: ALLDAYS = pd.Index(sorted(get("ADANIPOWER")["dates"]))
    days = ALLDAYS[(ALLDAYS.str[:7] >= lo) & (ALLDAYS.str[:7] <= hi)]
    x = t[(t.date.str[:7] >= lo) & (t.date.str[:7] <= hi)]
    if len(x) < 20: return dict(trades=len(x))
    cap = cap or conc(t) * CAP
    dp = x.groupby("date").net.sum().reindex(days, fill_value=0); eq = dp.cumsum()
    yrs = len(days) / 248; loss = -x.net[x.net < 0].sum()
    return dict(trades=len(x), win=round((x.net > 0).mean() * 100, 1), pf=round(x.net[x.net > 0].sum() / loss, 3),
                avg=round(x.net.mean(), 1), gross_avg=round(x.gross.mean(), 1), net_L=round(x.net.sum() / 1e5, 2),
                cap_L=cap / 1e5, ret_yr=round(x.net.sum() / cap / yrs * 100, 1),
                sharpe=round(dp.mean() / dp.std() * np.sqrt(248), 2), maxdd_k=round((eq - eq.cummax()).min() / 1e3, 1))

def report(t, cap=None):
    out = {}
    for lab, lo, hi in (("all", "2022-04", "2026-11"), ("train", "2022-04", "2024-12"), ("test", "2025-01", "2026-11")):
        out[lab] = stats(t, lo, hi, cap)
    return out
