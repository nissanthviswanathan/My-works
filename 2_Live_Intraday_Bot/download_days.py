"""Download 1-minute candles for this month's 10 stocks on chosen days to data/minute_<first>_<last>.csv.

    .venv/bin/python download_days.py 2026-12-01 2026-12-02 2026-12-03 2026-12-04

Needs today's Zerodha login. Places no orders.
"""
import sys
from datetime import date, datetime, timedelta

import config as C
import rebalance
from auth import connect_existing


def main():
    days = [date.fromisoformat(a) for a in sys.argv[1:]]
    if not days:
        print(__doc__)
        return 1
    kite, _, _ = connect_existing()
    picks = rebalance.load_picks(days[0].strftime("%Y-%m"))
    syms = [r["symbol"] for r in picks["picks"]]
    tokens = {i["tradingsymbol"]: i["instrument_token"] for i in kite.instruments("NSE") if i["tradingsymbol"] in syms}
    h = rebalance.Hist(kite)
    out_dir = C.WORK_DIR / "data"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"minute_{days[0]}_{days[-1]}.csv"
    n = 0
    with out.open("w") as f:
        f.write("symbol,datetime,open,high,low,close,volume\n")
        for d in days:
            frm = datetime.combine(d, datetime.min.time()).replace(hour=9, minute=15)
            for sym in syms:
                rows = h.get(tokens[sym], frm, frm + timedelta(hours=6, minutes=20), "minute")
                for r in rows:
                    f.write(f"{sym},{r['date']:%Y-%m-%d %H:%M},{r['open']},{r['high']},{r['low']},{r['close']},{r['volume']}\n")
                    n += 1
                print(f"{d} {sym}: {len(rows)} candles")
    print(f"Saved {n} candles to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
