# Best ORB set-up on the 213-stock pool (106 old + 107 new), chosen on 2025-26

Data: 1-min, 3 Jan 2022 to 17 Nov 2026 (the 106-stock files end on 17 Nov). Money: Rs 20,000 per trade x 5 = Rs 1 lakh
exposure, fixed (no compounding), Rs 20 per order. No slippage. Engine unchanged: range 09:15-09:29, buy at
range high + 3% of range / sell at range low - 3%, target 2R, stop 1R trailing by half the gain, square-off 15:12,
one trade per stock per day.

## How it was chosen
2,352 combinations (orb213_optimise.py, report/grid_all.csv), all using only data known before the trade:
- stocks: all 213, or each month the top N (10/20/35/50) by average daily range over the past 60/120/250 days,
  only among stocks with median turnover over the past 60 days >= 0/50/100/200 crore
- direction: all breakouts, or only in the market's 09:30 direction
- range size: >= 0 to 2.0% of the open
- entry time: any, by 10:30, by 12:00
Ranked by 2025-26 return on capital (needs >= 250 trades/yr), then checked in 2022-24.

What mattered: picking the most volatile stocks among the liquid ones (turnover >= Rs 100 cr) on a 60-day window.
That combination is best in both periods and its neighbours are close behind, so it is not a lucky corner.
The market-direction filter halves the trades without raising PF, so return on capital falls (177% -> 102% a year).
Range-size and entry-time filters change almost nothing once the stock pick is right.

## Final rules
1. On the first trading day of each month, take all 213 stocks and keep those whose median daily turnover over
   the last 60 trading days is at least Rs 100 crore.
2. Rank them by average daily range ((high - low) / close) over the last 60 trading days.
3. Trade plain ORB on the top 10 for the whole month. Take every breakout, long or short.
4. Rs 20,000 margin x 5 per trade. At most 10 trades a day, so Rs 2 lakh covers every day.

## Results, top 10 (Rs 2 lakh capital)
| Period | Trades | Win % | PF | Net (Rs) | Return/yr on 2 L | Sharpe | Max DD (Rs) | Losing months |
|---|---|---|---|---|---|---|---|---|
| Apr 2022 - Nov 2026 | 10,690 | 45.5 | 1.24 | 16.7 L | 181% | 2.73 | -65,200 (-33%) | 10 of 56 |
| 2022-24 (check) | 6,342 | 44.5 | 1.25 | 10.1 L | 185% | 2.53 | -65,200 | 9 of 33 |
| 2025-26 (chosen on) | 4,348 | 46.9 | 1.23 | 6.6 L | 177% | 3.19 | -41,900 | 1 of 23 |

| Year | Trades | PF | Net (Rs) | Return on 2 L | Sharpe | Max DD (Rs) |
|---|---|---|---|---|---|---|
| 2022 (from Apr) | 1,768 | 1.43 | 4.40 L | 220% | 4.86 | -21,500 |
| 2023 | 2,239 | 1.15 | 1.95 L | 97% | 1.77 | -52,500 |
| 2024 | 2,335 | 1.22 | 3.76 L | 188% | 2.01 | -65,200 |
| 2025 | 2,345 | 1.25 | 3.74 L | 187% | 3.30 | -34,000 |
| 2026 (to 17 Nov) | 2,003 | 1.21 | 2.86 L | 143% | 3.06 | -41,900 |

## Bigger versions of the same rule
| Top N | Capital | Net Apr22-Nov26 | Return/yr | PF 22-24 / 25-26 | Sharpe 25-26 | Max DD |
|---|---|---|---|---|---|---|
| 10 | 2 L | 16.7 L | 181% | 1.25 / 1.23 | 3.19 | -65 k |
| 20 | 4 L | 28.7 L | 156% | 1.24 / 1.18 | 3.03 | -1.02 L |
| 35 | 7 L | 44.0 L | 136% | 1.22 / 1.19 | 3.23 | -1.35 L |
More stocks = more rupees, less return per rupee of capital.

## Stocks for December 2026 (report/picks_dec2026.csv)
From daily data up to 27 Nov 2026, turnover >= 100 cr, ranked by 60-day range:
PCJEWELLER, SKYGOLD, AEGISLOG, TDPOWERSYS, WELCORP, POLICYBZR, CHENNPETRO, IFCI, PINELABS, OLAELEC
(next 10: CUPID, SYRMA, MRPL, REDINGTON, APARINDS, AZAD, WOCKPHARMA, ZEEL, ACUTAAS, IIFL).

## Files
- orb213_optimise.py, orb213_final.py
- report/grid_all.csv (all 2,352 set-ups, both periods), final_summary.csv, final_yearly.csv,
  trades_final_top10.csv, equity_final_top10.csv, monthly_final_top10.csv (which 10 stocks each month),
  per_stock_final_top10.csv, picks_dec2026.csv

