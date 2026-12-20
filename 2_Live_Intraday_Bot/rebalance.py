"""Monthly stock pick and money weights.

For month M (data strictly before the 1st of M):
  1. From the 213-stock pool (universe.csv) keep stocks whose median daily turnover over the last 60 trading
     days is >= Rs 100 crore.
  2. Rank them by average daily range (high - low) / close over those 60 days. Take the top 10.
  3. Weight each pick by its own ORB result over the last 6 months: average R per trade (all its ORB trades),
     weight = max(avg R, 0) + 0.02, scaled so the 10 weights average 1, clipped to 0.25x - 2x.
Result: picks/YYYY-MM.json (read by the bot) and picks/YYYY-MM.csv (for you).

The bot runs this automatically on the first trading day of each month. By hand:
    python main.py rebalance            # current month
    python main.py rebalance 2027-01    # a given month (e.g. the evening before)
"""
import csv
import json
import logging
import time
from datetime import date, datetime, timedelta

import config as C
from orb_core import edge_weights, orb_day_R, select_stocks

log = logging.getLogger("orb.rebalance")


def universe():
    with open(C.UNIVERSE_FILE) as f:
        return [r["symbol"].strip() for r in csv.DictReader(f) if r["symbol"].strip()]


def picks_path(month):
    return C.PICKS_DIR / f"{month}.json"


def load_picks(month):
    p = picks_path(month)
    return json.loads(p.read_text()) if p.exists() else None


def month_start(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1)


def months_back(d, n):
    y, m = d.year, d.month - n
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


class Hist:
    """Rate-limited historical candles (Kite allows 3 requests a second)."""

    def __init__(self, kite):
        self.kite, self.last = kite, 0.0

    def get(self, token, frm, to, interval):
        for attempt in range(4):
            wait = 0.36 - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            try:
                return self.kite.historical_data(token, frm, to, interval)
            except Exception as e:  # noqa: BLE001
                if attempt == 3:
                    raise
                log.warning("history retry %s: %s", token, e)
                time.sleep(1 + attempt)


def minute_bars_by_day(rows):
    days = {}
    for r in rows:
        d = r["date"]
        days.setdefault(d.date(), []).append((d.hour * 60 + d.minute, r["open"], r["high"], r["low"], r["close"]))
    return days


def build(kite, instruments, month, progress=print):
    """instruments: {symbol: (token, tick)} for the pool. Returns the picks dict and writes the files."""
    start = month_start(month)
    to = datetime.combine(start - timedelta(days=1), datetime.min.time()).replace(hour=23, minute=59)
    frm = to - timedelta(days=130)
    h = Hist(kite)
    pool = [s for s in universe() if s in instruments]
    progress(f"Rebalance {month}: daily candles for {len(pool)} stocks ...")
    daily = {}
    for i, sym in enumerate(pool):
        try:
            rows = h.get(instruments[sym][0], frm, to, "day")
            daily[sym] = [(r["date"].date(), r["high"], r["low"], r["close"], r["volume"]) for r in rows
                          if r["date"].date() < start]
        except Exception as e:  # noqa: BLE001
            log.warning("daily candles failed for %s: %s", sym, e)
    top, ranked = select_stocks(daily, C.TOP_N, C.LOOKBACK_DAYS, C.MIN_TURNOVER_CR)
    if len(top) < C.TOP_N:
        progress(f"Only {len(top)} stocks pass the turnover filter")
    progress("Picks: " + ", ".join(r["symbol"] for r in top) + f". ORB results for the last {C.WEIGHT_LOOKBACK_MONTHS} months ...")

    # past ORB result of each pick, 1-minute candles in 60-day chunks (Kite's limit per request)
    wstart = months_back(start, C.WEIGHT_LOOKBACK_MONTHS)
    mean_r = {}
    for r in top:
        sym = r["symbol"]
        res = []
        a = datetime.combine(wstart, datetime.min.time())
        while a.date() < start:
            b = min(a + timedelta(days=59), to)
            try:
                rows = h.get(instruments[sym][0], a, b, "minute")
            except Exception as e:  # noqa: BLE001
                log.warning("minute candles failed for %s %s: %s", sym, a.date(), e)
                rows = []
            for d, bars in minute_bars_by_day(rows).items():
                if d < start:
                    x = orb_day_R(bars, C.BUFFER_FRAC, C.TARGET_R, C.STOP_R, C.TRAIL_FRAC)
                    if x is not None:
                        res.append(x)
            a = b + timedelta(days=1)
        r["orb_trades"] = len(res)
        r["orb_mean_R"] = sum(res) / len(res) if len(res) >= 20 else None
        mean_r[sym] = r["orb_mean_R"]
    w = edge_weights(mean_r, C.WEIGHT_BASE, C.WEIGHT_FLOOR, C.WEIGHT_CAP)
    for r in top:
        r["weight"] = round(w[r["symbol"]], 4)

    out = dict(month=month, built=datetime.now(C.IST).isoformat(timespec="seconds"),
               data_to=str(start - timedelta(days=1)), rules=dict(top_n=C.TOP_N, lookback=C.LOOKBACK_DAYS,
               min_turnover_cr=C.MIN_TURNOVER_CR, weight_months=C.WEIGHT_LOOKBACK_MONTHS),
               picks=top, next_10=[r["symbol"] for r in ranked[C.TOP_N:C.TOP_N + 10]])
    C.PICKS_DIR.mkdir(exist_ok=True)
    picks_path(month).write_text(json.dumps(out, indent=1, default=str))
    with open(C.PICKS_DIR / f"{month}.csv", "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["rank", "symbol", "range_pct_60d", "turnover_cr_60d", "price", "orb_trades_6m", "orb_mean_R_6m", "weight"])
        for r in top:
            wr.writerow([r["rank"], r["symbol"], round(r["range_pct"], 2), round(r["turnover_cr"], 1), r["price"],
                         r["orb_trades"], None if r["orb_mean_R"] is None else round(r["orb_mean_R"], 4), r["weight"]])
    progress(f"Saved {picks_path(month)}: " + ", ".join(f"{r['symbol']} {r['weight']:.2f}x" for r in top))
    return out
