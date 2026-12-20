import exits, pandas as pd, itertools
from multiprocessing import Pool
exits.ents()
G = [("base: stop 1R, trail half, target 2R", {})]
for tr in (0, 0.25, 0.75, 1.0):
    for tg in (2, 0):
        G.append((f"trail {tr}, target {tg or 'none'}R", dict(trail=tr, tgt_R=tg)))
G.append(("trail 0.5, no target", dict(tgt_R=0)))
G.append(("trail 0.5, target 3R", dict(tgt_R=3)))
for s in (0.5, 0.75, 1.25):
    G.append((f"initial stop {s}R", dict(stop_R=s)))
for bt in (0.5, 0.75, 1.0, 1.5):
    for bl in (0, 0.1, 0.25, 0.5):
        if bl >= bt: continue
        for tg in (2, 0):
            G.append((f"lock {bl}R after +{bt}R, target {tg or 'none'}", dict(be_trig=bt, be_lock=bl, tgt_R=tg)))
for ch in (0.5, 0.75, 1.0, 1.5):
    for tg in (2, 0):
        G.append((f"chandelier {ch}R from best, target {tg or 'none'}", dict(chand=ch, tgt_R=tg)))
for gb in (0.3, 0.4, 0.5):
    for tg in (2, 0):
        G.append((f"giveback {int(gb*100)}% of open profit after 1R, target {tg or 'none'}", dict(giveback=gb, tgt_R=tg)))
for k in (15, 30, 45, 60, 90, 120):
    for r in (0, 0.25, 0.5):
        G.append((f"time stop: out at {k} min if < {r}R", dict(tK=k, tR=r)))
for lab, sq in (("11:15", 120), ("12:00", 165), ("13:00", 225), ("14:00", 285), ("14:30", 315), ("15:00", 345)):
    G.append((f"square-off {lab}", dict(sq=sq)))
    G.append((f"square-off {lab}, no target", dict(sq=sq, tgt_R=0)))
for pr in (0.5, 1.0, 1.5):
    for tg in (0, 3):
        G.append((f"book half at {pr}R, rest target {tg or 'none'}", dict(part_R=pr, part_frac=0.5, tgt_R=tg)))
for lab, t2 in (("11:15", 120), ("12:30", 195), ("13:30", 255)):
    for tr2 in (0.75, 1.0):
        G.append((f"trail {tr2} after {lab}", dict(t2=t2, trail2=tr2)))
for vx in (15, 30, 60, 120):
    G.append((f"VWAP close-cross exit after {vx} min", dict(vwapx=vx)))
def one(g):
    return exits.summ(exits.sim(**g[1]), g[0])
if __name__ == "__main__":
    with Pool(4) as p: r = p.map(one, G)
    df = pd.DataFrame(r).sort_values("ret", ascending=False)
    df.to_csv("grid1.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print(df.drop(columns=["pf_tr", "pf_te"]).to_string(index=False))
