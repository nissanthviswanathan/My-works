import exits, pandas as pd, sys
from multiprocessing import Pool
exits.ents()
SQ = int(sys.argv[1])
G = [("base (live): stop 1R, trail 0.5, target 2R", {})]
for s in (0.6, 0.7, 0.75, 0.8, 0.9, 1.0):
    for tr in (0.5, 0.6, 0.75, 0.9):
        for tg in (2, 3, 0):
            G.append((f"stop {s}R, trail {tr}, target {tg or 'none'}", dict(stop_R=s, trail=tr, tgt_R=tg)))
for s in (0.75, 1.0):
    for t2, lab in ((120, "11:15"), (165, "12:00")):
        for tr2 in (0.75, 1.0):
            for tg in (2, 0):
                G.append((f"stop {s}R, trail 0.5 then {tr2} after {lab}, target {tg or 'none'}", dict(stop_R=s, t2=t2, trail2=tr2, tgt_R=tg)))
for s in (0.75, 1.0):
    for vx in (90, 120, 150, 180):
        for tg in (2, 0):
            G.append((f"stop {s}R, trail 0.5, VWAP cross after {vx} min, target {tg or 'none'}", dict(stop_R=s, vwapx=vx, tgt_R=tg)))
def one(g):
    kw = dict(g[1]); kw["sq"] = SQ
    return exits.summ(exits.sim(**kw), g[0])
if __name__ == "__main__":
    with Pool(4) as p: r = p.map(one, G)
    df = pd.DataFrame(r).sort_values("ret_tr", ascending=False)
    df.to_csv(f"grid2_sq{SQ}.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print(df.drop(columns=["pf_tr", "pf_te"]).head(30).to_string(index=False))
    print(df[df.rule.str.startswith("base")].drop(columns=["pf_tr", "pf_te"]).to_string(index=False))
