# 2. Live intraday ORB bot (Zerodha Kite Connect)

Python bot that trades the rule from `1_ORB_Backtest` with real orders, running on a Linux cloud server
under a systemd timer every trading morning.

## What it does
- **Monthly:** builds the list of 10 stocks from 60 days of Kite history (`rebalance.py`, pool in `universe.csv`).
- **Daily:** reads the account's available margin at 09:12, splits it across the 10 stocks, and uses each
  stock's actual MIS leverage (up to 5x).
- **Trading:** live tick feed (KiteTicker), opening range 09:15-09:29, limit entries on breakout, a stop-loss
  order on the exchange as a safety net, trailing stop and 3R target managed by the bot, square-off at 15:05,
  10% daily loss limit, restart-safe state.
- **Alerts:** optional Telegram messages for entries, exits, P&L and login reminders.

## Files
| File | Role |
|---|---|
| `main.py` | Entry point and commands (run, check, status, squareoff, tests of alerts) |
| `engine.py` | Order and position state machine |
| `orb_core.py` | Strategy logic shared with the backtest |
| `rebalance.py` | Monthly stock selection |
| `auth.py`, `kite_api.py` | Zerodha login and rate-limited API calls |
| `alerts.py` | Logging and Telegram |
| `config.py` | All settings |
| `backtest_days.py`, `download_days.py` | Re-run recent days on Kite candles to compare live vs backtest |
| `tests/`, `replay_data/` | Unit and scenario tests, plus a replay on 8 stocks (Jun-Nov 2026) that matched the backtest on 893 of 893 trades |
| `deploy/` | systemd service and timer |
| `SETUP_GUIDE.md` | Full rules, setup and daily operation |

## Credentials
None are included. The bot reads them from `env/.env`, which is git-ignored and not in this folder.
`env/.env.example` is the empty template.

Run the tests: `python -m unittest discover -s tests -v`
