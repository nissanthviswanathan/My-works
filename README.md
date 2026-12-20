# ORB intraday strategy: research and live trading

Author: Nissanth V ([resume](Resume_Algo_trading.pdf))

Opening range breakout (ORB) on liquid, high-volatility NSE stocks, intraday (MIS), 1-minute data.

| Folder | What it shows |
|---|---|
| `1_ORB_Backtest/` | How the rule was found and tested: code, parameter grids and results, Apr 2022 to Nov 2026 |
| `2_Live_Intraday_Bot/` | The bot that trades the rule live on Zerodha Kite Connect: code, tests, deployment files |

## The strategy in short
1. Each month, from a pool of 213 NSE stocks, keep those with median daily turnover of at least Rs 100 crore
   over the last 60 days, and pick the 10 with the highest average daily range ((high - low) / close).
2. Each day, the opening range is the 09:15-09:29 high and low (R = high - low). Buy at high + 3% of R or
   short at low - 3% of R, whichever comes first. One trade per stock per day.
3. Stop 1R, trailing by 80% of the favourable move; target 3R; square off at 15:05.

## Headline backtest (Apr 2022 - 17 Nov 2026)
Rs 2 lakh capital (Rs 20,000 margin x 5 per trade, no compounding), actual Zerodha intraday charges, no slippage.

| PF | Return/yr on capital | Sharpe | Max drawdown | Profitable years |
|---|---|---|---|---|
| 1.20 | 145% | 2.25 | -Rs 70k | 5 of 5 (2022-26) |

Train period 2022-24: 150%/yr. Out of sample 2025-26: 137%/yr.

No credentials, account details or server details are included. The bot reads its keys from `env/.env`,
which is not part of this folder; only the empty template `env/.env.example` is.
