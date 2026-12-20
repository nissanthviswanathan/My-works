# Better exit for the live ORB rule (8 Dec 2026)

Entries unchanged: monthly top 10 by 60-day range (turnover >= Rs 100 cr), plain ORB, 15-min range, entry range +/- 3% R,
first breakout per stock per day. Only the exit changes. Apr 2022 - 17 Nov 2026, Rs 20k x 5 per trade, capital Rs 2 L,
real Zerodha charges, no slippage. Train = 2022-24, test = 2025-26. Square-off 15:05 (as the live bot) unless noted.
The harness reproduces the earlier backtest exactly at 15:12 (10,690 trades, Rs 12.19 L).

## Recommendation: trail the stop by 80% of the move (not 50%) and move the target from 2R to 3R

| Exit | PF | %/yr all | 2022-24 | 2025-26 | Sharpe | Max DD | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Live: stop 1R, trail 0.5, target 2R | 1.17 | 128 | 135 | 119 | 1.95 | -75k | 179 | 68 | 121 | 130 | 94 |
| **Stop 1R, trail 0.8, target 3R** | 1.20 | 145 | 150 | 137 | 2.25 | -70k | 187 | 78 | 147 | 135 | 123 |
| Stop 1R, trail 0.9, target 3R | 1.21 | 143 | 146 | 140 | 2.28 | -66k | 176 | 77 | 146 | 134 | 129 |

Better in every year, better in 35 of 56 months, 10 losing months instead of 13. Neighbours (trail 0.7-0.9, target 2.5-4R)
all give 133-145%/yr, so it is a plateau, not one lucky setting. Trail 1.0 (fixed 1R distance) and stop 1.1R are worse.
In plain words: the stop still starts 1R away; for every Rs 1 the trade moves your way the stop moves Rs 0.80 (now Rs 0.50),
so it reaches break-even after +1.25R (now +2R); take profit at 3R (now 2R).

## What did not help (report/grid1_sq1512.csv, at 15:12)
- Break-even / lock-profit after +0.5 to +1.5R: no better than base (118-137%/yr).
- Book half at 0.5/1/1.5R: worse (65-124%).
- Time stop (out after 15-120 min if not in profit): worse (1-123%).
- Earlier square-off: big loss (14:30 96%, 14:00 62%, 12:00 negative). Late-day moves carry the strategy.
- Giveback (keep 50-70% of open profit after 1R): worse (105-116%).
- Fixed-distance chandelier 0.5-1R: worse; 1.5R about equal.
- VWAP close-cross exit: worse on 2022-24, better on 2025-26 only; not reliable.
- Tighter initial stop 0.75R alone: about equal on returns, smaller drawdown.
- For reference: square-off at 15:12 instead of 15:05 adds ~4 pts/yr (base 132%, new rule 150%).

Files: exits.py (entry + exit engine, needs new_strategies/base.py, run.py, prep.py data), grid.py, grid2.py, grid3.py,
report/grid1_sq1512.csv, report/grid2_sq350.csv, report/grid3.csv, report/trades_trail08_tgt3.csv.gz.
