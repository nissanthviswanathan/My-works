"""Pure ORB maths. No broker or network code here, so it can be unit-tested and replayed."""
import math
from dataclasses import dataclass


def round_tick(price, tick, mode="nearest"):
    """Round a price to the instrument tick. mode: 'down', 'up' or 'nearest'."""
    if tick <= 0:
        raise ValueError("bad tick size")
    units = price / tick
    if mode == "down":
        n = math.floor(units + 1e-9)
    elif mode == "up":
        n = math.ceil(units - 1e-9)
    else:
        n = round(units)
    return round(n * tick, 4)


@dataclass
class Plan:
    """What a stock may do today, fixed at 09:30."""
    rh: float
    rl: float
    R: float
    long_trigger: float
    short_trigger: float
    range_pct: float
    allowed: int          # 0 = both sides, 1 = long only, -1 = short only (market filter)


def make_plan(day_open, rh, rl, buffer_frac, min_range_pct, market_side=0):
    """Return (Plan, None) or (None, reason)."""
    if not day_open or not rh or not rl or day_open <= 0:
        return None, "no opening data"
    R = rh - rl
    if R <= 0:
        return None, "zero range"
    pct = R / day_open
    if pct < min_range_pct:
        return None, f"range {pct*100:.2f}% < {min_range_pct*100:.2f}%"
    return Plan(rh, rl, R, rh + buffer_frac * R, rl - buffer_frac * R, pct, market_side), None


def crossed_side(plan, price_hi, price_lo):
    """Which trigger the price range [lo, hi] touched: 1, -1, 0 (none) or 2 (both)."""
    up = price_hi is not None and price_hi >= plan.long_trigger
    dn = price_lo is not None and price_lo <= plan.short_trigger
    if up and dn:
        return 2
    return 1 if up else (-1 if dn else 0)