## How to split the Rs 2 lakh across the 10 stocks (orb213_sizing.py, report/sizing_compare.csv)
Same stocks and trades; only the money per stock changes. Weights are fixed at the start of each month from past data,
average 1 (total Rs 2 L), capped at 2x (Rs 40k) and floored at 0.25x (Rs 5k).

| Method | Return/yr 2022-24 | Return/yr 2025-26 | PF 22-24 / 25-26 | Sharpe 25-26 | Max DD |
|---|---|---|---|---|---|
| **Past ORB result (mean R per trade, last 250 days)** | **194%** | **191%** | 1.27 / 1.25 | 3.32 | -70 k |
| Past ORB PF, last 60 days | 202% | 198% | 1.28 / 1.26 | 3.18 | -77 k |
| Volatility rank (10 ... 1) | 200% | 189% | 1.27 / 1.24 | 3.20 | -87 k |
| Proportional to volatility | 189% | 178% | 1.26 / 1.23 | 3.23 | -68 k |
| Turnover | 187% | 178% | 1.26 / 1.23 | 3.04 | -71 k |
| Equal (Rs 20k each) | 185% | 177% | 1.25 / 1.23 | 3.20 | -65 k |
| Inverse volatility | 181% | 175% | 1.25 / 1.23 | 3.14 | -63 k |
| Same rupee risk per trade (by range size) | 89% | 98% | 1.23 / 1.22 | 3.24 | -60 k |

Recommended: weight by each stock's own ORB result over the last 250 trading days (average profit per trade in
units of its opening range). It beats equal weight in every single year (2022 300% vs 293%, 2023 101 vs 99,
2024 206 vs 188, 2025 197 vs 187, 2026 184 vs 164), about +9 percentage points a year (~Rs 18k/yr on Rs 2 L).
The 60-day PF version is a little higher on average but loses to equal weight in 2023, so it is less steady.
Equal rupee risk per trade does badly because big positions on narrow-range days tie up more capital.
The gain over equal weight is real but small; the stock pick is what drives the results.

Rule: weight = max(average R per trade over the last 250 trading days, 0) + 0.02, scaled so the 10 weights average 1,
capped at 2x and floored at 0.25x. Margin = 20k x weight.

December 2026 allocation (report/allocation_dec2026.csv, margin; exposure is 5x):
CHENNPETRO 36,000 | AEGISLOG 30,800 | IFCI 28,300 | OLAELEC 23,500 | PCJEWELLER 21,400 | WELCORP 19,500 |
PINELABS 15,200 | POLICYBZR 12,700 | TDPOWERSYS 7,700 | SKYGOLD 5,000  (total ~Rs 2 L)

## Trade what worked last month? (orb213_momentum.py, report/momentum_compare.csv)
From here on charges are real Zerodha intraday charges (brokerage min(0.03%, Rs 20)/order, STT 0.025% sell,
NSE 0.00297%, SEBI Rs 10/cr, stamp 0.003% buy, 18% GST): about Rs 82 per trade on Rs 1 lakh, vs Rs 40 before.
Average gross profit per trade is ~Rs 107, so charges take most of it. Period Jul 2022 - 17 Nov 2026.

| Rule (Rs 20k x 5 per trade) | PF 22-24 / 25-26 | Return/yr 22-24 | Return/yr 25-26 | 2023 | Sharpe 25-26 |
|---|---|---|---|---|---|
| Current: top 10 by 60-day range (>= 100 cr) | 1.16 / 1.16 | 121% | 128% | 51% | 2.31 |
| Top 10 by last 6 months' ORB P&L (>= 100 cr) | 1.27 / 1.18 | 172% | 126% | 84% | 2.42 |
| Top 10 by last 3 months' ORB P&L (>= 100 cr) | 1.18 / 1.14 | 120% | 100% | -6% | 1.92 |
| Top 10 by last month's ORB P&L (>= 100 cr) | 1.15 / 1.14 | 97% | 97% | -38% | 1.90 |
| Top 10 by last month's ORB P&L (all 213) | 1.16 / 1.10 | 123% | 75% | 37% | 1.32 |
| Range top 20, then best 10 by last 3 months | 1.18 / 1.16 | 125% | 119% | 3% | 2.18 |

- Last month's winners are close to random next month: the rank correlation of a stock's ORB P&L from one month
  to the next is only 0.04. Picking by last month alone is worse than the range rule (97% vs 128% a year in 2025-26,
  and a losing 2023).
- A 6-month lookback, among liquid stocks, is the only version that competes: much better in 2022-24, about equal in
  2025-26, slightly better Sharpe. It is a reasonable alternative, not a clear upgrade.
- Mixing the two (range first, then past P&L) did not beat the range rule.
