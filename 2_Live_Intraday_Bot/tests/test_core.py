"""Unit + scenario tests. Run:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as C  # noqa: E402
from orb_core import (Levels, allocate, crossed_side, edge_weights, make_plan, orb_day_R, position_qty,  # noqa: E402
                      round_tick, select_stocks, trade_pnl)
from engine import Engine  # noqa: E402
from replay import FakeExchange  # noqa: E402


class Core(unittest.TestCase):
    def test_plan_and_filter(self):
        p, _ = make_plan(100, 102, 100, 0.03, 0.014)
        self.assertAlmostEqual(p.R, 2)
        self.assertAlmostEqual(p.long_trigger, 102.06)
        self.assertAlmostEqual(p.short_trigger, 99.94)
        self.assertIsNone(make_plan(100, 101, 100, 0.03, 0.014)[0])     # 1% range < 1.4%
        self.assertEqual(crossed_side(p, 102.06, 101), 1)
        self.assertEqual(crossed_side(p, 101, 99.9), -1)
        self.assertEqual(crossed_side(p, 103, 99), 2)

    def test_levels_trail(self):
        lv = Levels.from_fill(1, 102.06, 2, 1.0, 2.0)
        self.assertAlmostEqual(lv.init_stop, 100.06)
        self.assertAlmostEqual(lv.target, 106.06)
        lv.on_candle(104.06, 103)                 # +2 favourable -> stop +1
        self.assertAlmostEqual(lv.trail_stop(0.5), 101.06)
        lv.on_candle(103.5, 102)                  # never moves back
        self.assertAlmostEqual(lv.trail_stop(0.5), 101.06)
        s = Levels.from_fill(-1, 99.94, 2, 1.0, 2.0)
        s.on_candle(99, 98.94)
        self.assertAlmostEqual(s.trail_stop(0.5), 101.44)

    def test_qty_tick_pnl(self):
        self.assertEqual(position_qty(20000, 5, 102.06), 979)
        self.assertEqual(round_tick(100.03, 0.05, "down"), 100.0)
        self.assertEqual(round_tick(100.01, 0.05, "up"), 100.05)
        g, ch, net = trade_pnl(1, 100, 102, 1000)
        self.assertEqual(g, 2000)
        self.assertTrue(60 < ch < 100)   # ~Rs 83 on a 1 lakh round trip


class Money(unittest.TestCase):
    def test_weights(self):
        w = edge_weights({"A": 0.18, "B": 0.10, "C": -0.05, "D": None})
        self.assertAlmostEqual(sum(w.values()) / 4, 1.0)
        self.assertGreater(w["A"], w["B"])
        self.assertAlmostEqual(w["C"], w["D"])          # negative and unknown both get the floor/base
        self.assertGreaterEqual(min(w.values()), 0.25 - 1e-9)
        self.assertLessEqual(max(w.values()), 2.0 + 1e-3)

    def test_allocate_redistributes(self):
        # 10k total; C's share (1k) x5 = 5k cannot buy one 8k share -> skipped, its money to A and B
        alloc, skipped = allocate(10_000, {"A": 5, "B": 4, "C": 1}, {"A": 100, "B": 50, "C": 8_000}, {"A": 5, "B": 5, "C": 5})
        self.assertEqual(skipped, ["C"])
        self.assertAlmostEqual(alloc["A"], 10_000 * 5 / 9)
        self.assertAlmostEqual(sum(alloc.values()), 10_000)
        alloc, skipped = allocate(100, {"A": 1}, {"A": 1_000}, {"A": 5})
        self.assertEqual((alloc, skipped), ({}, ["A"]))

    def test_select(self):
        def bars(rng, turn_cr, n=60):
            c = 100.0
            return [(i, c * (1 + rng / 2), c * (1 - rng / 2), c, turn_cr * 1e7 / c) for i in range(n)]
        daily = {"WILD": bars(0.06, 150), "ILLIQ": bars(0.09, 50), "CALM": bars(0.02, 500), "NEW": bars(0.08, 300, 30)}
        top, ranked = select_stocks(daily, 2, 60, 100)
        self.assertEqual([r["symbol"] for r in top], ["WILD", "CALM"])   # ILLIQ fails turnover, NEW too short

    def test_orb_day_R(self):
        # range 100-102 (R=2), long at 102.06, runs to target 106.06 -> +2R
        b = [(555 + i, 101, 102, 100, 101) for i in range(15)]
        b += [(570, 101.5, 102.5, 101.4, 102.4), (571, 102.4, 104, 102.3, 103.9), (572, 104, 106.5, 103.8, 106)]
        self.assertAlmostEqual(orb_day_R(b), 2.0)
        self.assertIsNone(orb_day_R(b[:15]))


class Scenario(unittest.TestCase):
    """Drive the engine through one stock's day with a fake exchange."""

    def setUp(self):
        C.USE_MARKET_FILTER = False
        C.TRAIL_FRAC, C.TARGET_R = 0.5, 2.0   # scenarios below were written for the old exit (half trail, 2R)
        C.SQUAREOFF_FILE = Path(tempfile.mkdtemp()) / "SQUAREOFF"      # none unless a test writes one
        C.TICK_STALE_S = 10**9
        self.t = [datetime(2026, 11, 30, 9, 14, tzinfo=C.IST).timestamp()]
        self.ex = FakeExchange()
        d = tempfile.mkdtemp()
        self.e = Engine({"AAA": (1, 0.05)}, self.ex, lambda m, level="info": None,
                        Path(d) / "s.json", Path(d) / "t.csv", clock=lambda: self.t[0],
                        budgets={"AAA": 100_000}, max_daily_loss=10_000)

    def at(self, hh, mm, ss=0):
        self.t[0] = datetime(2026, 11, 30, hh, mm, ss, tzinfo=C.IST).timestamp()

    def pump(self):
        while self.ex.events:
            kind, d = self.ex.events.pop(0)
            if kind == "order":
                self.e.on_order(d)
            else:
                req, res, err, unc = d
                if req["kind"] == "orders":
                    self.e.on_orders_snapshot(res)
                elif req["kind"] != "positions":
                    self.e.on_api(req, res, err, unc)

    def tick(self, px, hh, mm, ss=0, ohlc=None):
        self.at(hh, mm, ss)
        self.ex.px["AAA"] = px
        self.ex.match("AAA")
        self.pump()
        self.e.on_tick(1, px, self.t[0], ohlc)
        self.pump()
        self.e.on_timer()
        self.pump()

    def opening(self):
        self.tick(100, 9, 15, 1, dict(open=100, high=100, low=100, close=99))
        self.tick(102, 9, 20, 0, dict(open=100, high=102, low=100, close=99))
        self.tick(101, 9, 29, 50, dict(open=100, high=102, low=100, close=99))
        self.tick(101, 9, 30, 3)
        st = self.e.s["AAA"]
        self.assertEqual(st.state, "ARMED")
        return st

    def test_long_trade_trail_and_target(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)                # breakout
        self.assertEqual(st.state, "OPEN")
        self.assertEqual(st.side, 1)
        self.assertAlmostEqual(st.stop, 100.1)    # 1R below the 102.1 fill
        self.tick(103.0, 9, 32, 10)
        self.tick(102.9, 9, 33, 5)                # closes 9:32 candle: best 103 (+0.9 = 0.45R) -> code stop moves
        self.assertAlmostEqual(st.code_stop, 100.55)
        self.assertEqual(st.mods, 1)              # +0.45R >= R/4 -> exchange stop moved too
        self.tick(106.2, 9, 40, 0)                # target 2R = 106.1
        self.assertEqual(st.state, "DONE")
        self.assertEqual(st.reason, "target")
        self.assertGreater(st.realized, 0)

    def test_pnl_report(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self.tick(103.1, 9, 35, 0)
        r = self.e.pnl_report()
        self.assertIn("open 1", r)
        self.assertIn("AAA LONG", r)
        self.assertAlmostEqual(self.e.day_pnl(), (103.1 - 102.1) * st.qty - 
                               __import__("orb_core").est_charges(102.1 * st.qty, 103.1 * st.qty), places=1)
        self.tick(106.2, 9, 40, 0)
        self.assertIn("closed 1 (1 won", self.e.pnl_report(final=True))

    def test_exchange_stop_fills(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self.tick(100.0, 9, 35, 0)                # through the 100.1 stop
        self.assertEqual(st.state, "DONE")
        self.assertLess(st.realized, 0)

    def test_code_trailing_stop_exit(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self.tick(102.5, 9, 32, 10)               # +0.4 = 0.2R: code stop moves, exchange stop stays
        self.tick(102.4, 9, 33, 1)
        self.assertAlmostEqual(st.code_stop, 100.3)
        self.assertEqual(st.mods, 0)
        self.tick(100.25, 9, 34, 0)
        self.assertEqual(st.state, "DONE")
        self.assertEqual(st.reason, "trail stop")

    def test_opposite_side_first_with_market_filter(self):
        C.USE_MARKET_FILTER = True
        self.e.set_prev_closes({"AAA": 99})       # 09:29 price 101 > 99: market up -> long only
        st = self.opening()
        self.tick(99.8, 9, 40, 0)                 # short trigger first
        self.assertEqual(st.state, "DONE")
        self.assertEqual(st.side, 0)

    def test_square_off_and_daily_loss(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self.tick(101.0, 15, 5, 0)
        self.tick(101.0, 15, 5, 5)
        self.assertEqual(st.state, "DONE")
        self.assertEqual(st.reason, "square-off")

    def test_daily_loss_halts(self):
        self.e.max_daily_loss = 500
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self.tick(101.5, 9, 32, 0)                # open loss ~ -587 incl. charges
        self.tick(101.5, 9, 32, 2)
        self.assertEqual(st.state, "DONE")
        self.assertIn("daily loss", self.e.halted)

    def test_stop_order_rejected_exits(self):
        st = self.opening()
        orig = self.ex.submit

        def reject_sl(req):
            if req["kind"] == "place" and req["params"].get("order_type") == "SL":
                self.ex.events.append(("api", (req, None, Exception("RMS: blocked"), False)))
                return
            orig(req)
        self.ex.submit = reject_sl
        self.tick(102.1, 9, 31, 5)
        self.assertEqual(st.state, "DONE")       # position closed straight away
        self.assertEqual(st.open_qty(), 0)

    def test_kill_switch(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        C.KILL_FILE = Path(tempfile.mkdtemp()) / "KILL"
        C.KILL_FILE.write_text("x")
        self.tick(102.2, 9, 32, 0)
        self.tick(102.2, 9, 32, 5)
        self.assertEqual(st.state, "DONE")
        self.assertTrue(self.e.halted)
        C.KILL_FILE.unlink()


    # ---------------------------------------------------------------- squaring off yourself
    def _sq_file(self, *lines):
        C.SQUAREOFF_FILE = Path(tempfile.mkdtemp()) / "SQUAREOFF"
        C.SQUAREOFF_FILE.write_text("".join(f"{x}\n" for x in lines))

    def _live_orders(self):
        return [o for o in self.ex.orders.values() if o["status"] in ("OPEN", "TRIGGER PENDING")]

    def test_manual_squareoff_all(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        self._sq_file("2026-11-29 ALL", "2026-11-30 ALL")      # yesterday's line is ignored
        self.tick(102.3, 9, 32, 0)
        self.tick(102.3, 9, 32, 2)
        self.assertEqual(st.state, "DONE")
        self.assertIn("manual square-off", st.reason)
        self.assertEqual(self._live_orders(), [])               # no stop left behind
        self.assertTrue(self.e.halted)

    def test_manual_squareoff_yesterday_ignored(self):
        st = self.opening()
        self._sq_file("2026-11-29 ALL")
        self.tick(102.1, 9, 31, 5)
        self.assertEqual(st.state, "OPEN")

    def test_manual_squareoff_one_stock(self):
        st = self.opening()
        self._sq_file("2026-11-30 AAA")
        self.tick(101.0, 9, 31, 0)                              # armed, no position yet
        self.assertEqual(st.state, "DONE")
        self.tick(102.5, 9, 32, 0)                              # breakout later: no trade
        self.assertEqual(st.qty, 0)
        self.assertFalse(self.e.halted)

    def test_closed_by_hand_in_kite(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        stop_oid = st.close_oid
        flat = {"net": [{"tradingsymbol": "AAA", "product": "MIS", "exchange": "NSE", "quantity": 0,
                         "sell_price": 102.8, "buy_price": 102.1, "pnl": 0}]}
        self.e.on_positions(flat)
        self.assertEqual(st.state, "OPEN")                      # one snapshot is not enough
        self.e.on_positions(flat)
        self.pump()
        self.assertEqual(st.state, "DONE")
        self.assertEqual(st.reason, "closed by you in Kite")
        self.assertAlmostEqual(st.closed_value / st.closed_qty, 102.8)
        self.assertEqual(self.ex.orders[stop_oid]["status"], "CANCELLED")
        self.assertEqual(self._live_orders(), [])
        n = len(self.ex.orders)
        self.tick(99.0, 9, 40, 0)                               # through the old stop: nothing new is sent
        self.assertEqual(len(self.ex.orders), n)

    def test_position_still_open_is_not_touched(self):
        st = self.opening()
        self.tick(102.1, 9, 31, 5)
        held = {"net": [{"tradingsymbol": "AAA", "product": "MIS", "exchange": "NSE", "quantity": st.qty, "pnl": 5}]}
        for _ in range(3):
            self.e.on_positions(held)
        self.assertEqual(st.state, "OPEN")


if __name__ == "__main__":
    unittest.main()
