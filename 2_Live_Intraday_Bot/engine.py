"""ORB trading engine: one state machine per stock, driven by events.

Everything runs on ONE thread (the main loop). Broker calls are handed to `api.submit(req)`,
which runs them in the background and feeds the result back as `on_api(...)`. Order status
comes back as `on_order(...)` (from the WebSocket order feed and from periodic polling).
The engine never blocks, so 106 stocks can be handled at once.

Per-stock states:
  WAIT -> (09:30) ARMED or DONE
  ARMED -> (trigger touched) ENTERING -> PROTECTING (stop-loss order sent) -> OPEN
  OPEN -> (target / square-off / kill / loss limit) EXITING -> DONE
  OPEN -> (exchange stop fills) DONE
"""
import json
import logging
import math
from dataclasses import dataclass, asdict, field
from datetime import datetime, timedelta

import config as C
from orb_core import Levels, Plan, crossed_side, make_plan, position_qty, round_tick, trade_pnl

log = logging.getLogger("orb")

TERMINAL = {"COMPLETE", "CANCELLED", "REJECTED"}


@dataclass
class Sym:
    symbol: str
    token: int
    tick: float
    state: str = "WAIT"
    reason: str = ""
    # opening data (from ticks before 09:30)
    day_open: float = 0.0
    or_high: float = 0.0
    or_low: float = 0.0
    prev_close: float = 0.0
    close_0929: float = 0.0
    post_hi: float = None        # prices seen from 09:30:00 until ranges are fixed
    post_lo: float = None
    ltp: float = 0.0
    ltp_at: float = 0.0          # epoch seconds of the last tick
    # plan
    plan: dict = None
    # trade
    side: int = 0
    qty: int = 0                 # filled entry quantity
    entry: float = 0.0
    lv: dict = None              # Levels as dict
    stop: float = 0.0            # stop currently on the exchange (safety net)
    code_stop: float = 0.0       # trailing stop the bot itself watches
    sent_best: float = 0.0       # best price when the exchange stop was last moved
    mods: int = 0
    entry_oid: str = ""
    close_oid: str = ""          # the stop order, later turned into the exit order
    entry_tag: str = ""
    close_tag: str = ""
    entry_minute: int = -1
    bar_minute: int = -1
    bar_hi: float = 0.0
    bar_lo: float = 0.0
    placed_at: float = 0.0       # when the current order action started
    cancel_sent: bool = False
    replace_close: bool = False  # we cancelled the close order on purpose and must place a fresh exit
    exit_reason: str = ""
    exit_wanted: str = ""        # exit requested while an order was still in flight
    requotes: int = 0
    closed_qty: int = 0
    closed_value: float = 0.0
    realized: float = 0.0
    busy: str = ""               # an API call is in flight for this stock
    uncertain_since: float = 0.0
    triggered_at: float = 0.0    # exchange stop triggered but not yet filled
    ext_flat: int = 0            # broker position snapshots in a row showing this stock flat while we think it is open

    @property
    def levels(self):
        return Levels(**self.lv) if self.lv else None

    def open_qty(self):
        return self.qty - self.closed_qty


