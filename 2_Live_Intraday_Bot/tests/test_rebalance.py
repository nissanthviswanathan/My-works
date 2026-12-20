"""Monthly rebalance and morning money split against a fake Kite. Run: python -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config as C  # noqa: E402
import rebalance  # noqa: E402


class FakeKite:
    """Daily candles: stock i has range (2+i)% and turnover 150 cr (stock 0 only 50 cr).
    1-minute candles: a clean +2R long breakout every day for even stocks, a -1R loser for odd ones."""

    def __init__(self, n=14):
        self.syms = [f"S{i}" for i in range(n)]

    def historical_data(self, token, frm, to, interval):
        i = token
        out = []
        d = frm
        while d <= to:
            if d.weekday() < 5:
                if interval == "day":
                    c = 100.0
                    rng = (2 + i) / 100
                    vol = (50 if i == 0 else 150) * 1e7 / c
                    out.append(dict(date=d.replace(tzinfo=C.IST), open=c, high=c * (1 + rng / 2), low=c * (1 - rng / 2), close=c, volume=vol))
                else:
                    base = d.replace(hour=9, minute=15, tzinfo=C.IST)
                    for k in range(15):
                        out.append(dict(date=base + timedelta(minutes=k), open=101, high=102, low=100, close=101))
                    if i % 2 == 0:
                        path = [(101.5, 102.5, 101.4, 102.4), (102.4, 104, 102.3, 103.9), (104, 106.5, 103.8, 106)]
                    else:
                        path = [(101.5, 102.5, 101.4, 102.2), (102.2, 102.3, 99.9, 100)]
                    for k, (o, h, l, c) in enumerate(path):
                        out.append(dict(date=base + timedelta(minutes=15 + k), open=o, high=h, low=l, close=c))
            d += timedelta(days=1)
        return out

    def margins(self, seg):
        return {"net": 100_000}

    def ltp(self, keys):
        return {k: {"last_price": 100.0 if k != "NSE:S13" else 30_000.0} for k in keys}

    def order_margins(self, req):
        return [dict(tradingsymbol=r["tradingsymbol"], total=r["price"] / (2.5 if r["tradingsymbol"] == "S12" else 5)) for r in req]


class Rebalance(unittest.TestCase):
    def test_build_and_split(self):
        tmp = Path(tempfile.mkdtemp())
        C.PICKS_DIR = tmp / "picks"
        C.UNIVERSE_FILE = tmp / "u.csv"
        kite = FakeKite()
        C.UNIVERSE_FILE.write_text("symbol\n" + "\n".join(kite.syms) + "\n")
        rebalance.Hist.get = lambda self, tok, a, b, iv: kite.historical_data(tok, a, b, iv)   # no rate-limit sleeps
        inst = {s: (i, 0.05) for i, s in enumerate(kite.syms)}
        out = rebalance.build(kite, inst, "2026-12", progress=lambda m: None)
        picks = [r["symbol"] for r in out["picks"]]
        # S0 fails turnover; the 10 widest ranges of the rest are S13..S4
        self.assertEqual(picks, [f"S{i}" for i in range(13, 3, -1)])
        w = {r["symbol"]: r["weight"] for r in out["picks"]}
        self.assertGreater(w["S12"], w["S11"])            # winners get more money than losers
        self.assertAlmostEqual(sum(w.values()) / 10, 1, places=3)
        self.assertTrue((C.PICKS_DIR / "2026-12.csv").exists())
        self.assertEqual(rebalance.load_picks("2026-12")["picks"][0]["symbol"], "S13")

        sys.modules.pop("main", None)
        import main
        C.CAPITAL_LIMIT = None
        lev = lambda s: 2.5 if s == "S12" else 5    # noqa: E731
        # equal money (default): all 10 share Rs 97,000 margin equally (9,700 x 5 buys one Rs 30,000 share)
        C.EQUAL_WEIGHTS, C.MARGIN_PER_STOCK = True, None
        budgets, capital, skipped, lines = main.money_split(kite, lambda *a, **k: None, out, inst)
        self.assertAlmostEqual(capital, 97_000)
        self.assertEqual(skipped, [])
        for s, b in budgets.items():
            self.assertAlmostEqual(b / lev(s), 9_700)
        # fixed Rs 5k per stock -> capital 50k; 5k x 5 can't buy S13 (Rs 30,000), its 5k goes to the other 9
        C.MARGIN_PER_STOCK = 5_000
        budgets, capital, skipped, _ = main.money_split(kite, lambda *a, **k: None, out, inst)
        self.assertAlmostEqual(capital, 50_000)
        self.assertIn("S13", skipped)
        self.assertAlmostEqual(sum(b / lev(s) for s, b in budgets.items()), 50_000)
        # weighted by past ORB result
        C.EQUAL_WEIGHTS, C.MARGIN_PER_STOCK = False, None
        budgets, capital, skipped, _ = main.money_split(kite, lambda *a, **k: None, out, inst)
        self.assertIn("S13", skipped)                     # its weighted share is too small for one share
        self.assertAlmostEqual(sum(b / lev(s) for s, b in budgets.items()), 97_000)
        self.assertLess(budgets["S12"] / w["S12"], budgets["S10"] / w["S10"])   # S12 only 2.5x leverage
        C.EQUAL_WEIGHTS = True


if __name__ == "__main__":
    unittest.main()
