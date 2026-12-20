# ORB live bot: "highest 60-day range" (Zerodha Kite Connect, Ubuntu server)

**Real money, real orders.** There is no paper mode.

## The strategy

**Each month (on its first trading day, automatically):**
1. Start from the 213-stock pool (`universe.csv`: the original 106 plus the 107 new ones).
2. Keep stocks whose median daily turnover over the last 60 trading days is at least ₹100 crore.
3. Rank them by average daily range, (high − low) / close, over those 60 days. **Trade the top 10 for the whole month.**
4. **Money**: by default every stock gets the **same** money (`EQUAL_WEIGHTS = True`). The file still records a weight per stock from its last 6 months of ORB results (max(avg R, 0) + 0.02, scaled to average 1, clipped 0.25x to 2x); set `EQUAL_WEIGHTS = False` to split by those weights instead.

The month's list and weights are saved in `picks/YYYY-MM.csv` and `.json`. With data up to 27 Nov this gives the same 10 stocks for December as the research: PCJEWELLER, SKYGOLD, AEGISLOG, TDPOWERSYS, WELCORP, POLICYBZR, CHENNPETRO, IFCI, PINELABS, OLAELEC.

**Each morning:**
- At 09:12 the bot reads your account's **available margin** from Kite and uses 97% of it (so money added in the morning counts). You can cap it with `CAPITAL_LIMIT` in `config.py`.
- It splits that equally across the 10 stocks (or a fixed amount each if you set `MARGIN_PER_STOCK`, e.g. 20_000). Position value = the stock's share × 5 (MIS). If Zerodha gives a stock less than 5x, that stock's own leverage is used instead.
- If a stock's share can't buy even 1 share, it is **skipped for the day** and its money is shared among the others in proportion.

**Each trade (plain ORB, every breakout, long or short):**
- Opening range = high and low from 09:15:00 to 09:29:59. R = high − low.
- Buy at range high + 3% of R, or short at range low − 3% of R. The first side touched is the trade. One trade per stock per day.
- Stop 1R from the fill. It trails by 80% of the best favourable move on completed 1-minute candles (`TRAIL_FRAC = 0.8`).
- Target 3R (`TARGET_R = 3.0`). Everything is squared off at 15:05, leaving 7 minutes to retry any exit before (Zerodha refuses new MIS orders from 15:12).
- The bot watches the trailing stop itself and exits when it is hit. The stop-loss order on the exchange is the safety net if the server dies. It is moved up only each time price has gone **another R/4 in your favour**, which means at most about 8 changes per trade (Kite allows 25).

## Your credentials: `env/.env`

All Zerodha credentials live in one file, `env/.env`. The `env/` folder is git-ignored (only the template `env/.env.example` is kept). The code never prints or logs what is in it.

```
KITE_API_KEY=...          # once
KITE_API_SECRET=...       # once
KITE_REQUEST_TOKEN=...    # every trading morning
TELEGRAM_BOT_TOKEN=       # optional alerts (for you)
TELEGRAM_CHAT_ID=
TELEGRAM_PNL_CHAT_ID=     # optional P&L-only channel for friends (TELEGRAM_PNL_BOT_TOKEN= to use a different bot)
CALLMEBOT_TELEGRAM_USER=  # optional wake-up calls from 07:30, your Telegram @username
```

The access token that comes out of the login is stored in `env/.kite_session.json` (owner-only permissions).

## Daily routine (about 1 minute)

The bot starts by itself at **07:00 IST** on weekdays and waits for you.

1. Open the login link. Get it once with `.venv/bin/python auth.py url` and bookmark it; it never changes. Log in to Zerodha.
2. You land on your redirect page. Its address contains `request_token=XXXX`.
3. On the server, run `nano ~/orb_live/env/.env`, replace the `KITE_REQUEST_TOKEN=` value with XXXX (or the whole address) and save.
4. Within 15 seconds the bot logs in. It builds the month's list if it's the first trading day, works out today's money split and sends it to you (Telegram, and the log).

A request token is valid only a few minutes and only once, so paste it right after logging in. Do it any time between 07:00 and 09:10 for a clean start. The bot waits until 09:25, then gives up for the day.

## P&L updates for friends (Telegram channel)