class Engine:
    def __init__(self, instruments, api, alert, state_file, trades_file, clock, budgets=None, max_daily_loss=10_000):
        """instruments: {symbol: (token, tick_size)}. budgets: {symbol: position value in Rs (margin x leverage)}."""
        self.budget = dict(budgets or {})
        self.max_daily_loss = max_daily_loss
        self.api, self.alert, self.state_file, self.trades_file, self.clock = api, alert, state_file, trades_file, clock
        self.s = {sym: Sym(sym, tok, tick) for sym, (tok, tick) in instruments.items()}
        self.by_token = {v.token: v for v in self.s.values()}
        self.oid_owner = {}          # order_id -> symbol
        self.tag_owner = {}          # tag -> symbol
        self.frozen = False
        self.halted = ""
        self.square_off_done = False
        self.finished = False
        self.orders_sent = 0
        self.tag_seq = 0
        self.market_move = None
        self.broker_m2m = None
        self.last_manual_check = 0.0
        self.last_poll = 0.0
        self.last_pos_poll = 0.0
        self.last_save = 0.0
        self.dirty = False
        self.seen_tick_today = False
        self.started_at = clock()
        self._tod_cache = {}

    # ------------------------------------------------------------------ helpers
    def now(self):
        return self.clock()

    def now_dt(self):
        return datetime.fromtimestamp(self.now(), C.IST)

    def _tod(self, t):
        day = int((self.now() + 19800) // 86400)
        key = (day, t)
        v = self._tod_cache.get(key)
        if v is None:
            d = self.now_dt()
            v = d.replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0).timestamp()
            self._tod_cache[key] = v
        return v

    def new_tag(self, kind):
        self.tag_seq += 1
        return f"{C.ORDER_TAG_PREFIX}{kind}{self.tag_seq:05d}"

    def set_state(self, st, state, reason=None):
        if st.state != state:
            log.info("%s %s -> %s %s", st.symbol, st.state, state, reason or "")
        st.state = state
        if reason is not None:
            st.reason = reason
        self.dirty = True

    def open_positions(self):
        return [x for x in self.s.values() if x.state in ("ENTERING", "PROTECTING", "OPEN", "EXITING")]

    def _send(self, st, kind, params=None, role="", tag=""):
        """Queue a broker call for this stock."""
        if role == "entry" and self.orders_sent >= C.MAX_ORDERS_PER_DAY:
            # exits and stops are always allowed; only new entries stop
            self.set_state(st, "DONE", "daily order cap reached")
            if not self.halted:
                self.halt(f"order cap {C.MAX_ORDERS_PER_DAY} reached")
            return False
        if kind in ("place", "modify", "cancel"):
            self.orders_sent += 1
        st.busy = role or kind
        self.api.submit(dict(kind=kind, symbol=st.symbol, params=params or {}, role=role, tag=tag))
        return True

    def _side_txn(self, side):
        return "BUY" if side == 1 else "SELL"

    def _limit_through(self, st, side_txn, ref, pct):
        """A LIMIT price that crosses the market (buy above, sell below)."""
        if side_txn == "BUY":
            return round_tick(ref * (1 + pct), st.tick, "up")
        return round_tick(ref * (1 - pct), st.tick, "down")

    # ------------------------------------------------------------------ market data
    def on_tick(self, token, ltp, ts, ohlc):
        """ts = exchange time (epoch seconds). ohlc = day open/high/low/prev close from the full tick."""
        st = self.by_token.get(token)
        if st is None or not ltp or ltp <= 0:
            return
        now = self.now()
        if now - ts > C.TICK_STALE_S or ts < st.ltp_at - 1:
            return
        self.seen_tick_today = True
        st.ltp, st.ltp_at = ltp, ts
        t930 = self._tod(C.RANGE_END)
        if ts < t930:
            if ts >= self._tod(C.RANGE_START):
                if ohlc:
                    st.day_open = ohlc.get("open") or st.day_open or ltp
                    st.or_high = max(st.or_high, ohlc.get("high") or ltp)
                    st.or_low = min(st.or_low or 1e18, ohlc.get("low") or ltp)
                else:
                    st.day_open = st.day_open or ltp
                    st.or_high = max(st.or_high, ltp)
                    st.or_low = min(st.or_low or 1e18, ltp)
                st.close_0929 = ltp
            return
        if not self.frozen:
            st.post_hi = ltp if st.post_hi is None else max(st.post_hi, ltp)
            st.post_lo = ltp if st.post_lo is None else min(st.post_lo, ltp)
            return
        self._on_price(st, ltp, ts)

    def _on_price(self, st, ltp, ts):
        if st.state == "ARMED":
            plan = Plan(**st.plan)
            side = crossed_side(plan, ltp, ltp)
            if side:
                self._try_enter(st, side, ltp, ts)
        elif st.state in ("OPEN", "PROTECTING", "EXITING"):
            self._bar_update(st, ltp, ts)
            if st.state == "OPEN":
                lv = st.levels
                if lv.target_hit(ltp):
                    self.exit(st, "target")
                elif st.code_stop and st.side * (st.code_stop - st.stop) > st.tick / 2 and lv.stop_hit(ltp, st.code_stop):
                    # trailing stop (tighter than the exchange safety stop) was hit
                    self.exit(st, "trail stop")

    # ------------------------------------------------------------------ 09:30
    def freeze(self):
        """Fix every stock's range and decide what it may trade."""
        self.frozen = True
        if C.USE_MARKET_FILTER:
            moves = [x.close_0929 / x.prev_close - 1 for x in self.s.values() if x.close_0929 and x.prev_close]
            self.market_move = sum(moves) / len(moves) if moves else None
            log.info("market move at 09:30 = %s from %d stocks", self.market_move, len(moves))
        armed = 0
        for st in self.s.values():
            if st.state != "WAIT":
                continue
            msd = 0
            if C.USE_MARKET_FILTER:
                if self.market_move is None or self.market_move == 0:
                    self.set_state(st, "DONE", "no market direction")
                    continue
                msd = 1 if self.market_move > 0 else -1
            plan, why = make_plan(st.day_open, st.or_high, st.or_low if st.or_low < 1e17 else 0,
                                  C.BUFFER_FRAC, C.MIN_RANGE_PCT, msd)
            if plan is None:
                self.set_state(st, "DONE", why)
                continue
            st.plan = asdict(plan)
            self.set_state(st, "ARMED", f"R={plan.R:.2f} ({plan.range_pct*100:.2f}%) buy>={plan.long_trigger:.2f} sell<={plan.short_trigger:.2f}")
            armed += 1
            side = crossed_side(plan, st.post_hi, st.post_lo)
            if side == 2:
                self.set_state(st, "DONE", "both triggers touched before ranges were fixed")
                armed -= 1
            elif side:
                self._try_enter(st, side, st.ltp, self.now())
        self.alert(f"09:30 ranges fixed: {armed} of {len(self.s)} stocks armed.")
        self.save(force=True)

    def set_plan_from_history(self, st, candles, market_side=0):
        """Late start: rebuild a stock's plan from today's 1-min candles (09:15 onwards)."""
        t930 = self._tod(C.RANGE_END)
        pre = [c for c in candles if c["t"] < t930]
        post = [c for c in candles if c["t"] >= t930]
        if len(pre) < 5:
            self.set_state(st, "DONE", "late start: no opening candles")
            return
        plan, why = make_plan(pre[0]["o"], max(c["h"] for c in pre), min(c["l"] for c in pre),
                              C.BUFFER_FRAC, C.MIN_RANGE_PCT, market_side)
        if plan is None:
            self.set_state(st, "DONE", why)
            return
        side = crossed_side(plan, max((c["h"] for c in post), default=None), min((c["l"] for c in post), default=None))
        if side:
            self.set_state(st, "DONE", "late start: breakout already happened")
            return
        st.plan = asdict(plan)
        self.set_state(st, "ARMED", f"late start R={plan.R:.2f}")

    # ------------------------------------------------------------------ entry
    def _try_enter(self, st, side, ltp, ts):
        plan = Plan(**st.plan)
        if plan.allowed and side != plan.allowed:
            self.set_state(st, "DONE", "first breakout against market direction")
            return
        if self.halted:
            self.set_state(st, "DONE", f"halted: {self.halted}")
            return
        if self.now() >= self._tod(C.SQUARE_OFF):
            self.set_state(st, "DONE", "after last entry time")
            return
        trig = plan.long_trigger if side == 1 else plan.short_trigger
        if side * (ltp - trig) > C.MAX_CHASE_R * plan.R:
            self.set_state(st, "DONE", f"price {ltp} already > {C.MAX_CHASE_R}R past trigger {trig:.2f}")
            return
        n_open = len(self.open_positions())
        if n_open >= C.MAX_OPEN_POSITIONS:
            self.set_state(st, "DONE", f"max open positions ({C.MAX_OPEN_POSITIONS}) reached")
            return
        ref = max(trig, ltp) if side == 1 else min(trig, ltp)
        budget = self.budget.get(st.symbol, 0)
        qty = position_qty(budget, 1, ref)
        if qty <= 0:
            self.set_state(st, "DONE", f"allocation Rs {budget:,.0f} cannot buy 1 share at {ref}")
            return
        if qty * ref > budget * 1.05:
            self.set_state(st, "DONE", f"bad qty {qty} at {ref}")
            return
        txn = self._side_txn(side)
        price = self._limit_through(st, txn, ltp, C.ENTRY_LIMIT_BUFFER_PCT)
        st.side, st.entry_tag = side, self.new_tag("E")
        st.entry_minute = int(ts // 60)
        st.placed_at = self.now()
        self.tag_owner[st.entry_tag] = st.symbol
        if self.orders_sent >= C.MAX_ORDERS_PER_DAY:
            self._send(st, "place", role="entry")      # trips the cap
            return
        self.set_state(st, "ENTERING", f"{txn} {qty} @ <= {price} (trigger {trig:.2f}, ltp {ltp})")
        self._send(st, "place", dict(exchange="NSE", tradingsymbol=st.symbol, transaction_type=txn,
                                     quantity=qty, product="MIS", order_type="LIMIT", price=price,
                                     validity="DAY", tag=st.entry_tag), role="entry", tag=st.entry_tag)

    def _entry_finished(self, st, o):
        filled = int(o.get("filled_quantity") or 0)
        if filled <= 0:
            self.set_state(st, "DONE", f"entry {o.get('status')}: {o.get('status_message') or ''}".strip())
            if o.get("status") == "REJECTED":
                self.alert(f"{st.symbol} entry REJECTED: {o.get('status_message')}", level="warn")
            return
        plan = Plan(**st.plan)
        st.qty, st.entry = filled, float(o.get("average_price") or 0)
        if st.entry <= 0:
            st.entry = plan.long_trigger if st.side == 1 else plan.short_trigger
        lv = Levels.from_fill(st.side, st.entry, plan.R, C.STOP_R, C.TARGET_R)
        st.lv = asdict(lv)
        st.code_stop, st.sent_best = lv.init_stop, st.entry
        st.bar_minute, st.bar_hi, st.bar_lo = -1, 0.0, 0.0
        self.alert(f"ENTRY {st.symbol} {self._side_txn(st.side)} {filled} @ {st.entry:.2f} | stop {lv.init_stop:.2f} target {lv.target:.2f}")
        self._place_stop(st, lv.init_stop)

    # ------------------------------------------------------------------ stop-loss
    def _stop_prices(self, st, stop):
        exit_txn = self._side_txn(-st.side)
        mode = "down" if st.side == 1 else "up"
        trig = round_tick(stop, st.tick, mode)
        lim = round_tick(trig * (1 - st.side * C.STOP_LIMIT_BUFFER_PCT), st.tick, mode)
        return exit_txn, trig, lim

    def _place_stop(self, st, stop):
        exit_txn, trig, lim = self._stop_prices(st, stop)
        if st.ltp and st.side * (st.ltp - trig) <= 0:
            # price is already through the stop: exit straight away
            self.set_state(st, "PROTECTING")
            self._place_exit(st, "stop (hit before stop order)")
            return
        st.close_tag = self.new_tag("S")
        self.tag_owner[st.close_tag] = st.symbol
        st.stop, st.mods, st.placed_at = trig, 0, self.now()
        self.set_state(st, "PROTECTING", f"stop {trig}")
        self._send(st, "place", dict(exchange="NSE", tradingsymbol=st.symbol, transaction_type=exit_txn,
                                     quantity=st.open_qty(), product="MIS", order_type="SL", trigger_price=trig,
                                     price=lim, validity="DAY", tag=st.close_tag), role="stop", tag=st.close_tag)

    def _bar_update(self, st, ltp, ts):
        minute = int(ts // 60)
        if st.bar_minute == -1:
            st.bar_minute, st.bar_hi, st.bar_lo = minute, ltp, ltp
            return
        if minute > st.bar_minute:
            self._close_bar(st)
            st.bar_minute, st.bar_hi, st.bar_lo = minute, ltp, ltp
        else:
            st.bar_hi, st.bar_lo = max(st.bar_hi, ltp), min(st.bar_lo, ltp)

    def _close_bar(self, st):
        """A 1-min candle finished: trail the stop (only candles after the entry candle count)."""
        if st.bar_minute <= st.entry_minute or not st.lv:
            return
        lv = st.levels
        lv.on_candle(st.bar_hi, st.bar_lo)
        st.lv = asdict(lv)
        st.code_stop = lv.trail_stop(C.TRAIL_FRAC)
        self.dirty = True
        if st.state != "OPEN":
            return
        if st.ltp and lv.stop_hit(st.ltp, st.code_stop) and st.side * (st.code_stop - st.stop) > st.tick / 2:
            self.exit(st, "trail stop")          # price is already at the new trailing stop
            return
        # move the exchange safety stop only after another R/4 of favourable movement
        if st.busy or st.mods >= C.MAX_STOP_MODIFICATIONS:
            return
        if st.side * (lv.best - st.sent_best) < C.TRAIL_SEND_STEP_R * lv.R - 1e-9:
            return
        _, trig, lim = self._stop_prices(st, st.code_stop)
        if st.side * (trig - st.stop) <= 0:
            return
        if st.ltp and st.side * (st.ltp - trig) <= st.tick:
            return
        st.placed_at = self.now()
        self._send(st, "modify", dict(order_id=st.close_oid, trigger_price=trig, price=lim, order_type="SL",
                                      quantity=st.open_qty()), role="trail")
        st.trail_best_pending = lv.best

    # ------------------------------------------------------------------ exit
    def exit(self, st, reason):
        """Close this stock's position (or cancel its entry)."""
        if st.state in ("WAIT", "ARMED"):
            self.set_state(st, "DONE", reason)
            return
        if st.state in ("DONE", "EXITING"):
            return
        st.exit_reason = st.exit_reason or reason
        if st.busy:
            st.exit_wanted = reason
            return
        if st.state == "ENTERING":
            st.exit_wanted = reason
            if not st.cancel_sent and st.entry_oid:
                st.cancel_sent = True
                self._send(st, "cancel", dict(order_id=st.entry_oid), role="cancel_entry")
            return
        if st.state == "PROTECTING":
            st.exit_wanted = reason
            return
        if st.state == "OPEN":
            self._modify_to_exit(st)

    def _modify_to_exit(self, st):
        txn = self._side_txn(-st.side)
        price = self._limit_through(st, txn, st.ltp or st.stop, C.EXIT_LIMIT_BUFFER_PCT)
        st.placed_at = self.now()
        self.set_state(st, "EXITING", st.exit_reason)
        self._send(st, "modify", dict(order_id=st.close_oid, order_type="LIMIT", price=price,
                                      quantity=st.open_qty()), role="exit_modify")

    def _place_exit(self, st, reason):
        """Send a fresh LIMIT exit for the open quantity (used when there is no live stop order)."""
        st.exit_reason = st.exit_reason or reason
        qty = st.open_qty()
        if qty <= 0:
            self._finish(st)
            return
        txn = self._side_txn(-st.side)
        price = self._limit_through(st, txn, st.ltp or st.entry, C.EXIT_LIMIT_BUFFER_PCT)
        st.close_tag = self.new_tag("X")
        self.tag_owner[st.close_tag] = st.symbol
        st.close_oid, st.placed_at, st.replace_close = "", self.now(), False
        self.set_state(st, "EXITING", st.exit_reason)
        self._send(st, "place", dict(exchange="NSE", tradingsymbol=st.symbol, transaction_type=txn, quantity=qty,
                                     product="MIS", order_type="LIMIT", price=price, validity="DAY",
                                     tag=st.close_tag), role="exit", tag=st.close_tag)

    def _close_order_done(self, st, o):
        filled = int(o.get("filled_quantity") or 0)
        if filled > 0:
            st.closed_qty += filled
            st.closed_value += filled * float(o.get("average_price") or st.ltp)
        st.close_oid = ""
        if st.open_qty() <= 0:
            self._finish(st)
        return filled

    def _finish(self, st):
        exit_px = st.closed_value / st.closed_qty if st.closed_qty else st.entry
        gross, ch, net = trade_pnl(st.side, st.entry, exit_px, st.qty)
        st.realized = net
        reason = st.exit_reason or "stop"
        self.set_state(st, "DONE", reason)
        self.alert(f"EXIT {st.symbol} {reason} @ {exit_px:.2f} | net Rs {net:,.0f} | day Rs {self.day_pnl():,.0f}")
        try:
            new = not self.trades_file.exists()
            with self.trades_file.open("a") as f:
                if new:
                    f.write("date,symbol,side,qty,entry,exit,reason,gross,charges,net\n")
                f.write(f"{self.now_dt().date()},{st.symbol},{self._side_txn(st.side)},{st.qty},{st.entry:.2f},"
                        f"{exit_px:.2f},{reason},{gross},{ch},{net}\n")
        except OSError as e:
            log.error("could not write trades file: %s", e)

    # ------------------------------------------------------------------ order updates
    def on_order(self, o):
        oid = str(o.get("order_id") or "")
        tag = o.get("tag") or ""
        sym = self.oid_owner.get(oid) or self.tag_owner.get(tag)
        if sym is None:
            return
        st = self.s[sym]
        status = o.get("status")
        if oid and oid not in self.oid_owner:
            self.oid_owner[oid] = sym
        if oid and tag and tag == st.entry_tag and not st.entry_oid:
            st.entry_oid = oid
            st.uncertain_since = 0.0
            if st.busy == "entry":
                st.busy = ""
        elif oid and tag and tag == st.close_tag and not st.close_oid and st.state != "DONE":
            st.close_oid = oid
            st.uncertain_since = 0.0
            if st.busy in ("stop", "exit"):
                st.busy = ""
        if oid and oid == st.entry_oid:
            if st.state == "ENTERING" and status in TERMINAL:
                self._entry_finished(st, o)
        elif oid and oid == st.close_oid:
            self._on_close_order(st, o, status)
        elif oid and status not in TERMINAL and tag != st.close_tag:
            # a bot order this stock no longer tracks (e.g. found late after a network error): cancel it
            log.warning("%s stray order %s (%s) %s: cancelling", sym, oid, tag, status)
            self.api.submit(dict(kind="cancel", symbol=sym, params=dict(order_id=oid), role="stray"))

    def _on_close_order(self, st, o, status):
        if status == "COMPLETE":
            if st.state == "OPEN" or st.state == "PROTECTING":
                st.exit_reason = st.exit_reason or ("trail stop" if st.levels and st.stop * st.side > st.levels.init_stop * st.side else "stop")
            self._close_order_done(st, o)
        elif status in ("CANCELLED", "REJECTED"):
            self._close_order_done(st, o)
            if st.state == "DONE":
                return
            if st.replace_close:
                self._place_exit(st, st.exit_reason or "exit")
            else:
                self.alert(f"{st.symbol} stop/exit order {status}: {o.get('status_message')}. Closing position now.", level="critical")
                self._place_exit(st, f"stop order {status.lower()}")
        elif status == "TRIGGER PENDING":
            if st.state == "EXITING" and not st.busy and self.now() - st.placed_at > 3:
                # the stop did not turn into an exit order: cancel it and send a fresh exit
                log.warning("%s stop still pending after exit modify: cancel and replace", st.symbol)
                st.replace_close = True
                self._send(st, "cancel", dict(order_id=st.close_oid), role="cancel_close")
            elif st.state == "PROTECTING":
                self.set_state(st, "OPEN", f"stop live at {st.stop}")
                if st.exit_wanted:
                    st.exit_reason = st.exit_reason or st.exit_wanted
                    st.exit_wanted = ""
                    self._modify_to_exit(st)
        elif status == "OPEN":
            if st.state in ("OPEN", "PROTECTING") and (o.get("order_type") == "SL"):
                # exchange stop triggered; its limit has not filled yet
                if not st.triggered_at:
                    st.triggered_at = self.now()
                    st.exit_reason = st.exit_reason or "stop"

    # ------------------------------------------------------------------ API results
    def on_api(self, req, result, err, uncertain):
        st = self.s[req["symbol"]]
        role = req.get("role")
        if req["kind"] in ("orders", "positions", "hist") or role == "stray":
            return
        if st.busy == role:
            st.busy = ""
        if err is None:
            if req["kind"] == "place":
                oid = str(result)
                self.oid_owner[oid] = st.symbol
                if role == "entry":
                    if not st.entry_oid:
                        st.entry_oid = oid
                    if st.exit_wanted and not st.cancel_sent and st.state == "ENTERING":
                        st.cancel_sent = True
                        self._send(st, "cancel", dict(order_id=oid), role="cancel_entry")
                elif req.get("tag") == st.close_tag and not st.close_oid and st.state != "DONE":
                    st.close_oid = oid
            elif role == "trail":
                st.stop = req["params"]["trigger_price"]
                st.sent_best = getattr(st, "trail_best_pending", st.sent_best)
                st.mods += 1
                log.info("%s stop trailed to %s (%d mods)", st.symbol, st.stop, st.mods)
            self._process_wanted(st)
            self.dirty = True
            return
        # ----- errors
        msg = f"{type(err).__name__}: {err}"
        log.error("%s %s %s failed (%s): %s", st.symbol, req["kind"], role, "uncertain" if uncertain else "definite", msg)
        if uncertain and req["kind"] == "place":
            # the order may or may not exist; the next order-book poll will find it by its tag
            st.uncertain_since = self.now()
            st.busy = role
            return
        if role == "entry":
            self.set_state(st, "DONE", f"entry failed: {msg}")
        elif role == "stop":
            self.alert(f"{st.symbol} STOP ORDER FAILED ({msg}). Exiting position.", level="critical")
            self._place_exit(st, "stop order failed")
        elif role == "exit":
            self.alert(f"{st.symbol} EXIT ORDER FAILED ({msg}). Retrying. Check Kite.", level="critical")
            st.placed_at = self.now() - C.EXIT_REQUOTE_S + 1   # retry soon from the timer
        elif role == "exit_modify":
            # could not turn the stop into an exit: cancel the stop, then send a fresh exit
            st.replace_close = True
            self._send(st, "cancel", dict(order_id=st.close_oid), role="cancel_close")
        elif role == "trail":
            log.warning("%s trail modify failed: %s", st.symbol, msg)
        elif role == "cancel_close":
            self.alert(f"{st.symbol} could not cancel stop to exit ({msg}). Check Kite.", level="critical")
            st.replace_close = False
            st.placed_at = self.now()
        self._process_wanted(st)

    def _process_wanted(self, st):
        if st.exit_wanted and st.state == "OPEN" and not st.busy:
            st.exit_reason = st.exit_reason or st.exit_wanted
            st.exit_wanted = ""
            self._modify_to_exit(st)

    def on_orders_snapshot(self, orders):
        """Full order book from polling: reconcile and find orders whose placement was uncertain."""
        for o in orders:
            if str(o.get("tag") or "").startswith(C.ORDER_TAG_PREFIX):
                self.on_order(o)
        now = self.now()
        for st in self.s.values():
            if st.uncertain_since and now - st.uncertain_since > 6:
                role = st.busy
                st.uncertain_since, st.busy = 0.0, ""
                if role == "entry":
                    self.set_state(st, "DONE", "entry order not found after network error")
                elif role in ("stop", "exit"):
                    self.alert(f"{st.symbol} {role} order not found after network error: sending exit.", level="critical")
                    self._place_exit(st, f"{role} order lost")

    def set_prev_closes(self, closes):
        """Yesterday's close per symbol (from the quote API at startup), used for the market filter."""
        for sym, c in closes.items():
            if sym in self.s and c:
                self.s[sym].prev_close = float(c)

    def on_positions(self, positions):
        """Broker's own positions: MTM for our stocks (second daily-loss check), and positions you closed
        yourself in Kite (the bot then stops managing them and cancels its stop order)."""
        names = set(self.s)
        m2m = 0.0
        net = {}
        for p in positions.get("net", []):
            if p.get("product") == "MIS" and p.get("exchange") == "NSE" and p.get("tradingsymbol") in names:
                m2m += float(p.get("pnl") or 0)
                net[p["tradingsymbol"]] = p
        self.broker_m2m = m2m
        for st in self.s.values():
            if st.state != "OPEN" or st.busy or st.triggered_at or st.open_qty() <= 0:
                st.ext_flat = 0
                continue
            p = net.get(st.symbol)
            if p is not None and int(p.get("quantity") or 0) == 0:
                st.ext_flat += 1
            else:
                st.ext_flat = 0
            if st.ext_flat >= 2:               # two snapshots in a row: not a passing moment
                self._closed_outside(st, p)

    def _closed_outside(self, st, p):
        """You closed this position yourself (Kite app/web). Book it, cancel our stop so it can't open a new
        position, and take no more trades in this stock today."""
        px = float((p.get("sell_price") if st.side == 1 else p.get("buy_price")) or 0) or st.ltp or st.entry
        oq = st.open_qty()
        st.closed_qty += oq
        st.closed_value += px * oq
        st.exit_reason = "closed by you in Kite"
        oid = st.close_oid
        self._finish(st)
        if oid:
            self.api.submit(dict(kind="cancel", symbol=st.symbol, params=dict(order_id=oid), role="stray"))
        self.dirty = True

    def check_manual_squareoff(self):
        """Lines "YYYY-MM-DD ALL" or "YYYY-MM-DD SYMBOL" in SQUAREOFF_FILE (from main.py squareoff)."""
        f = getattr(C, "SQUAREOFF_FILE", None)
        if not f or not f.exists():
            return
        try:
            lines = f.read_text().split("\n")
        except OSError:
            return
        today = str(self.now_dt().date())
        for line in lines:
            parts = line.split()
            if len(parts) < 2 or parts[0] != today:
                continue
            what = parts[1].upper()
            if what == "ALL":
                if not self.halted:
                    self.halt("manual square-off (you asked)")
            elif what in self.s:
                st = self.s[what]
                if st.state not in ("DONE", "EXITING"):
                    self.alert(f"{what}: manual square-off (you asked). No more trades in it today.", level="warn")
                    self.exit(st, "manual square-off")

    # ------------------------------------------------------------------ risk & timers
    def day_pnl(self):
        tot = 0.0
        for st in self.s.values():
            if st.state == "DONE":
                tot += st.realized
            elif st.qty and st.ltp:
                tot += self.open_pnl(st)
        return tot

    def open_pnl(self, st):
        """Net P&L of a position still open: marked at the last price, minus estimated charges."""
        from orb_core import est_charges
        oq = st.open_qty()
        pnl = st.side * (st.ltp - st.entry) * oq
        if st.closed_qty:
            pnl += st.side * (st.closed_value - st.entry * st.closed_qty)
        exit_val = st.closed_value + st.ltp * oq
        entry_val = st.entry * st.qty
        buy, sell = (entry_val, exit_val) if st.side == 1 else (exit_val, entry_val)
        return pnl - est_charges(buy, sell)

    def pnl_report(self, final=False):
        """Short P&L message for the friends' Telegram channel (no account or order details)."""
        booked = sum(x.realized for x in self.s.values() if x.state == "DONE" and x.qty)
        open_ = [x for x in self.s.values() if x.state != "DONE" and x.qty and x.ltp]
        unreal = sum(self.open_pnl(x) for x in open_)
        done = [x for x in self.s.values() if x.state == "DONE" and x.qty]
        wins = sum(x.realized > 0 for x in done)
        head = "ORB day result" if final else "ORB live"
        lines = [f"{head} {self.now_dt():%d %b %H:%M} IST",
                 f"Net today: Rs {booked + unreal:+,.0f}  (booked {booked:+,.0f}, open {unreal:+,.0f})",
                 f"Trades: {len(done) + len(open_)}  |  closed {len(done)} ({wins} won, {len(done) - wins} lost)  |  open {len(open_)}"]
        for x in sorted(open_, key=lambda x: x.symbol):
            lines.append(f"  {x.symbol} {'LONG' if x.side == 1 else 'SHORT'} {x.open_qty()} @ {x.entry:.2f} -> {x.ltp:.2f}  "
                         f"Rs {self.open_pnl(x):+,.0f}")
        for x in sorted(done, key=lambda x: x.symbol):
            lines.append(f"  {x.symbol} closed ({x.reason})  Rs {x.realized:+,.0f}")
        return "\n".join(lines)

    def halt(self, reason):
        if self.halted:
            return
        self.halted = reason
        self.alert(f"HALT: {reason}. Closing all positions, no new trades today.", level="critical")
        for st in self.s.values():
            self.exit(st, f"halt: {reason}")

    def on_timer(self):
        now = self.now()
        if not self.frozen and now >= self._tod(C.RANGE_END) + C.FREEZE_GRACE_S:
            if self.seen_tick_today:
                self.freeze()
            elif now >= self._tod(C.RANGE_END) + 120:
                self.alert("No market data received this morning (holiday or feed problem). Bot is stopping.", level="warn")
                self.finished = True
                return
        # risk
        if C.KILL_FILE.exists() and not self.halted:
            self.halt("kill switch file")
        if now - self.last_manual_check >= 1:
            self.last_manual_check = now
            self.check_manual_squareoff()
        pnl = self.day_pnl()
        worst = min(pnl, self.broker_m2m if self.broker_m2m is not None else pnl)
        if worst <= -self.max_daily_loss and not self.halted:
            self.halt(f"daily loss limit (Rs {worst:,.0f})")
        # square-off
        if not self.square_off_done and now >= self._tod(C.SQUARE_OFF):
            self.square_off_done = True
            log.info(f"{C.SQUARE_OFF:%H:%M} square-off")
            for st in self.s.values():
                self.exit(st, "square-off")
        # per stock housekeeping
        for st in self.s.values():
            if st.state in ("OPEN", "PROTECTING", "EXITING") and st.bar_minute != -1 and int(now // 60) > st.bar_minute and now % 60 >= 1:
                self._close_bar(st)
                st.bar_minute = -1
            if st.busy:
                continue
            if st.state == "ENTERING" and st.entry_oid and not st.cancel_sent and now - st.placed_at > C.ENTRY_TIMEOUT_S:
                st.cancel_sent = True
                self._send(st, "cancel", dict(order_id=st.entry_oid), role="cancel_entry")
            elif st.state == "OPEN" and st.triggered_at and now - st.triggered_at > C.EXIT_REQUOTE_S:
                st.triggered_at = 0.0
                self._modify_to_exit(st)
            elif st.state == "EXITING" and now - st.placed_at > C.EXIT_REQUOTE_S:
                st.requotes += 1
                if st.requotes in (5, 15, 40):
                    self.alert(f"{st.symbol} exit still not filled after {st.requotes} tries. CHECK KITE.", level="critical")
                if st.close_oid:
                    txn = self._side_txn(-st.side)
                    price = self._limit_through(st, txn, st.ltp or st.entry, C.EXIT_LIMIT_BUFFER_PCT * (1 + min(st.requotes, 4)))
                    st.placed_at = now
                    self._send(st, "modify", dict(order_id=st.close_oid, order_type="LIMIT", price=price,
                                                  quantity=st.open_qty()), role="exit_modify")
                else:
                    self._place_exit(st, st.exit_reason or "exit")
        # polling
        active = any(x.state in ("ENTERING", "PROTECTING", "EXITING") or x.uncertain_since for x in self.s.values())
        if now - self.last_poll > (2 if active else 10) and self.frozen:
            self.last_poll = now
            self.api.submit(dict(kind="orders", symbol=None))
        if now - self.last_pos_poll > 30 and self.open_positions():
            self.last_pos_poll = now
            self.api.submit(dict(kind="positions", symbol=None))
        # end of day
        if (self.square_off_done or self.halted) and not self.open_positions():
            self.finished = True
        if now >= self._tod(C.SESSION_END):
            if self.open_positions():
                self.alert("Session end with positions still open: " + ", ".join(x.symbol for x in self.open_positions()) +
                           ". Zerodha auto square-off will close MIS positions. CHECK KITE.", level="critical")
            self.finished = True
        if self.dirty and now - self.last_save > 1:
            self.save()

    # ------------------------------------------------------------------ persistence
    def save(self, force=False):
        data = dict(date=str(self.now_dt().date()), budget=self.budget, max_daily_loss=self.max_daily_loss, frozen=self.frozen, halted=self.halted,
                    square_off_done=self.square_off_done, orders_sent=self.orders_sent, tag_seq=self.tag_seq,
                    oid_owner=self.oid_owner, tag_owner=self.tag_owner,
                    stocks={k: asdict(v) for k, v in self.s.items()})
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, default=str))
        tmp.replace(self.state_file)
        self.last_save, self.dirty = self.now(), False

    def restore(self):
        if not self.state_file.exists():
            return False
        data = json.loads(self.state_file.read_text())
        if data.get("date") != str(self.now_dt().date()):
            return False
        for k in ("budget", "max_daily_loss", "frozen", "halted", "square_off_done", "orders_sent", "tag_seq", "oid_owner", "tag_owner"):
            setattr(self, k, data.get(k, getattr(self, k)))
        for sym, d in data["stocks"].items():
            if sym in self.s:
                d.pop("pending_stop", None)
                tok, tick = self.s[sym].token, self.s[sym].tick
                self.s[sym] = Sym(**{**d, "token": tok, "tick": tick, "busy": "", "bar_minute": -1})
        self.by_token = {v.token: v for v in self.s.values()}
        log.info("restored today's state: %d open, %d done", len(self.open_positions()),
                 sum(x.state == "DONE" for x in self.s.values()))
        return True

    def summary(self):
        done = [x for x in self.s.values() if x.qty]
        return (f"Day summary: {len(done)} trades, net Rs {self.day_pnl():,.0f} (est. after charges). "
                f"Wins {sum(x.realized > 0 for x in done)}, losses {sum(x.realized <= 0 for x in done)}.")
