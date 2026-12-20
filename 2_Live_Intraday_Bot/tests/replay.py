"""Replay historical 1-min candles through the LIVE engine with a fake exchange, and compare
its trades with the backtest engine (orb_backtest.py) on the same data.

Usage: python tests/replay.py <dir with SYMBOL.csv(.gz)> [path/to/orb_backtest.py]
Each candle becomes ticks: open, then low/high (low first on up-candles, like the backtest's
stop-first rule), then close, with in-between prices so triggers are crossed realistically.
"""
import glob
import gzip
import importlib.util
import itertools
import logging
import os
import sys
from datetime import datetime

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import config as C  # noqa: E402
from engine import Engine  # noqa: E402

C.TICK_STALE_S = 10**9


class FakeExchange:
    def __init__(self):
        self.orders, self.ids, self.events, self.px = {}, itertools.count(1000), [], {}

    def submit(self, req):
        k, p = req["kind"], dict(req.get("params") or {})
        if k == "orders":
            self.events.append(("api", (req, [dict(o) for o in self.orders.values()], None, False)))
            return
        if k == "positions":
            self.events.append(("api", (req, {"net": []}, None, False)))
            return
        if k == "place":
            oid = str(next(self.ids))
            o = dict(order_id=oid, tradingsymbol=p["tradingsymbol"], transaction_type=p["transaction_type"],
                     quantity=p["quantity"], order_type=p["order_type"], price=p.get("price"),
                     trigger_price=p.get("trigger_price"), tag=p.get("tag"), filled_quantity=0, average_price=0,
                     status="TRIGGER PENDING" if p["order_type"] == "SL" else "OPEN", triggered=False)
            if o["order_type"] == "SL":
                px = self.px[o["tradingsymbol"]]
                bad = px <= o["trigger_price"] if o["transaction_type"] == "SELL" else px >= o["trigger_price"]
                if bad:
                    self.events.append(("api", (req, None, Exception("trigger crosses ltp"), False)))
                    return
            self.orders[oid] = o
            self.events.append(("api", (req, oid, None, False)))
            self.events.append(("order", dict(o)))
            self.match(o["tradingsymbol"])
            return
        o = self.orders[p["order_id"]]
        if o["status"] in ("COMPLETE", "CANCELLED", "REJECTED"):
            self.events.append(("api", (req, None, Exception(f"order is {o['status']}"), False)))
            return
        if k == "modify":
            for f in ("price", "trigger_price", "order_type", "quantity"):
                if f in p:
                    o[f] = p[f]
            if o["order_type"] == "LIMIT":
                o["status"] = "OPEN"
            self.events.append(("api", (req, p["order_id"], None, False)))
            self.events.append(("order", dict(o)))
            self.match(o["tradingsymbol"])
        elif k == "cancel":
            o["status"] = "CANCELLED"
            self.events.append(("api", (req, p["order_id"], None, False)))
            self.events.append(("order", dict(o)))

    def match(self, sym):
        px = self.px.get(sym)
        for o in self.orders.values():
            if o["tradingsymbol"] != sym or o["status"] not in ("OPEN", "TRIGGER PENDING"):
                continue
            buy = o["transaction_type"] == "BUY"
            if o["status"] == "TRIGGER PENDING":
                if (buy and px >= o["trigger_price"]) or (not buy and px <= o["trigger_price"]):
                    o["status"] = "OPEN"
                else:
                    continue
            if (buy and px <= o["price"]) or (not buy and px >= o["price"]):
                o.update(status="COMPLETE", filled_quantity=o["quantity"], average_price=px)
                self.events.append(("order", dict(o)))


def load(path):
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt") as f:
        df = pd.read_csv(f, usecols=["timestamp", "open", "high", "low", "close"])
    df["ts"] = pd.to_datetime(df.timestamp.str[:19]).dt.tz_localize(C.IST)
    df["date"] = df.ts.dt.date
    return df


def path_prices(o, h, l, c, n=6):
    pts = [o, l, h, c] if c >= o else [o, h, l, c]
    out = [o]
    for a, b in zip(pts, pts[1:]):
        out += [a + (b - a) * i / n for i in range(1, n + 1)]
    return out


