import exits, pandas as pd
from multiprocessing import Pool
exits.ents()
G = [("base", {}, 350)]
for s in (0.9, 1.0, 1.1):
    for tr in (0.7, 0.8, 0.9, 1.0):
        for tg in (2, 2.5, 3, 4, 0):
            G.append((f"stop {s}R, trail {tr}, target {tg or 'none'}", dict(stop_R=s, trail=tr, tgt_R=tg), 350))
G += [("base @15:12", {}, 357), ("stop 1R trail 0.9 tgt 3 @15:12", dict(trail=0.9, tgt_R=3), 357)]
def one(g):
    kw = dict(g[1]); kw["sq"] = g[2]
    return exits.summ(exits.sim(**kw), g[0])
if __name__ == "__main__":
    with Pool(4) as p: r = p.map(one, G)
    df = pd.DataFrame(r); df.to_csv("grid3.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_rows", 300)
    print(df[["rule","pf","ret","sharpe","dd_k","ret_tr","ret_te","y2022","y2023","y2024","y2025","y2026"]].to_string(index=False))