Every 5 minutes from 09:30 to 15:05 the bot posts a short P&L message to `TELEGRAM_PNL_CHAT_ID`, plus a final one after square-off. The message has net today, booked vs open, the trade count, and each stock's P&L. It never includes your account balance, orders or alerts, which go only to `TELEGRAM_CHAT_ID`. Test it with `python main.py pnltest`.

Example:
```
ORB live 01 Dec 11:35 IST
Net today: Rs +142  (booked +96, open +46)
Trades: 5  |  closed 3 (2 won, 1 lost)  |  open 2
  IFCI LONG 59 @ 58.70 -> 59.10  Rs +21
  ...
```

## Telegram alerts and wake-up calls

**Mornings, until you log in:** a "LOGIN NEEDED" Telegram message every 10 minutes from 07:00, and from 07:30 also a phone call (your Telegram app rings, via the free CallMeBot service) every 10 minutes. Both stop when the pasted token logs in, or as soon as you reply **Request token updated** to the bot. If you reply but haven't pasted the token yet, the bot keeps checking env/.env quietly until 09:25.

**During the day** (to `TELEGRAM_CHAT_ID`): every ENTRY and EXIT, warnings and errors, the morning capital split, P&L every hour (10:30, 11:30 ...), and the final P&L and day summary. The friends' channel keeps its 5-minute P&L.

Setup (once):
1. In Telegram, open @BotFather, send `/newbot`, follow the steps and copy the token into `TELEGRAM_BOT_TOKEN`.
2. Open your new bot and press Start. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the number after `"chat":{"id":` into `TELEGRAM_CHAT_ID`.
3. Calls: set a Telegram username (Settings → Username). On callmebot.com → Telegram Call API, do the one-time authorise step. Put `CALLMEBOT_TELEGRAM_USER=@yourname` in `env/.env`.
4. Test: `python main.py tgtest` (reply to the bot when asked) and `python main.py calltest`.

## Safety

- **Max daily loss**: 10% of the day's capital (`MAX_DAILY_LOSS_PCT`). When hit, it closes everything and stops for the day. It counts booked plus open P&L after estimated charges, and also checks Zerodha's own position P&L every 30 s.
- **Square off yourself (today only)**: `.venv/bin/python main.py squareoff` closes every position within 2 seconds, cancels the stop orders and takes no more trades today. `main.py squareoff IFCI CUPID` does it for just those stocks. The bot trades normally the next day, with nothing to delete.
- **Closing in the Kite app**: if you exit a position yourself in Kite, the bot notices within about a minute (two position checks), books it as "closed by you in Kite", cancels its stop order and takes no more trades in that stock today. `squareoff` is still the cleaner way, because the stop order is cancelled at once.
- **Kill switch**: `.venv/bin/python main.py flatten` closes all bot positions and cancels its orders. It writes a `KILL` file; the bot won't trade until you delete it. You can also exit from the Kite app.
- **Every position has an exchange stop-loss.** If the stop order is rejected, the position is closed at once.
- **Order failures**: a network error is resolved by finding the order by its unique tag, never by blindly re-sending. Rejected entries skip that stock. Exits are re-priced every 4 s until filled, with alerts. Stray orders are cancelled.
- **Limits**: orders stay at 8 per second (Kite allows 10), and there is a daily order cap.
- **Restarts**: state is saved to `logs/state_<date>.json`. After a crash, systemd restarts the bot within 15 s and it resumes its positions with the same money split. If it starts after 09:30, it rebuilds ranges from 1-minute history and skips stocks that have already broken out.
- **Logs**: `logs/orb_live.log`, `logs/trades.csv` (every trade with estimated real charges), and `journalctl -u orb-live`.

## How orders are sent

- **Entry**: a LIMIT order 0.5% through the price, so it fills at once but never worse than 0.5%. Anything unfilled after 8 s is cancelled; a partial fill is kept.
- **Stop**: an SL order with the trigger at the stop and the limit 0.5% beyond.
- **Exit**: the bot changes that same SL order into a LIMIT order 1% through the price, so there are never two exit orders. If Zerodha refuses, it cancels the stop and sends a fresh exit.
- No MARKET or SL-M orders are used, so Zerodha's `market_protection` rule does not apply.

## Commands

