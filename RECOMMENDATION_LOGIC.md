# Recommendation Logic

Last updated: 2026-12-23

Rule-based signals, not backtested and not personalized investment advice.

## Source of truth

| What | Where |
|------|-------|
| Horizon weights and rating thresholds | `core/analysis/recommendation_engine.py` |
| Fundamental, technical and sentiment scoring | `src/agent_improved.py` |
| Metric extraction | `src/tools/fundamental_analysis.py`, `src/tools/technical_analysis.py` |

## Horizons

| Horizon | Fundamental | Technical | Sentiment | Cannot be rated without |
|---------|-------------|-----------|-----------|-------------------------|
| Short-term (1 week) | 0.00 | 0.80 | 0.20 | Technical data |
| Medium-term (3 months) | 0.55 | 0.35 | 0.10 | Fundamental data |
| Long-term (6-12 months) | 0.80 | 0.20 | 0.00 | Fundamental data |

| Weighted score | Badge |
|----------------|-------|
| 70 and above | BUY |
| 40 to below 70 | HOLD |
| Below 40 | SELL |

Horizon badges are only ever BUY, HOLD, SELL or N/A.

### Missing data

- A horizon whose required component has no data shows **N/A**, has no score, and reads "Not enough data to rate this horizon". No data never looks like a HOLD.
- A missing component is scored as a neutral 50 and says so: "Company financials not available (scored as neutral)" or "Technical data unavailable — scored as neutral".
- Inside a component, a missing or non-finite technical indicator is left out of both the numerator and the denominator. A genuine zero counts.

---

## 1. Fundamental score (0-100)

Metrics are scored 0-100 and combined as a weighted average **within each group**. The final score is the plain average of the groups that have data. There is no sector adjustment.

| Group | Metric | Weight in group |
|-------|--------|-----------------|
| Valuation | PEG | 4.0 |
| Valuation | P/E (trailing, positive only) | 3.0 |
| Valuation | Price-to-book (positive only) | 2.0 |
| Growth | Earnings growth | 5.0 |
| Growth | Revenue growth | 4.0 |
| Health | Debt-to-equity | 3.5 |
| Health | Current ratio | 2.5 |
| Health | Quick ratio | 2.0 |
| Profitability | Return on equity | 4.5 |
| Profitability | Profit margin | 4.0 |
| Profitability | Operating margin | 2.5 |

A current ratio, quick ratio or operating margin of exactly zero is currently treated as missing.

### Metric bands

Arrows show how the score moves linearly across a band.

- **P/E**: below 10 = 70; 10-15 = 100; 15-25 = 75→60; 25-40 = 50→35; 40 and above = 35, less 1 per point (floor 0).
- **PEG**: below 0.5 = 100; 0.5-1 = 95→80; 1-2 = 70→45; 2-3 = 45→30; 3 and above = 30, less 10 per 1.0 (floor 0).
- **Price-to-book**: below 1 = 90; 1-3 = 80→50; 3-5 = 50→30; 5 and above = 30, less 5 per 1.0 (floor 0).
- **Revenue and earnings growth**: above 30% = 100; 20-30% = 85→100; 10-20% = 65→85; 5-10% = 50→65; 0-5% = 40→50; 0% or lower = 40, less 5 per point (floor 0).
- **Debt-to-equity** (a multiple, for example 0.19x): below 0.3 = 100; 0.3-0.5 = 95; 0.5-1 = 85→77.5; 1-1.5 = 70→60; 1.5-2 = 60→52.5; 2-3 = 45→35; 3 and above = 35, less 10 per 1.0 (floor 0). Yahoo reports this value as a percentage, so it is divided by 100 once at extraction. Missing, non-finite and negative values are excluded.
- **Current ratio**: above 2.5 = 100; 2-2.5 = 90; 1.5-2 = 75; 1.2-1.5 = 60; 1-1.2 = 45; 1 or lower = 30, less 4 per 0.1 below 1 (floor 0).
- **Quick ratio**: above 1.5 = 100; 1-1.5 = 80→100; 0.8-1 = 60→80; 0.8 or lower = ratio × 75.
- **Profit margin**: above 25% = 100; 20-25% = 90→100; 15-20% = 75→90; 10-15% = 60→75; 5-10% = 45→60; 0-5% = 30→45; 0% or lower = 30, less 10 per point (floor 0).
- **Return on equity**: same bands as profit margin above 0%; 0% or lower = 30, less 5 per point (floor 0).
- **Operating margin**: above 20% = 100; 15-20% = 85→100; 10-15% = 65→85; 5-10% = 45→65; 5% or lower = 45, plus or minus 5 per point (floor 0). This last band scores a 5% margin (70) higher than a 6% margin (49); it is a known inconsistency in the code.

