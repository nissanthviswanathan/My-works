"""ORB live bot for Zerodha Kite Connect. REAL ORDERS.

    python main.py run        start the bot for today (systemd does this at 07:00 on weekdays)
    python main.py status     today's per-stock state and the bot's open positions
    python main.py squareoff [SYMBOL ...]   close now (all, or just these stocks); no more trades in them today
    python main.py flatten    KILL SWITCH: close everything and keep the bot off until you delete the KILL file
    python main.py check      test login, static IP, picks and today's money split (places no orders)
    python main.py pnltest    send a test message to the friends' P&L Telegram channel
    python main.py tgtest     send yourself a test Telegram message and wait for your reply
    python main.py calltest   ring your phone once (Telegram call, CALLMEBOT_TELEGRAM_USER in env/.env)
    python main.py rebalance [YYYY-MM]   build the month's 10 stocks and weights (run automatically on the 1st trading day)
    python main.py ordertest  after 09:15: place, trail, convert and cancel a 1-share order that cannot fill
"""
import fcntl
import json
import logging
import os
import queue
import sys
import time
from datetime import datetime, timedelta

import config as C
from alerts import Alerter, Caller, TelegramInbox, setup_logging

log = logging.getLogger("orb")


def now_ist():
    return datetime.now(C.IST)


def at(t):
    return now_ist().replace(hour=t.hour, minute=t.minute, second=t.second, microsecond=0)


def state_file():
    return C.LOG_DIR / f"state_{now_ist().date()}.json"


