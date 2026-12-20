"""Backtest chosen days with fresh Kite 1-minute candles and compare with what the bot actually did.

    .venv/bin/python backtest_days.py                       # 1-3 Dec 2026
    .venv/bin/python backtest_days.py 2026-12-04 2026-12-05 # any days (needs today's login)

Uses this month's picks (picks/YYYY-MM.json), the exact backtest rule (orb_core.orb_day_trade: range 09:15-09:29,
3% buffer, 1R stop trailed by half, 2R target, square-off 15:12 as in the research), real Zerodha charges, no
slippage. Quantity: the live bot's quantity when it traded that stock that day, otherwise the day's capital x 5 / 10.
Live trades come from logs/orb_live.log*. Writes logs/backtest_vs_live.csv. Places no orders.
"""
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import config as C
import rebalance
from auth import connect_existing
from orb_core import orb_day_trade, trade_pnl

LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}):\d{2},\d+ \w+\s+orb: (.*)$")


def read_live():
    """{(day, symbol): dict(side, qty, entry, exit, reason, net)} and {day: capital} from the bot's log files."""
    trades, capital = {}, {}
    files = sorted(C.LOG_DIR.glob("orb_live.log*"))
    for f in files:
        for line in f.read_text(errors="replace").splitlines():
            m = LINE.match(line)
            if not m:
                continue
            day, hhmm, msg = m.groups()
            if msg.startswith("Capital today Rs "):
                capital[day] = float(msg.split("Rs ")[1].split()[0].replace(",", ""))
            e = re.match(r"ENTRY (\S+) (BUY|SELL) (\d+) @ ([\d.]+)", msg)
            if e:
                sym, side, qty, px = e.groups()
                trades[(day, sym)] = dict(side=1 if side == "BUY" else -1, qty=int(qty), entry=float(px),
                                          entry_time=hhmm, exit=None, reason="still open / closed by Zerodha", net=None)
            x = re.match(r"EXIT (\S+) (.+?) @ ([\d.]+) \| net Rs (-?[\d,]+)", msg)
            if x and (day, x.group(1)) in trades:
                t = trades[(day, x.group(1))]
                t.update(exit=float(x.group(3)), reason=x.group(2), net=float(x.group(4).replace(",", "")),
                         exit_time=hhmm)
    return trades, capital


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def main():
    days = [date.fromisoformat(a) for a in sys.argv[1:]] or [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]
    kite, _, _ = connect_existing()
    picks = rebalance.load_picks(days[0].strftime("%Y-%m"))
    syms = [r["symbol"] for r in picks["picks"]]
    tokens = {i["tradingsymbol"]: i["instrument_token"] for i in kite.instruments("NSE") if i["tradingsymbol"] in syms}
    live, capital = read_live()
    h = rebalance.Hist(kite)
    rows, totals = [], {}
    for d in days:
        ds = d.isoformat()
        per_stock = capital.get(ds, 5000) * C.MAX_LEVERAGE / len(syms)
        for sym in syms:
            frm = datetime.combine(d, datetime.min.time()).replace(hour=9, minute=15)
            bars = rebalance.minute_bars_by_day(h.get(tokens[sym], frm, frm + timedelta(hours=6, minutes=20), "minute"))
            bars = bars.get(d, [])
            bt = orb_day_trade(bars, C.BUFFER_FRAC, C.TARGET_R, C.STOP_R, C.TRAIL_FRAC) if bars else None
            lv = live.get((ds, sym))
            r = dict(day=ds, symbol=sym)
            if bt:
                qty = lv["qty"] if lv else int(per_stock // bt["entry"])
                net = trade_pnl(bt["side"], bt["entry"], bt["exit"], qty)[2] if qty else 0.0
                r.update(bt_side="BUY" if bt["side"] == 1 else "SELL", bt_entry_time=hhmm(bt["entry_min"]),
                         bt_entry=round(bt["entry"], 2), bt_exit_time=hhmm(bt["exit_min"]), bt_exit=round(bt["exit"], 2),
                         bt_reason=bt["reason"], bt_R=round(bt["R"], 2), qty=qty, bt_net=round(net, 1))
            if lv:
                r.update(live_side="BUY" if lv["side"] == 1 else "SELL", live_entry_time=lv["entry_time"],
                         live_entry=lv["entry"], live_exit=lv["exit"], live_reason=lv["reason"], live_net=lv["net"])
            if bt or lv:
                same = bool(bt and lv and r["bt_side"] == r["live_side"])
                r["match"] = ("same side" if same else "backtest only" if bt and not lv
                              else "live only" if lv and not bt else "opposite side")
                rows.append(r)
        t = totals.setdefault(ds, [0.0, 0.0, 0, 0])
        for r in rows:
            if r["day"] == ds:
                t[0] += r.get("bt_net") or 0
                t[1] += r.get("live_net") or 0
                t[2] += 1 if "bt_side" in r else 0
                t[3] += 1 if "live_side" in r else 0

    print(f"{'day':10s} {'stock':11s} {'BACKTEST':38s} | {'LIVE':38s} | note")
    for r in rows:
        bt = (f"{r['bt_side']:4s} {r['bt_entry_time']} {r['bt_entry']:>8} -> {r['bt_exit']:>8} {r['bt_reason'][:10]:10s} "
              f"{r['bt_net']:+6.0f}") if "bt_side" in r else "no trade"
        lv = (f"{r['live_side']:4s} {r['live_entry_time']} {r['live_entry']:>8} -> {str(r['live_exit']):>8} "
              f"{r['live_reason'][:10]:10s} {(r['live_net'] or 0):+6.0f}") if "live_side" in r else "no trade"
        print(f"{r['day']:10s} {r['symbol']:11s} {bt:38s} | {lv:38s} | {r['match']}")
    print()
    for ds, (b, l_, nb, nl) in totals.items():
        print(f"{ds}: backtest {nb} trades Rs {b:+.0f}   |   live {nl} trades Rs {l_:+.0f}")
    print(f"TOTAL: backtest Rs {sum(t[0] for t in totals.values()):+.0f}   |   live Rs {sum(t[1] for t in totals.values()):+.0f}")
    out = C.LOG_DIR / "backtest_vs_live.csv"
    keys = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 99)
    with out.open("w") as f:
        f.write(",".join(keys) + "\n")
        for r in rows:
            f.write(",".join(str(r.get(k, "")) for k in keys) + "\n")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
