# Convert each stock's 1-min CSV into a (days x 375) grid of O,H,L,C,V (09:15..15:29), forward-filled.
import sys, os, numpy as np, pandas as pd
from multiprocessing import Pool
SRC = "raw_1min/"
OUT = "data/"
END = "2026-11-17"
def conv(fn):
    sym = fn[:-7]
    df = pd.read_csv(SRC + fn, usecols=[0,1,2,3,4,5])
    ts = df.timestamp.str
    df["date"] = ts[:10]; df = df[df.date <= END]
    m = ts[11:13].astype(int) * 60 + ts[14:16].astype(int) - 555
    df["m"] = m; df = df[(df.m >= 0) & (df.m < 375)]
    dates = np.array(sorted(df.date.unique()))
    di = np.searchsorted(dates, df.date.values)
    arr = np.full((5, len(dates), 375), np.nan, np.float64)
    for k, col in enumerate(["open", "high", "low", "close", "volume"]):
        arr[k, di, df.m.values] = df[col].values
    cnt = (~np.isnan(arr[3])).sum(1)
    # forward fill prices; missing minute = flat bar at previous close, volume 0
    c = pd.DataFrame(arr[3]).ffill(axis=1).bfill(axis=1).values
    for k in range(3):
        arr[k] = np.where(np.isnan(arr[k]), c if k else c, arr[k])
    arr[3] = c; arr[4] = np.nan_to_num(arr[4])
    np.savez(OUT + sym + ".npz", o=arr[0].astype(np.float32), h=arr[1].astype(np.float32), l=arr[2].astype(np.float32),
             c=arr[3].astype(np.float32), v=arr[4].astype(np.float32), dates=dates, cnt=cnt)
    return sym, len(dates)
if __name__ == "__main__":
    fs = sorted(f for f in os.listdir(SRC) if f.endswith(".csv.gz"))
    with Pool(4) as p:
        r = p.map(conv, fs)
    print(len(r), r[:3])
