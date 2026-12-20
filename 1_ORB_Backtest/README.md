# 1. ORB backtest: research and results

All tests use 1-minute NSE data (Jan 2022 - 17 Nov 2026), Rs 20,000 margin x 5 leverage per trade, fixed
size (no compounding). The raw price data is not included (several GB); the scripts expect it in `data/`.

## selection_and_results/  (which stocks to trade)
- `orb213_optimise.py`: grid of 2,352 set-ups (how many stocks, ranking window, turnover floor, market
  direction filter, range size, entry time), all using only data known before the trade. Chosen on 2025-26,
  checked on 2022-24.
- `orb213_final.py`: the winning rule, monthly top 10 by 60-day range among stocks with turnover >= Rs 100 cr.
- `orb213_sizing.py`, `orb213_momentum.py`: tests of position weighting and of momentum-based picking
  (momentum was rejected).
- `report/`: full grid, trades, equity curve, monthly picks, per-stock and yearly results.
- `README.md`: detailed results. These numbers use the original exit (target 2R, trail 0.5, square-off 15:12)
  and a flat Rs 20 per order, so they are higher than the final figures below.

## exit_rule_test/  (how to exit)
- Entries fixed, only the exit varied: break-even stops, partial booking, time stops, earlier square-off,
  chandelier, VWAP exit, trail and target grids. Actual Zerodha charges, square-off 15:05.
- `exits.py` (engine), `grid.py`, `grid2.py`, `grid3.py`; helpers `base.py`, `prep.py`, `run.py`.
- `report/`: grid results and the trade list of the adopted exit.
- `README_exits.md`: full write-up.

## Final rule and results (what the live bot trades)
Stop 1R, trailing by 80% of the move, target 3R, square-off 15:05. Rs 2 lakh capital, real charges, no slippage.

| Exit | PF | %/yr | 2022-24 | 2025-26 | Sharpe | Max DD | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Old: trail 0.5, target 2R | 1.17 | 128 | 135 | 119 | 1.95 | -75k | 179 | 68 | 121 | 130 | 94 |
| **Final: trail 0.8, target 3R** | 1.20 | 145 | 150 | 137 | 2.25 | -70k | 187 | 78 | 147 | 135 | 123 |

Nearby settings (trail 0.7-0.9, target 2.5-4R) all give 133-145%/yr, so the choice sits on a plateau.