def replay(data_dir):
    files = sorted(glob.glob(os.path.join(data_dir, "*.csv*")))
    data = {os.path.basename(f).split(".")[0]: load(f) for f in files}
    syms = list(data)
    insts = {s: (i + 1, 0.05) for i, s in enumerate(syms)}
    days = sorted(set().union(*[set(d.date) for d in data.values()]))
    prev_close = {}
    all_trades = []
    for di, day in enumerate(days):
        if di % 10 == 0:
            print("day", di, day, flush=True)
        clock = [datetime.combine(day, C.RANGE_START, C.IST).timestamp() - 600]
        ex = FakeExchange()
        trades = []
        tf = f"/tmp/replay_trades_{os.getpid()}.csv"
        if os.path.exists(tf):
            os.remove(tf)
        from pathlib import Path
        eng = Engine(insts, ex, lambda m, level="info": None, Path(f"/tmp/replay_state_{os.getpid()}.json"),
                     Path(tf), clock=lambda: clock[0], budgets={s: 100_000 for s in syms}, max_daily_loss=10**12)
        ticks = []
        for s in syms:
            g = data[s][data[s].date == day]
            if not len(g):
                continue
            dh, dl, do = -1e18, 1e18, g.open.iloc[0]
            for r in g.itertuples():
                t0 = r.ts.timestamp()
                pts = path_prices(r.open, r.high, r.low, r.close)
                for k, p in enumerate(pts):
                    dh, dl = max(dh, p), min(dl, p)
                    ticks.append((t0 + 1 + 58 * k / len(pts), s, p, dict(open=do, high=dh, low=dl, close=prev_close.get(s, 0))))
            prev_close[s] = g.close.iloc[-1]
        ticks.sort(key=lambda x: x[0])
        eng.set_prev_closes({s: t[3]["close"] for t in ticks for s in [t[1]]})
        last_timer = ticks[0][0] - 2 if ticks else 0

        def pump():
            while ex.events:
                kind, d = ex.events.pop(0)
                if kind == "order":
                    eng.on_order(d)
                else:
                    req, res, err, unc = d
                    if req["kind"] == "orders":
                        eng.on_orders_snapshot(res)
                    elif req["kind"] == "positions":
                        eng.on_positions(res)
                    else:
                        eng.on_api(req, res, err, unc)
        for ts, s, p, ohlc in ticks:
            while last_timer + 1 < ts:   # run timers each simulated second
                last_timer += 1
                if last_timer > ts - 5 or int(last_timer) % 5 == 0:
                    clock[0] = last_timer
                    eng.on_timer()
                    pump()
            clock[0] = ts
            ex.px[s] = p
            ex.match(s)
            pump()
            eng.on_tick(insts[s][0], p, ts, ohlc)
            pump()
            if eng.finished:
                break
        for k in range(600):
            if eng.finished:
                break
            clock[0] += 1
            eng.on_timer()
            pump()
        if os.path.exists(tf):
            t = pd.read_csv(tf)
            all_trades.append(t)
        stuck = [x.symbol for x in eng.open_positions()]
        if stuck:
            print("!! open positions left on", day, stuck)
    return pd.concat(all_trades) if all_trades else pd.DataFrame()


def backtest(data_dir, bt_path):
    spec = importlib.util.spec_from_file_location("bt", bt_path)
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    out = []
    for f in sorted(glob.glob(os.path.join(data_dir, "*.csv*"))):
        sym = os.path.basename(f).split(".")[0]
        df = load(f)
        tmp = f"/tmp/{sym}_minutes_x.csv"
        df[["timestamp", "open", "high", "low", "close"]].to_csv(tmp, index=False)
        _, tr, _ = bt.backtest_stock(tmp)
        os.remove(tmp)
        opens = df.groupby("date").open.first()
        for t in tr:
            t["range_pct"] = t["range"] / opens[t["date"]]
            t["symbol"] = sym
        out += tr
    d = pd.DataFrame(out)
    d = d[d.range_pct >= C.MIN_RANGE_PCT]
    if C.USE_MARKET_FILTER:
        # same market move the live engine sees: mean over these stocks of 09:29 close / prev close - 1
        mv = []
        for f in sorted(glob.glob(os.path.join(data_dir, "*.csv*"))):
            df = load(f)
            pc = df.groupby("date").close.last().shift(1)
            c929 = df[df.ts.dt.strftime("%H:%M") < "09:30"].groupby("date").close.last()
            mv.append(c929 / pc - 1)
        mkt = pd.concat(mv, axis=1).mean(axis=1)
        side = d.side.map({"BUY": 1, "SELL": -1})
        d = d[(d.date.map(mkt) * side) > 0]
    return d


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    live = replay(sys.argv[1])
    live["date"] = live.date.astype(str)
    print(f"LIVE engine: {len(live)} trades, gross Rs {live.gross.sum():,.0f}, net Rs {live.net.sum():,.0f}")
    print(live.reason.value_counts().to_string())
    if len(sys.argv) > 2:
        b = backtest(sys.argv[1], sys.argv[2])
        b["date"] = b.date.astype(str)
        print(f"\nBACKTEST: {len(b)} trades, gross Rs {b.gross_pnl.sum():,.0f}")
        print(b.exit_reason.value_counts().to_string())
        m = live.merge(b, on=["date", "symbol"], how="outer", indicator=True, suffixes=("", "_bt"))
        print("\nmatch:", m._merge.value_counts().to_dict())
        both = m[m._merge == "both"]
        print("same side:", (both.side == both.side_bt).mean().round(3),
              "| entry diff median %:", ((both.entry - both.entry_bt).abs() / both.entry_bt * 100).median().round(4),
              "| gross live vs bt on matched:", round(both.gross.sum()), round(both.gross_pnl.sum()))
        print("same exit type:", (both.reason.str.replace("trail stop", "trail_stop").str.replace("square-off", "square_off")
                                  == both.exit_reason).mean().round(3))
        print(m[m._merge != "both"][["date", "symbol", "side", "side_bt", "reason", "exit_reason", "_merge"]].head(20).to_string())
        both.to_csv("/tmp/replay_matched.csv", index=False)