def take_lock():
    f = open(C.LOCK_FILE, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    f.write(str(os.getpid()))
    f.flush()
    return f


def make_alerter():
    from auth import env_extra
    e = env_extra()
    return Alerter(e.get("TELEGRAM_BOT_TOKEN", ""), e.get("TELEGRAM_CHAT_ID", ""))


def make_inbox():
    from auth import env_extra
    e = env_extra()
    return TelegramInbox(e.get("TELEGRAM_BOT_TOKEN", ""), e.get("TELEGRAM_CHAT_ID", ""))


def make_pnl_sender():
    """Separate Telegram chat/channel that only gets the P&L updates (e.g. for friends).
    Uses TELEGRAM_PNL_BOT_TOKEN, or the main bot token if that is not set. Off if TELEGRAM_PNL_CHAT_ID is empty."""
    from auth import env_extra
    e = env_extra()
    chat = e.get("TELEGRAM_PNL_CHAT_ID", "")
    if not chat:
        return None
    return Alerter(e.get("TELEGRAM_PNL_BOT_TOKEN") or e.get("TELEGRAM_BOT_TOKEN", ""), chat)


def make_caller():
    from auth import env_extra
    return Caller(env_extra().get("CALLMEBOT_TELEGRAM_USER", ""))


def is_ack(text):
    t = (text or "").lower()
    return any(w in t for w in getattr(C, "LOGIN_ACK_WORDS", ("token updated",)))


def login_or_wait(alert, deadline, caller=None, inbox=None, clock=None, sleep=time.sleep):
    """Wait for today's login. The bot checks env/.env every 15 s for a newly pasted request token.
    Until then: a "LOGIN NEEDED" Telegram message every LOGIN_REMIND_EVERY_MIN minutes, and from LOGIN_CALL_FROM
    a phone call at the same interval. Both stop when the pasted token logs in, or when you reply
    "Request token updated" to the bot on Telegram."""
    from auth import connect_existing
    clock = clock or now_ist
    every = 60 * getattr(C, "LOGIN_REMIND_EVERY_MIN", 10)
    call_from = getattr(C, "LOGIN_CALL_FROM", None)
    last_remind, last_call, last_msg = -1e18, -1e18, ""
    reminded = acked = False
    if inbox:
        inbox.new_texts()                  # skip anything you sent before the bot started
    while True:
        try:
            got = connect_existing()
            if reminded:
                alert("LOGIN OK: logged in to Zerodha. Reminders and calls stopped.")
            return got
        except Exception as e:  # noqa: BLE001
            n = clock()
            if n >= deadline:
                alert(f"LOGIN MISSED: no Zerodha login by {deadline:%H:%M} ({e}). Not trading today.", level="critical")
                return None
            if str(e) != last_msg:
                last_msg = str(e)
                if str(e).startswith("No login for today yet"):
                    log.info("Waiting for today's login: %s", e)
                else:                      # e.g. Zerodha refused the pasted token
                    alert(f"Login problem: {e}", level="warn")
            if inbox and not acked and any(is_ack(x) for x in inbox.new_texts()):
                acked = True
                alert("Got your reply. Calls and reminders stopped. Waiting for the token in env/.env "
                      f"(checked every 15 s, until {deadline:%H:%M}).")
            t = n.timestamp()
            if not acked and t - last_remind >= every - 1:
                last_remind, reminded = t, True
                alert(f"LOGIN NEEDED ({n:%H:%M}): log in to Zerodha and paste the request token into env/.env, "
                      f"then reply 'Request token updated'. The bot gives up at {deadline:%H:%M}.")
            if (not acked and caller and caller.enabled and call_from and n.time() >= call_from
                    and t - last_call >= every - 1):
                last_call = t
                caller.call("Wake up. Zerodha login needed. Paste the request token for the trading bot.")
            sleep(15)


def load_instruments(kite, alert, symbols):
    rows = kite.instruments("NSE")
    eq = {r["tradingsymbol"]: r for r in rows if r.get("instrument_type") == "EQ" and r.get("segment") == "NSE"}
    found = {s: (int(eq[s]["instrument_token"]), float(eq[s]["tick_size"])) for s in symbols if s in eq}
    missing = [s for s in symbols if s not in eq]
    if missing:
        alert(f"Not found on NSE today, skipped: {', '.join(missing)}", level="warn")
    return found


def month_picks(kite, alert, build_if_missing=True):
    """This month's 10 stocks and weights; builds them (about 2 minutes) if not done yet."""
    import rebalance
    month = now_ist().strftime("%Y-%m")
    p = rebalance.load_picks(month)
    if p is None and build_if_missing:
        alert(f"Building the stock list for {month} (first trading day of the month)...")
        pool = load_instruments(kite, alert, rebalance.universe())
        p = rebalance.build(kite, pool, month, progress=lambda m: log.info(m))
        alert(f"{month} stocks: " + ", ".join(f"{r['symbol']} {r['weight']:.2f}x" for r in p["picks"]))
    return p


def money_split(kite, alert, picks, instruments):
    """Today's position value per stock: available margin x weight share x leverage.
    Returns (budgets {symbol: Rs position value}, capital, skipped symbols, lines for the alert)."""
    from orb_core import allocate
    m = kite.margins("equity")
    capital = float(m.get("net") or 0) * C.CAPITAL_USE_FRAC
    if C.CAPITAL_LIMIT:
        capital = min(capital, float(C.CAPITAL_LIMIT))
    equal = getattr(C, "EQUAL_WEIGHTS", True)
    weights = {r["symbol"]: (1.0 if equal else float(r["weight"])) for r in picks["picks"] if r["symbol"] in instruments}
    per_stock = getattr(C, "MARGIN_PER_STOCK", None)
    if per_stock:
        capital = min(capital, float(per_stock) * len(weights))
    q = kite.ltp([f"NSE:{s}" for s in weights])
    prices = {s: q.get(f"NSE:{s}", {}).get("last_price") for s in weights}
    lev = {}
    try:
        req = [dict(exchange="NSE", tradingsymbol=s, transaction_type="BUY", variety="regular", product="MIS",
                    order_type="LIMIT", quantity=1, price=prices[s], trigger_price=0) for s in weights if prices.get(s)]
        for r in kite.order_margins(req):
            s, need = r["tradingsymbol"], float(r.get("total") or 0)
            lev[s] = min(C.MAX_LEVERAGE, prices[s] / need) if need > 0 else C.MAX_LEVERAGE
    except Exception as e:  # noqa: BLE001
        log.warning("MIS margin check failed (%s); assuming %sx", e, C.MAX_LEVERAGE)
    lev = {s: lev.get(s, C.MAX_LEVERAGE) for s in weights}
    alloc, skipped = allocate(capital, weights, prices, lev)
    budgets = {s: alloc[s] * lev[s] for s in alloc}
    lines = [f"{s}: margin Rs {alloc[s]:,.0f} x {lev[s]:.1f} = Rs {budgets[s]:,.0f} (~{int(budgets[s] // prices[s])} sh)"
             for s in sorted(alloc, key=lambda x: -alloc[x])]
    lines += [f"{s}: skipped today (its share can't buy 1 share)" for s in skipped]
    return budgets, capital, skipped, lines


def run():
    setup_logging(C.LOG_DIR)
    alert = make_alerter()
    lock = take_lock()
    if lock is None:
        print("Another copy of the bot is already running.")
        return 1
    n = now_ist()
    if n.weekday() >= 5:
        log.info("weekend, nothing to do")
        return 0
    if n.time() >= C.SQUARE_OFF:
        log.info("after square-off time, nothing to do")
        return 0
    sq = getattr(C, "SQUAREOFF_FILE", None)
    if sq and sq.exists() and n.date().isoformat() not in sq.read_text():
        sq.unlink()                                  # yesterday's manual square-off does not carry over
    if C.KILL_FILE.exists():
        alert(f"KILL file present ({C.KILL_FILE}). Not trading. Delete it to re-enable the bot.", level="warn")
        return 0

    got = login_or_wait(alert, at(C.LOGIN_DEADLINE), make_caller(), make_inbox())
    if got is None:
        alert.flush()
        return 0
    kite, api_key, access_token = got
    from kiteconnect import KiteTicker
    from engine import Engine
    from kite_api import KiteApi

    try:
        picks = month_picks(kite, alert)
    except Exception as e:  # noqa: BLE001
        log.exception("rebalance failed")
        alert(f"Could not build this month's stock list ({e!r}). Not trading today.", level="critical")
        alert.flush()
        return 0
    instruments = load_instruments(kite, alert, [r["symbol"] for r in picks["picks"]])
    q = queue.Queue()
    api = KiteApi(kite, q)
    eng = Engine(instruments, api, alert, state_file(), C.LOG_DIR / "trades.csv", clock=time.time)
    restored = eng.restore()
    if not restored or not eng.budget:
        read_at = at(getattr(C, "MONEY_READ_AT", C.RANGE_START))
        if now_ist() < read_at:
            log.info("Logged in. Waiting until %s to read the account's money.", read_at.strftime("%H:%M"))
            while now_ist() < read_at:
                time.sleep(5)
        budgets, capital, skipped, lines = money_split(kite, alert, picks, instruments)
        eng.budget = budgets
        eng.max_daily_loss = capital * C.MAX_DAILY_LOSS_PCT
        for s in skipped:
            if s in eng.s:
                eng.set_state(eng.s[s], "DONE", "allocation too small for 1 share today")
        alert(f"Capital today Rs {capital:,.0f} (daily loss limit Rs {eng.max_daily_loss:,.0f}).\n" + "\n".join(lines))
        if not budgets:
            alert("No stock can be bought with today's capital. Not trading.", level="critical")
            alert.flush()
            return 0
        eng.save(force=True)
    if C.USE_MARKET_FILTER:
        # yesterday's close for every stock (quote API, one call)
        q_ohlc = kite.ohlc([f"NSE:{s}" for s in instruments])
        eng.set_prev_closes({k.split(":", 1)[1]: v["ohlc"]["close"] for k, v in q_ohlc.items()})
        log.info("previous closes loaded for %d stocks", sum(1 for x in eng.s.values() if x.prev_close))

    # --- what the broker already has
    names = set(instruments)
    for p in kite.positions().get("net", []):
        sym = p.get("tradingsymbol")
        if p.get("product") == "MIS" and p.get("exchange") == "NSE" and sym in names and p.get("quantity"):
            st = eng.s[sym]
            if st.state not in ("ENTERING", "PROTECTING", "OPEN", "EXITING"):
                eng.set_state(st, "DONE", "position not opened by the bot; left alone")
                alert(f"{sym}: MIS position of {p['quantity']} exists that the bot does not own. Leaving it alone.", level="warn")
    eng.on_orders_snapshot(kite.orders())

    # --- late start: rebuild ranges from 1-min history
    if not eng.frozen and now_ist() >= at(C.RANGE_END) + timedelta(seconds=C.FREEZE_GRACE_S):
        alert("Started after 09:30: rebuilding opening ranges from 1-minute history.", level="warn")
        start, t930 = at(C.RANGE_START), at(C.RANGE_END).timestamp()
        hist = {}
        for st in eng.s.values():
            if st.state != "WAIT":
                continue
            try:
                rows = kite.historical_data(st.token, start, now_ist(), "minute")
                hist[st.symbol] = [dict(t=r["date"].timestamp(), o=r["open"], h=r["high"], l=r["low"], c=r["close"])
                                   for r in rows]
            except Exception as e:  # noqa: BLE001
                eng.set_state(st, "DONE", f"late start: history failed ({e})")
            time.sleep(0.35)  # historical API: 3 requests/sec
        side = 0
        if C.USE_MARKET_FILTER:
            prev = {k: v.prev_close for k, v in eng.s.items()}
            moves = []
            for sym, rows in hist.items():
                pre = [r for r in rows if r["t"] < t930]
                if pre and prev.get(sym):
                    moves.append(pre[-1]["c"] / prev[sym] - 1)
            mm = sum(moves) / len(moves) if moves else 0
            side = 1 if mm > 0 else (-1 if mm < 0 else 0)
            alert(f"Late start market move at 09:30: {mm*100:.2f}% from {len(moves)} stocks")
        for sym, rows in hist.items():
            if C.USE_MARKET_FILTER and side == 0:
                eng.set_state(eng.s[sym], "DONE", "no market direction")
            else:
                eng.set_plan_from_history(eng.s[sym], rows, side)
        eng.frozen = True
        eng.save(force=True)

    # --- WebSocket: ticks + order updates
    ws = KiteTicker(api_key, access_token)
    tokens = [v[0] for v in instruments.values()]

    def on_connect(w, resp):
        w.subscribe(tokens)
        w.set_mode(w.MODE_FULL, tokens)
        q.put(("info", "ticker connected"))

    ws.on_connect = on_connect
    ws.on_ticks = lambda w, ticks: q.put(("ticks", ticks))
    ws.on_order_update = lambda w, data: q.put(("order", data))
    ws.on_close = lambda w, code, reason: q.put(("info", f"ticker closed {code} {reason}"))
    ws.on_error = lambda w, code, reason: q.put(("info", f"ticker error {code} {reason}"))
    ws.on_reconnect = lambda w, attempt: q.put(("info", f"ticker reconnecting (attempt {attempt})"))
    ws.on_noreconnect = lambda w: q.put(("dead", None))
    ws.connect(threaded=True)
    alert(f"Bot running{' (restored state)' if restored else ''}: {', '.join(instruments)}.")

    last_timer, last_err_alert = 0.0, 0.0
    pnl_out = make_pnl_sender()
    last_pnl_slot, last_wa_slot = None, None
    try:
        while not eng.finished:
            try:
                kind, data = q.get(timeout=0.2)
            except queue.Empty:
                kind, data = None, None
            try:
                if kind == "ticks":
                    for t in data:
                        ts = t.get("exchange_timestamp") or t.get("last_trade_time")
                        eng.on_tick(t["instrument_token"], t.get("last_price"),
                                    ts.timestamp() if ts else time.time(), t.get("ohlc"))
                elif kind == "order":
                    eng.on_order(data)
                elif kind == "api":
                    req, res, err, unc = data
                    if req["kind"] == "orders" and err is None:
                        eng.on_orders_snapshot(res)
                    elif req["kind"] == "positions" and err is None:
                        eng.on_positions(res)
                    else:
                        eng.on_api(req, res, err, unc)
                elif kind == "info":
                    log.info(data)
                elif kind == "dead":
                    alert("Market data feed lost and could not reconnect. Exchange stop-losses stay in place. "
                          "Bot will restart.", level="critical")
                    eng.save(force=True)
                    return 2   # systemd restarts us; state is restored
                if time.time() - last_timer >= 0.2:
                    last_timer = time.time()
                    eng.on_timer()
                    # P&L update every PNL_UPDATE_MIN minutes from 09:30 until square-off
                    n_ = now_ist()
                    if pnl_out and at(C.RANGE_END) <= n_ <= at(C.SQUARE_OFF):
                        slot = (n_.hour * 60 + n_.minute) // getattr(C, "PNL_UPDATE_MIN", 5)
                        if slot != last_pnl_slot:
                            last_pnl_slot = slot
                            pnl_out(eng.pnl_report())
                    # hourly P&L to your own Telegram (10:30, 11:30, ... counted from 09:30)
                    if alert.enabled and at(C.RANGE_END) < n_ < at(C.SQUARE_OFF):
                        mins = (n_ - at(C.RANGE_END)).total_seconds() // 60
                        wslot = int(mins // getattr(C, "HOURLY_PNL_MIN", 60))
                        if last_wa_slot is None:
                            last_wa_slot = wslot
                        elif wslot != last_wa_slot:
                            last_wa_slot = wslot
                            alert.send(eng.pnl_report())
            except Exception as e:  # noqa: BLE001 - keep managing open positions
                log.exception("engine error")
                if time.time() - last_err_alert > 60:
                    alert(f"Engine error: {e!r}. Bot keeps running; check the log.", level="critical")
                    last_err_alert = time.time()
    except KeyboardInterrupt:
        alert("Bot stopped by operator. Exchange stop-losses remain; check Kite for open positions.", level="warn")
    finally:
        eng.save(force=True)
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass
        api.shutdown()
    alert(eng.summary())
    if eng.frozen:
        alert.send(eng.pnl_report(final=True))
    if pnl_out and eng.frozen:
        pnl_out(eng.pnl_report(final=True))
        pnl_out.flush()
    alert.flush()
    return 0


def close_directly(kite, symbols=None):
    """Bot not running: cancel the bot's open orders and close MIS positions straight away.
    symbols=None means every stock of this month's list."""
    from orb_core import round_tick
    import rebalance
    if symbols is None:
        p_ = rebalance.load_picks(now_ist().strftime("%Y-%m"))
        symbols = {r["symbol"] for r in p_["picks"]} if p_ else set(rebalance.universe())
    symbols = set(symbols)
    for o in kite.orders():
        if (str(o.get("tag") or "").startswith(C.ORDER_TAG_PREFIX) and o["status"] in ("OPEN", "TRIGGER PENDING")
                and o["tradingsymbol"] in symbols):
            kite.cancel_order(variety="regular", order_id=o["order_id"])
            print("cancelled", o["tradingsymbol"], o["order_id"])
    pos = [p for p in kite.positions()["net"] if p["product"] == "MIS" and p["exchange"] == "NSE"
           and p["tradingsymbol"] in symbols and p["quantity"]]
    if not pos:
        print("No open positions.")
        return
    ltp = kite.ltp([f"NSE:{p['tradingsymbol']}" for p in pos])
    for p in pos:
        last = ltp[f"NSE:{p['tradingsymbol']}"]["last_price"]
        qty = abs(p["quantity"])
        txn = "SELL" if p["quantity"] > 0 else "BUY"
        price = round_tick(last * (0.99 if txn == "SELL" else 1.01), 0.05, "down" if txn == "SELL" else "up")
        oid = kite.place_order(variety="regular", exchange="NSE", tradingsymbol=p["tradingsymbol"],
                               transaction_type=txn, quantity=qty, product="MIS", order_type="LIMIT",
                               price=price, validity="DAY", tag=C.ORDER_TAG_PREFIX + "K")
        print("exit", txn, qty, p["tradingsymbol"], "limit", price, "order", oid)


def flatten():
    """Kill switch: close everything and keep the bot OFF (also on later days) until you delete the KILL file."""
    setup_logging(C.LOG_DIR)
    C.KILL_FILE.write_text(f"kill requested {now_ist().isoformat()}\n")
    lock = take_lock()
    if lock is None:
        print("Bot is running: KILL file written. It will close all its positions within a second or two.")
        print(f"Delete {C.KILL_FILE} afterwards so the bot trades again on the next day.")
        return 0
    print("Bot is not running: closing positions directly.")
    from auth import connect_existing
    kite, _, _ = connect_existing()
    close_directly(kite)
    print(f"Done. Check Kite. Delete {C.KILL_FILE} to let the bot trade again.")
    lock.close()
    return 0


def squareoff():
    """Square off now, for today only: python main.py squareoff            (all stocks)
                                         python main.py squareoff IFCI CUPID (just these)
    The bot closes the positions, takes no more trades in them today, and trades normally tomorrow."""
    setup_logging(C.LOG_DIR)
    syms = [x.upper() for x in sys.argv[2:]]
    today = now_ist().date().isoformat()
    with C.SQUAREOFF_FILE.open("a") as f:
        for x in (syms or ["ALL"]):
            f.write(f"{today} {x}\n")
    lock = take_lock()
    if lock is None:
        print(f"Bot is running: it will close {'ALL positions' if not syms else ', '.join(syms)} within 2 seconds "
              "and take no more trades in them today. Check with: python main.py status")
        return 0
    print("Bot is not running: closing directly.")
    from auth import connect_existing
    kite, _, _ = connect_existing()
    close_directly(kite, syms or None)
    lock.close()
    print("Done. Check Kite.")
    return 0


def status():
    f = state_file()
    if not f.exists():
        print("No state for today yet.")
        return 0
    d = json.loads(f.read_text())
    print(f"date {d['date']}  ranges fixed: {d['frozen']}  halted: {d['halted'] or 'no'}  orders sent: {d['orders_sent']}")
    tot = 0
    for sym, s in sorted(d["stocks"].items(), key=lambda kv: kv[1]["state"]):
        if s["state"] in ("ENTERING", "PROTECTING", "OPEN", "EXITING") or s["qty"]:
            tot += s["realized"]
            print(f"{sym:12s} {s['state']:10s} side {s['side']:+d} qty {s['qty']:5d} entry {s['entry']:9.2f} "
                  f"stop {s['stop']:9.2f} pnl {s['realized']:9.0f}  {s['reason']}")
    counts = {}
    for s in d["stocks"].values():
        counts[s["state"]] = counts.get(s["state"], 0) + 1
    print("states:", counts, f" booked net Rs {tot:,.0f}")
    return 0


def check():
    """No orders: login, server IP, this month's picks and today's money split."""
    setup_logging(C.LOG_DIR)
    from auth import connect_existing
    import requests
    kite, _, _ = connect_existing()
    say = lambda msg, level="info": print(msg)  # noqa: E731
    print("login OK:", kite.profile()["user_id"])
    print("server public IP (must be whitelisted in developers.kite.trade):", requests.get("https://api.ipify.org", timeout=5).text)
    print("server time:", datetime.now().astimezone(), "| IST:", now_ist())
    picks = month_picks(kite, say)
    print(f"stocks for {picks['month']} (built {picks['built']}):")
    for r in picks["picks"]:
        print(f"  {r['rank']:2d} {r['symbol']:12s} range {r['range_pct']:.2f}%  turnover {r['turnover_cr']:.0f} cr  weight {r['weight']:.2f}x")
    inst = load_instruments(kite, say, [r["symbol"] for r in picks["picks"]])
    budgets, capital, skipped, lines = money_split(kite, say, picks, inst)
    print(f"capital the bot would use now: Rs {capital:,.0f}")
    print("\n".join("  " + x for x in lines))
    return 0


def pnltest():
    """Send a test message to the P&L chat (TELEGRAM_PNL_CHAT_ID) and to your own alert chat."""
    setup_logging(C.LOG_DIR)
    p = make_pnl_sender()
    if p is None:
        print("TELEGRAM_PNL_CHAT_ID is empty in env/.env")
        return 1
    p("ORB live: test message. P&L updates will arrive here every "
      f"{getattr(C, 'PNL_UPDATE_MIN', 5)} minutes from 09:30 to 15:05 on trading days.")
    p.flush()
    print("Sent. If it did not arrive, check the bot is an admin of the channel and the chat id is right.")
    return 0


def tgtest():
    """Send yourself a Telegram message, then wait up to 2 minutes for your reply."""
    setup_logging(C.LOG_DIR)
    a, inbox = make_alerter(), make_inbox()
    if not a.enabled:
        print("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID are empty in env/.env")
        return 1
    inbox.new_texts()
    a("Test message. Reply 'Request token updated' here within 2 minutes.")
    a.flush()
    print("Sent. Now reply 'Request token updated' to the bot in Telegram...")
    end = time.time() + 120
    while time.time() < end:
        texts = inbox.new_texts()
        if any(is_ack(x) for x in texts):
            a("Got your reply. Telegram is working both ways.")
            a.flush()
            print("Reply received. All good.")
            return 0
        time.sleep(3)
    print("No reply seen. Check TELEGRAM_CHAT_ID is your own chat id.")
    return 1


def calltest():
    """Ring your phone once through CallMeBot's Telegram call."""
    setup_logging(C.LOG_DIR)
    c = make_caller()
    if not c.enabled:
        print("CALLMEBOT_TELEGRAM_USER is empty in env/.env")
        return 1
    c._call("This is a test call from your trading bot.")
    print("Call requested. Your Telegram app should ring within a minute.")
    return 0


def rebalance_cmd():
    setup_logging(C.LOG_DIR)
    import rebalance
    from auth import connect_existing
    kite, _, _ = connect_existing()
    month = sys.argv[2] if len(sys.argv) > 2 else now_ist().strftime("%Y-%m")
    pool = load_instruments(kite, lambda msg, level="info": print(msg), rebalance.universe())
    rebalance.build(kite, pool, month)
    return 0


def ordertest():
    """Check the exact order calls the bot uses, with 1 share and prices that cannot fill.

    Places a BUY SL order 3% above the price (won't trigger), trails it, turns it into a LIMIT
    order 3% below the price (won't fill), then cancels it. Run after 09:15 on a trading day.
    """
    setup_logging(C.LOG_DIR)
    from auth import connect_existing
    from orb_core import round_tick
    kite, _, _ = connect_existing()
    sym = sys.argv[2] if len(sys.argv) > 2 else "IDEA"
    tick = float(next(r["tick_size"] for r in kite.instruments("NSE") if r["tradingsymbol"] == sym))
    ltp = kite.ltp([f"NSE:{sym}"])[f"NSE:{sym}"]["last_price"]
    print(f"{sym} ltp {ltp} tick {tick}")

    def show(oid, what):
        time.sleep(1.5)
        o = kite.order_history(oid)[-1]
        print(f"  {what}: status={o['status']} type={o['order_type']} trigger={o['trigger_price']} "
              f"price={o['price']} tag={o.get('tag')} {o.get('status_message') or ''}")
        return o
    trig = round_tick(ltp * 1.03, tick, "up")
    oid = kite.place_order(variety="regular", exchange="NSE", tradingsymbol=sym, transaction_type="BUY", quantity=1,
                           product="MIS", order_type="SL", trigger_price=trig, price=round_tick(trig * 1.005, tick, "up"),
                           validity="DAY", tag=C.ORDER_TAG_PREFIX + "T1")
    o = show(oid, "1 placed SL")
    try:
        if o["status"] != "TRIGGER PENDING":
            print("FAIL: SL order not pending. Fix this before going live.")
            return 1
        trig2 = round_tick(ltp * 1.025, tick, "up")
        kite.modify_order(variety="regular", order_id=oid, order_type="SL", trigger_price=trig2,
                          price=round_tick(trig2 * 1.005, tick, "up"), quantity=1)
        show(oid, "2 trailed SL")
        kite.modify_order(variety="regular", order_id=oid, order_type="LIMIT", price=round_tick(ltp * 0.97, tick, "down"),
                          quantity=1)
        o = show(oid, "3 SL -> LIMIT")
        ok = o["order_type"] == "LIMIT" and o["status"] == "OPEN"
        print("SL -> LIMIT modify works" if ok else
              "NOTE: SL -> LIMIT modify did not apply; the bot falls back to cancel + new exit order (still safe).")
    finally:
        try:
            kite.cancel_order(variety="regular", order_id=oid)
            show(oid, "4 cancelled")
        except Exception as e:  # noqa: BLE001
            print("cancel:", e, "-> CHECK KITE and cancel order", oid, "by hand")
    print("Order test finished. No shares were bought.")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    fn = {"run": run, "flatten": flatten, "status": status, "check": check, "ordertest": ordertest, "rebalance": rebalance_cmd, "pnltest": pnltest, "tgtest": tgtest, "calltest": calltest,
          "squareoff": squareoff}.get(cmd)
    if fn is None:
        print(__doc__)
        sys.exit(1)
    sys.exit(fn())
