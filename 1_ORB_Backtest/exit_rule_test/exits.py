"""Exit-rule test on the live ORB top-10 rule. Entries are fixed (plain ORB, 15-min range, +/-3% R buffer,
first breakout only); only the exit changes. Run from this folder after prep.py."""
import numpy as np, pandas as pd, sys
from numba import njit
from base import charges, CAP, LEV, SQ
from run import get, WANT, stats

@njit(cache=True)
def entries(o, h, l, act, N, buf, last_entry):
    out = []
    for d in range(o.shape[0]):
        if not act[d]: continue
        rh = h[d, :N].max(); rl = l[d, :N].min(); R = rh - rl
        if R <= 0: continue
        lt, st = rh + buf * R, rl - buf * R
        for i in range(N, last_entry + 1):
            side = 0
            if h[d, i] >= lt and l[d, i] <= st:
                if o[d, i] >= lt: side = 1
                elif o[d, i] <= st: side = -1
                else: continue
            elif h[d, i] >= lt: side = 1
            elif l[d, i] <= st: side = -1
            if side == 0: continue
            e = max(lt, o[d, i]) if side == 1 else min(st, o[d, i])
            out.append((d, side, i, e, R))
            break
    return out

@njit(cache=True)
def manage(o, h, l, c, v, side, i, entry, R, P):
    """P: stop_R, trail, tgt_R, be_trig, be_lock, chand, tK, tR, sq, part_R, part_frac, t2, trail2, vwapx, giveback
    Stop (price) = max of: entry - stop_R*R ; entry + trail*fav ; lock level once fav>=be_trig*R ; best - chand*R.
    After bar t2 the trail fraction becomes trail2. Time stop: at close of bar i+tK, if fav_close < tR*R exit next open.
    Partial: book part_frac at entry+part_R*R. giveback>0: once best>=1R, exit if price falls back to keep only (1-giveback) of best.
    Returns px_a, j_a, frac_a (partial leg, frac 0 if none), px_b, j_b, reason (0 sq,1 stop,2 tgt,3 time,4 vwap)."""
    stop_R, trail, tgt_R, be_trig, be_lock, chand, tK, tR, sq, part_R, part_frac, t2, trail2, vwapx, giveback = P
    sqi = int(sq)
    best = entry; locked = False
    fa = 0.0; pa = 0.0; ja = -1; done_part = part_frac <= 0
    tgt = entry + side * tgt_R * R if tgt_R > 0 else -1.0
    ptg = entry + side * part_R * R
    pv = 0.0; vv = 0.0
    for k in range(0, i + 1):
        tp = (h[k] + l[k] + c[k]) / 3; pv += tp * v[k]; vv += v[k]
    for j in range(i + 1, sqi):
        fav = (best - entry) * side
        if fav < 0: fav = 0.0
        tr = trail if j < t2 else trail2
        sl = entry - side * stop_R * R + side * tr * fav
        if tr > 0:
            sl = max(sl * side, (entry - side * stop_R * R) * side) * side  # never loosen
        if be_trig > 0 and fav >= be_trig * R: locked = True
        if locked:
            lk = entry + side * be_lock * R
            if side * lk > side * sl: sl = lk
        if chand > 0 and fav > 0:
            ch = best - side * chand * R
            if side * ch > side * sl: sl = ch
        if giveback > 0 and fav >= R:
            gb = entry + side * (1 - giveback) * fav
            if side * gb > side * sl: sl = gb
        # stop
        if side == 1 and l[j] <= sl:
            return pa, ja, fa, (o[j] if o[j] <= sl else sl), j, 1
        if side == -1 and h[j] >= sl:
            return pa, ja, fa, (o[j] if o[j] >= sl else sl), j, 1
        if not done_part:
            if (side == 1 and h[j] >= ptg) or (side == -1 and l[j] <= ptg):
                pa = (max(o[j], ptg) if side == 1 else min(o[j], ptg)); ja = j; fa = part_frac; done_part = True
        if tgt > 0:
            if (side == 1 and h[j] >= tgt) or (side == -1 and l[j] <= tgt):
                return pa, ja, fa, (max(o[j], tgt) if side == 1 else min(o[j], tgt)), j, 2
        if side == 1 and h[j] > best: best = h[j]
        if side == -1 and l[j] < best: best = l[j]
        tp = (h[j] + l[j] + c[j]) / 3; pv += tp * v[j]; vv += v[j]
        if tK > 0 and j == i + tK and j + 1 < sqi:
            if side * (c[j] - entry) < tR * R:
                return pa, ja, fa, o[j + 1], j + 1, 3
        if vwapx > 0 and j >= i + vwapx and vv > 0 and j + 1 < sqi:
            if side * (c[j] - pv / vv) < 0:
                return pa, ja, fa, o[j + 1], j + 1, 4
    return pa, ja, fa, o[sqi], sqi, 0

BASE = dict(stop_R=1.0, trail=0.5, tgt_R=2.0, be_trig=0, be_lock=0, chand=0, tK=0, tR=0, sq=SQ, part_R=0, part_frac=0,
            t2=999, trail2=0.5, vwapx=0, giveback=0)
KEYS = list(BASE)

_E = {}
def ents():
    if not _E:
        for sym, months in WANT.items():
            z = get(sym); act = np.isin(z["month"], list(months))
            _E[sym] = (z, entries(z["o"], z["h"], z["l"], act, 15, 0.03, SQ - 1))
    return _E

def sim(**kw):
    p = dict(BASE); p.update(kw); P = np.array([float(p[k]) for k in KEYS])
    rows = []
    for sym, (z, E) in ents().items():
        for d, side, i, e, R in E:
            qty = int(CAP * LEV // e)
            if qty <= 0: continue
            pa, ja, fa, pb, jb, why = manage(z["o"][d].astype(np.float64), z["h"][d].astype(np.float64), z["l"][d].astype(np.float64),
                                             z["c"][d].astype(np.float64), z["v"][d].astype(np.float64), side, i, e, R, P)
            qa = int(round(qty * fa)); qb = qty - qa
            g = side * (pb - e) * qb; ch = charges(side, e, pb, qb) if qb > 0 else 0.0
            if qa > 0:
                g += side * (pa - e) * qa; ch += charges(side, e, pa, qa)
            rows.append((z["dates"][d], sym, side, i, jb, e, pb, qty, why, g, ch, g - ch, g / (R * qty)))
    return pd.DataFrame(rows, columns=["date", "symbol", "side", "ei", "xi", "entry", "exit", "qty", "why", "gross", "charges", "net", "R"])

def summ(t, name):
    r = dict(rule=name)
    for lab, lo, hi in (("all", "2022-04", "2026-11"), ("tr", "2022-04", "2024-12"), ("te", "2025-01", "2026-11")):
        s = stats(t, lo, hi, cap=200_000)
        if lab == "all":
            r.update(trades=s["trades"], win=s["win"], pf=s["pf"], net_L=s["net_L"], ret=s["ret_yr"], sharpe=s["sharpe"], dd_k=s["maxdd_k"])
        else:
            r[f"ret_{lab}"] = s["ret_yr"]; r[f"pf_{lab}"] = s["pf"]
    y = t.groupby(t.date.str[:4]).net.sum() / 200_000 * 100
    for k, val in y.items(): r["y" + k] = round(val)
    return r
