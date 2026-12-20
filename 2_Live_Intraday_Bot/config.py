"""All settings for the ORB live bot.

Strategy ("highest 60-day range", chosen 1 Dec 2026, research in orb213/):
  * Each month: from the 213-stock pool (universe.csv) keep stocks with median daily turnover >= Rs 100 crore
    over the last 60 trading days, rank by 60-day average daily range (high-low)/close, trade the top 10.
  * Money: the whole available margin in the account (read each morning) is split across the 10 stocks by
    their past 6 months of ORB results (see rebalance.py). If a stock's share cannot buy one share that day,
    the stock is skipped and its money goes to the others. Leverage 5x MIS (or the stock's own MIS leverage
    if Zerodha gives less).
  * Plain ORB, every breakout: range 09:15:00-09:29:59 (R = high - low), buy at high + 3% R, short at
    low - 3% R, first side touched only, one trade per stock per day. Stop 1R from the fill, trailed by 80%
    of the favourable move on completed 1-min candles; target 3R; square off at 15:05.
    The bot watches the trailing stop itself and exits on it. The stop-loss order on the exchange is the
    safety net and is moved only each time price has gone another R/4 in our favour.
"""
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# ---------------------------------------------------------------- MONEY
CAPITAL_USE_FRAC = 0.97         # use 97% of the account's available margin (rest covers charges)
CAPITAL_LIMIT = None            # optional cap in Rs on the money the bot uses, e.g. 50_000. None = whole account
EQUAL_WEIGHTS = True            # True = same money for each of the 10 stocks; False = weight by past 6-month ORB result
MARGIN_PER_STOCK = None         # e.g. 20_000 = fixed Rs 20k margin per stock (capped by the account); None = split the account
MAX_LEVERAGE = 5                # MIS leverage; a stock where Zerodha gives less uses its own (checked each morning)

# ---------------------------------------------------------------- RISK
MAX_DAILY_LOSS_PCT = 0.10       # close everything and stop for the day if the day's loss reaches 10% of capital
MAX_ORDERS_PER_DAY = 400        # hard stop on runaway order loops

# ---------------------------------------------------------------- STRATEGY
TOP_N = 10                      # stocks traded each month
LOOKBACK_DAYS = 60              # window for range and turnover
MIN_TURNOVER_CR = 100           # median daily turnover floor, Rs crore
WEIGHT_LOOKBACK_MONTHS = 6      # ORB results used for the money split
WEIGHT_BASE, WEIGHT_FLOOR, WEIGHT_CAP = 0.02, 0.25, 2.0
MAX_OPEN_POSITIONS = TOP_N
RANGE_START = time(9, 15)
RANGE_END = time(9, 30)          # range uses ticks before this time
BUFFER_FRAC = 0.03               # trigger = range edge +/- 3% of R
STOP_R = 1.0
TARGET_R = 3.0          # was 2.0 (exit test 8 Dec 2026)
TRAIL_FRAC = 0.8        # was 0.5 (exit test 8 Dec 2026)
MIN_RANGE_PCT = 0.0              # no range filter (every breakout)
USE_MARKET_FILTER = False        # no market-direction filter
SQUARE_OFF = time(15, 5)         # no new entries from this time; all positions closed at it.
                                 # Zerodha refuses new MIS orders from 15:12, so we must be out before that.
MONEY_READ_AT = time(9, 12)      # read the account's available margin at this time (not at 07:00), so money added in the morning counts
SESSION_END = time(15, 25)       # bot exits after this
PNL_UPDATE_MIN = 5               # P&L message to TELEGRAM_PNL_CHAT_ID every 5 minutes (09:30-15:05)
LOGIN_DEADLINE = time(9, 25)     # stop waiting for the morning login after this
LOGIN_REMIND_EVERY_MIN = 10      # until you log in: Telegram reminder every 10 minutes ...
LOGIN_CALL_FROM = time(7, 30)    # ... and from 07:30 also a Telegram phone call (CallMeBot) every 10 minutes
LOGIN_ACK_WORDS = ("token updated", "updated", "awake", "stop")   # your Telegram reply that stops the calls
HOURLY_PNL_MIN = 60              # P&L to your Telegram every 60 minutes while trading (plus the final one)

# ---------------------------------------------------------------- EXECUTION
FREEZE_GRACE_S = 2               # wait this long after 09:30:00 for late ticks before fixing ranges
ENTRY_LIMIT_BUFFER_PCT = 0.005   # entry is a LIMIT order this far through the price (acts like a protected market order)
EXIT_LIMIT_BUFFER_PCT = 0.01     # exits are LIMIT orders this far through the price
STOP_LIMIT_BUFFER_PCT = 0.005    # stop-loss order: SL trigger at the stop, limit this far beyond it
MAX_CHASE_R = 0.5                # skip an entry if price is already more than 0.5R past the trigger (e.g. after a feed gap)
TRAIL_SEND_STEP_R = 0.25         # move the exchange stop each time price goes another R/4 in our favour
MAX_STOP_MODIFICATIONS = 20
ENTRY_TIMEOUT_S = 8              # cancel an unfilled entry after this; keep any partial fill
EXIT_REQUOTE_S = 4               # re-price an unfilled exit order after this
TICK_STALE_S = 15                # ignore ticks older than this
ORDER_RATE_PER_SEC = 8           # Kite allows 10 orders/sec; stay under it
API_RATE_PER_SEC = 8
API_WORKERS = 4
ORDER_TAG_PREFIX = "orb"

# ---------------------------------------------------------------- FILES
WORK_DIR = Path(__file__).resolve().parent
ENV_DIR = WORK_DIR / "env"                 # git-ignored. Your credentials live only here
ENV_FILE = ENV_DIR / ".env"                # KITE_API_KEY, KITE_API_SECRET, KITE_REQUEST_TOKEN (+ optional TELEGRAM_*)
SESSION_FILE = ENV_DIR / ".kite_session.json"
UNIVERSE_FILE = WORK_DIR / "universe.csv"
PICKS_DIR = WORK_DIR / "picks"
LOG_DIR = WORK_DIR / "logs"
KILL_FILE = WORK_DIR / "KILL"
SQUAREOFF_FILE = WORK_DIR / "SQUAREOFF"   # written by "main.py squareoff": close now, no more trades today (resets next day)
LOCK_FILE = WORK_DIR / ".orb_live.lock"