def position_qty(capital, leverage, price):
    if price <= 0:
        return 0
    return int(capital * leverage // price)


@dataclass
class Levels:
    side: int
    entry: float
    R: float
    init_stop: float
    target: float
    best: float          # best price on completed candles after the entry candle

    @classmethod
    def from_fill(cls, side, entry, R, stop_r, target_r):
        return cls(side, entry, R, entry - side * stop_r * R, entry + side * target_r * R, entry)

    def on_candle(self, high, low):
        """Feed a completed 1-min candle that is after the entry candle."""
        if self.side == 1:
            self.best = max(self.best, high)
        else:
            self.best = min(self.best, low)

    def trail_stop(self, trail_frac):
        fav = max(0.0, self.side * (self.best - self.entry))
        return self.init_stop + self.side * trail_frac * fav

    def target_hit(self, price):
        return self.side * (price - self.target) >= 0

    def stop_hit(self, price, stop):
        return self.side * (price - stop) <= 0


def est_charges(buy_value, sell_value):
    """Zerodha intraday equity charges (approx., 2025 rates)."""
    brok = min(20.0, 0.0003 * buy_value) + min(20.0, 0.0003 * sell_value)
    stt = 0.00025 * sell_value
    exch = 0.0000297 * (buy_value + sell_value)
    sebi = 0.000001 * (buy_value + sell_value)
    stamp = 0.00003 * buy_value
    gst = 0.18 * (brok + exch + sebi)
    return round(brok + stt + exch + sebi + stamp + gst, 2)


def trade_pnl(side, entry, exit_px, qty):
    buy, sell = (entry, exit_px) if side == 1 else (exit_px, entry)
    gross = side * (exit_px - entry) * qty
    ch = est_charges(buy * qty, sell * qty)
    return round(gross, 2), ch, round(gross - ch, 2)


# ====================================================================== monthly stock pick
def select_stocks(daily, top_n, lookback, min_turnover_cr):
    """daily: {symbol: [(date, high, low, close, volume), ...] sorted, ALL before the month starts}.
    Keep stocks whose median daily turnover (close x volume) over the last `lookback` days is >= min_turnover_cr
    crore, rank by average daily range (high-low)/close over the same days, return the top N as dicts."""
    rows = []
    for sym, bars in daily.items():
        last = [b for b in bars if b[3] and b[3] > 0][-lookback:]
        if len(last) < int(lookback * 0.8):          # same minimum history as the research (48 of 60 days)
            continue
        rng = sum((h - l) / c for _, h, l, c, _ in last) / len(last)
        turns = sorted(c * v / 1e7 for _, _, _, c, v in last)
        n = len(turns)
        med = turns[n // 2] if n % 2 else (turns[n // 2 - 1] + turns[n // 2]) / 2
        rows.append(dict(symbol=sym, range_pct=rng * 100, turnover_cr=med, price=last[-1][3]))
    liquid = [r for r in rows if r["turnover_cr"] >= min_turnover_cr]
    liquid.sort(key=lambda r: -r["range_pct"])
    for i, r in enumerate(liquid, 1):
        r["rank"] = i
    return liquid[:top_n], liquid


# ====================================================================== ORB result of one day (same rules as the backtest)
def orb_day_trade(bars, buffer_frac=0.03, target_r=2.0, stop_r=1.0, trail=0.5, or_end=570, last_entry=911,
                  square_off=912):
    """bars: list of (minute_of_day, open, high, low, close) for one day, sorted.
    Returns the backtest trade as a dict (side, entry, exit, reason, R, entry_min, exit_min, range) or None.
    Mirrors orb_backtest.py."""
    orb = [b for b in bars if 555 <= b[0] < or_end]
    if len(orb) < 10:
        return None
    rh, rl = max(b[2] for b in orb), min(b[3] for b in orb)
    R = rh - rl
    if R <= 0:
        return None
    lt, st = rh + buffer_frac * R, rl - buffer_frac * R
    i = None
    for k, b in enumerate(bars):
        if or_end <= b[0] <= last_entry and (b[2] >= lt or b[3] <= st):
            i = k
            break
    if i is None:
        return None
    m, o, h, l, c = bars[i]
    if h >= lt and l <= st:
        if o >= lt:
            side = 1
        elif o <= st:
            side = -1
        else:
            return None
    else:
        side = 1 if h >= lt else -1
    entry_min = m
    entry = max(lt, o) if side == 1 else min(st, o)
    target = entry + side * target_r * R
    init_sl = entry - side * stop_r * R
    best = entry
    exit_px, reason, exit_min = None, "", None
    for (m, o, h, l, c) in bars[i + 1:]:
        if m >= square_off:
            exit_px, reason, exit_min = o, "square-off", m
            break
        fav = max(0.0, side * (best - entry))
        sl = init_sl + side * trail * fav
        if (side == 1 and l <= sl) or (side == -1 and h >= sl):
            exit_px = (min(o, sl) if side == 1 else max(o, sl))
            reason, exit_min = ("trail stop" if fav > 0 else "stop"), m
            break
        if (side == 1 and h >= target) or (side == -1 and l <= target):
            exit_px = (max(o, target) if side == 1 else min(o, target))
            reason, exit_min = "target", m
            break
        best = max(best, h) if side == 1 else min(best, l)
    if exit_px is None:
        before = [b for b in bars if b[0] < square_off]
        exit_px, reason, exit_min = before[-1][4], "square-off", before[-1][0]
    return dict(side=side, entry=entry, exit=exit_px, reason=reason, R=side * (exit_px - entry) / R,
                entry_min=entry_min, exit_min=exit_min, range=R, range_high=rh, range_low=rl)


def orb_day_R(bars, *args, **kw):
    """The backtest trade result in R, or None if no trade (see orb_day_trade)."""
    t = orb_day_trade(bars, *args, **kw)
    return None if t is None else t["R"]


# ====================================================================== money split
def normalise_weights(raw, floor=0.25, cap=2.0):
    """Scale so the weights average 1, clip to [floor, cap], repeat (as in orb213_sizing.py)."""
    w = dict(raw)
    for _ in range(20):
        mean = sum(w.values()) / len(w)
        w = {k: min(cap, max(floor, v / mean)) for k, v in w.items()}
    mean = sum(w.values()) / len(w)
    return {k: v / mean for k, v in w.items()}


def edge_weights(mean_r, base=0.02, floor=0.25, cap=2.0):
    """mean_r: {symbol: average R per trade over the lookback, or None if < 20 trades}."""
    raw = {s: max(r or 0.0, 0.0) + base for s, r in mean_r.items()}
    return normalise_weights(raw, floor, cap)


def allocate(total, weights, prices, leverage):
    """Split `total` margin across stocks by weight. A stock whose share cannot buy one share
    (share x leverage < price) is dropped for the day and its money goes to the rest, in proportion.
    Returns ({symbol: margin}, [skipped symbols])."""
    active = {s: w for s, w in weights.items() if prices.get(s) and w > 0}
    skipped = [s for s in weights if s not in active]
    while active:
        tw = sum(active.values())
        alloc = {s: total * w / tw for s, w in active.items()}
        bad = [s for s in active if alloc[s] * leverage.get(s, 1) < prices[s]]
        if not bad:
            return alloc, skipped
        worst = max(bad, key=lambda s: prices[s] / (alloc[s] * leverage.get(s, 1)))
        skipped.append(worst)            # drop the least affordable one, then re-split
        del active[worst]
    return {}, skipped