### Data coverage

The share of eight key metrics that are available: P/E, PEG, revenue growth, earnings growth, debt-to-equity, current ratio, profit margin and return on equity. It describes how complete the data is, not how likely the rating is to be right.

---

## 2. Technical score (0-100)

A single weighted average of the indicators that have values. One year of daily prices is used. Rows without a high, low or close are dropped first, and at least 50 rows must remain.

| Indicator | Weight | Scoring |
|-----------|--------|---------|
| RSI | 5.0 | Below 30 = 80→100 (more oversold scores higher); 30-40 = 80→60; 40-60 = 50; 60-70 = 60→40; above 70 = 30, less 2 per point (floor 0) |
| MACD histogram | 5.0 | `s = min(0.4, abs(histogram) / price × 100 × 0.1)`; above zero = 0.6 + s; below zero = 0.4 − s; zero = 0.5 (each × 100). Excluded if the price is missing or not positive |
| ADX | 4.5 | Above 25 with +DI over −DI = 60→100 (ADX 25 to 50); above 25 otherwise = 40→0; 25 or lower = 50 |
| Stochastic | 4.0 | 60% level (K and D below 20 = 100, above 80 = 0, else 50) and 40% K−D gap (above 5 = 80, above 0 = 60, above −5 = 40, else 20) |
| MFI | 4.0 | Below 20 = 100; 20-30 = 100→70; 30-70 = 50; 70-80 = 30→0; above 80 = 0 |
| Bollinger position | 3.5 | Below lower band = 100; above upper band = 0; inside, lower in the band scores higher |
| Price vs SMA200 | 3.0 | Above = 80; below = 20 |
| Price vs SMA50 | 2.5 | Above = 75; below = 25 |
| Price vs SMA20 | 2.0 | Above = 70; below = 30 |
| SMA20 crossed above SMA50 on latest bar | 3.0 | 100 when it happens; otherwise not counted |
| SMA50 crossed above SMA200 on latest bar (golden cross) | 4.0 | 100 when it happens; otherwise not counted |

Downward crosses are not scored.

**Bollinger volatility adjustment**: band width pulls the position score toward neutral: `adjusted = 0.5 + (position − 0.5) × factor`, where factor is 0.7 for width above 0.2, 0.85 for width above 0.1, and 1.0 otherwise.

**Short history**: with too few bars for a 200-day average, the SMA200 line is not counted and the long-term reasons read "Not enough price history for a 200-day average (not counted)".

### Data coverage

The share of nine indicators that have values: RSI, stochastic, MFI, MACD, ADX, SMA20, SMA50, SMA200 and Bollinger Bands.

---

## 3. Sentiment score (0-100)

1. Fetch up to five Finnhub articles from the past 7 days.
2. Classify each headline and summary with FinBERT. An article uses 70% headline and 30% summary. A failed reading is discarded and the remaining one is used at full weight.
3. Article score = positive probability − negative probability. The average is mapped from −1..1 to 0..100.

A score of 60 or more reads Positive, 40 or less reads Negative, otherwise Neutral. Example: `Neutral news (2 positive / 1 negative / 2 neutral of 5 articles)`.

With no usable articles the score is 50 and the card reads "No usable recent news". If the analysis fails it reads "Sentiment unavailable (analysis error)".

### News agreement

The share of articles in the largest of the positive, negative and neutral groups. It describes how much the articles agree with each other, not how likely the rating is to be right.

---

## 4. Worked example

```
Technical 58.0, Sentiment 65.4, Fundamental 38.1

Short  = 58.0 × 0.80 + 65.4 × 0.20                 = 59.48 → HOLD
Medium = 38.1 × 0.55 + 58.0 × 0.35 + 65.4 × 0.10   = 47.8  → HOLD
Long   = 38.1 × 0.80 + 58.0 × 0.20                 = 42.08 → HOLD
```

## Not considered

Sector differences, overall market conditions, macro events, analyst estimates, insider activity, short interest, options flow, on-balance volume, ATR and downward moving-average crosses do not affect any score.