| Command | What it does |
|---|---|
| `python main.py run` | The bot (systemd runs it at 07:00) |
| `python main.py status` | Each stock's state today, open positions, booked P&L |
| `python main.py squareoff [SYMBOL ...]` | Close now (all, or just these stocks), no more trades in them today |
| `python main.py flatten` | Kill switch: close everything and stay off until you delete `KILL` |
| `python main.py check` | No orders: login, server IP, this month's 10 stocks, and the money split the bot would use now |
| `python main.py ordertest` | After 09:15: places a 1-share SL order that can't trigger, trails it, turns it into a LIMIT that can't fill, then cancels it |
| `python main.py tgtest` | Send yourself a Telegram test and check your reply is read |
| `python main.py calltest` | Ring your phone once (Telegram call) |
| `python main.py rebalance [YYYY-MM]` | Build a month's list now, for example `rebalance 2027-01` on the evening of the last trading day (takes about 2 minutes) |
| `python auth.py` / `python auth.py url` | Log in now from env/.env / print the login link |

## Files

| File | What it does |
|---|---|
| `config.py` | All settings |
| `universe.csv` | The 213-stock pool |
| `rebalance.py` | Monthly pick and weights (Kite daily and 1-minute history) |
| `engine.py` | One trading state machine per stock |
| `orb_core.py` | Pure maths: ranges, trailing, stock selection, weights, money split, ORB result of a day |
| `auth.py` | Login from env/.env |
| `kite_api.py`, `alerts.py` | Rate-limited Kite calls; logs and Telegram |
| `deploy/` | systemd service and timer (07:00 IST, weekdays) |
| `tests/` | Unit and scenario tests; `replay.py` runs historical candles through the live engine and compares it with the backtest |

---

## Hosting on a Linux (Ubuntu) cloud server

### 0. Zerodha side (once)

1. You need the paid **Connect** plan on developers.kite.trade. It gives the live data feed and the historical candles the monthly pick needs.
2. **Static IP**: run `curl ifconfig.me` on the server. Add that IP under developers.kite.trade → Profile → IP Whitelist. API orders from any other IP are refused, and the exchange allows only one change a week.
3. Note your app's Redirect URL. Any URL works; you only copy the address you land on.
4. MIS must be enabled on the account.

### 1. Copy the code to the server (Windows PowerShell)

```powershell
scp -i "PATH_TO_YOUR_SSH_KEY" "PATH_TO\orb_live.zip" ubuntu@YOUR_SERVER_IP:/home/ubuntu/
```

If you already ran the earlier version, stop it first with `sudo systemctl stop orb-live`. Then move the old folder aside with `mv ~/orb_live ~/orb_live_old`.

### 2. Install (on the server)

```bash
sudo apt update && sudo apt install -y python3-venv unzip
cd ~ && unzip orb_live.zip && cd ~/orb_live
sudo timedatectl set-timezone Asia/Kolkata && timedatectl     # "System clock synchronized: yes"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v              # all tests must pass
```

### 3. Credentials

```bash
cp env/.env.example env/.env
chmod 700 env && chmod 600 env/.env
nano env/.env        # paste KITE_API_KEY and KITE_API_SECRET (and Telegram if you want), save
```

For Telegram, message @BotFather and send `/newbot` to get the token. Then send your bot a message and open `https://api.telegram.org/bot<TOKEN>/getUpdates` to read your chat id.

### 4. First login and check

Log in, paste the request token into `env/.env` as above, then:

```bash
.venv/bin/python auth.py          # "Logged in as ..."
.venv/bin/python main.py check    # IP, this month's 10 stocks, today's money split
```

### 5. Daily schedule

```bash
sudo cp deploy/orb-live.service deploy/orb-live.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now orb-live.timer
systemctl list-timers | grep orb       # next run 07:00 IST
```

To start the bot by hand on a day: `sudo systemctl start orb-live`. To watch it: `journalctl -u orb-live -f` and `.venv/bin/python main.py status`.

On an exchange holiday the bot sees no market data and stops by 09:32.

### Going live safely

For the first days, set `CAPITAL_LIMIT = 50_000` (or similar) in `config.py`, so the bot uses only part of the account. Run `main.py ordertest` once after 09:15. Remove the limit when you're happy.

## Known differences from the backtest

- Live fills happen at real ticks. The backtest filled exactly at the trigger, stop or target.
- Charges are real Zerodha intraday charges, about ₹82 per ₹1 lakh round trip.
- Position sizes follow your actual account margin (compounding as the account grows or shrinks). The backtest used a fixed ₹2 lakh.
- The 6-month ORB weights are computed from Kite's 1-minute history at each month start. The research used 250 days.
