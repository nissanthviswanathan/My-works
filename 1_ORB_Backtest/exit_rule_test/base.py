"""Shared loader + numba trade engine for the new-strategy search.
Grid per stock: (days x 375) minutes 09:15..15:29. Index 15 = 09:30, 357 = 15:12 (square-off at its open)."""
import os, numpy as np, pandas as pd
from numba import njit
D = "data/"
SQ = 357
CAP, LEV = 20_000, 5

def load(sym):
    z = np.load(D + sym + ".npz", allow_pickle=True)
    return {k: z[k] for k in z.files}

def picks(n=10, path="/mnt/project-files/orb213/report/monthly_final_top10.csv"):
    p = pd.read_csv(path); want = {}
    for _, r in p.iterrows():
        for s in r.stocks.split():
            want.setdefault(s, set()).add(r.month)
    return want

def daily_feats(z):
    h, l, c, v = z["h"], z["l"], z["c"], z["v"]
    dh, dl, dc = h.max(1), l.min(1), c[:, -1]
    rng = (dh - dl) / dc
    adr = pd.Series(rng).rolling(60, min_periods=48).mean().shift(1).values
    pc = np.r_[np.nan, dc[:-1]]
    ph, pl = np.r_[np.nan, dh[:-1]], np.r_[np.nan, dl[:-1]]
    turn = (c * v).sum(1) / 1e7
    t60 = pd.Series(turn).rolling(60, min_periods=40).median().shift(1).values
    return dict(adr=adr, pc=pc, ph=ph, pl=pl, turn60=t60)

@njit(cache=True)
def charges(side, entry, px, qty):
    if side == 1:
        bv, sv = entry * qty, px * qty
    else:
        bv, sv = px * qty, entry * qty
    brok = min(0.0003 * bv, 20.0) + min(0.0003 * sv, 20.0)
    txn = 0.0000297 * (bv + sv); sebi = 1e-6 * (bv + sv)
    return brok + 0.00025 * sv + txn + sebi + 0.00003 * bv + 0.18 * (brok + txn + sebi)

@njit(cache=True)
def run_exit(o, h, l, c, side, i, entry, stop0, trail, tgt, sq):
    """Manage a position entered during bar i. Checks from bar i+1. Stop trails by `trail` x best favourable move
    (as of previous bar). Stop checked before target. Returns (exit px, exit idx, reason 0=sq 1=stop 2=target)."""
    best = entry
    for j in range(i + 1, sq):
        fav = (best - entry) * side
        if fav < 0: fav = 0.0
        sl = stop0 + side * trail * fav
        if side == 1:
            if l[j] <= sl:
                return (o[j] if o[j] <= sl else sl), j, 1
            if tgt > 0 and h[j] >= tgt:
                return (o[j] if o[j] >= tgt else tgt), j, 2
            if h[j] > best: best = h[j]
        else:
            if h[j] >= sl:
                return (o[j] if o[j] >= sl else sl), j, 1
            if tgt > 0 and l[j] <= tgt:
                return (o[j] if o[j] <= tgt else tgt), j, 2
            if l[j] < best: best = l[j]
    return o[sq], sq, 0
