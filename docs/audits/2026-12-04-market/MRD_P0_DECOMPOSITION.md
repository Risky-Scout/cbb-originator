# MRD-P0: decomposition of the market's predictive advantage (directive §5)

**Status:** complete, 2026-12-04.
- **Gate:** run after the D-1 production acceptance gate passed (2026-12-04 12:40Z, f6f0937; all six stages and all five workbooks OK).
- **Baseline population:** fit-separated per MRD-A0 (`MODEL_ATTRIBUTION_REPORT.md`). No mixed-model population is used as a baseline.
- **Run:** `scripts/mrd_p0.py`, unit `run-u-mrd-p0`, 2026-12-04 14:02–14:09Z.
  - Resources: 1 core, MemoryMax 1400M, no swap, outside production windows.
  - Cost: 425 s wall, 7 min 05 s CPU; outputs 2.9 MB.
  - A first attempt at 13:55Z failed after 3.5 min (string median on `slate_date`); fixed and re-run.
- **Results:** `results/mrd_p0_results.json`, sha256 `1a0147d8…42838c1`.
- **Summarizers:** `scripts/sum_game.py`, `sum_pl.py`, `sum_cf.py`.
- **Production state:** production was read only; nothing was written outside `qa/s14-20261202/mrd`.

**Conventions.**
- D = model Brier − market Brier on matched contracts. Positive means the market is better.
- Intervals are 95%, from a game-clustered bootstrap (B = 2000).
- Market = same-book no-vig, at the same time unless stated otherwise.

## 1. Authentication (§5 checklist)

| Item | Game (`GAME_CANDIDATE_OFFERS`, first side) | Player (`cbb_market_performance`, settled) |
|---|---|---|
| Contracts | 154,495 (497 games, 11-21…12-03; 158 pushes excluded) | 6,126 of 6,193 (WIN/LOSS) |
| Reprice from the stored PMF | 0 rows > 1e-6 (max 6.9e-16) | 6,126 / 6,126 found, 0 > 1e-6 (max 1.2e-14) |
| Forecast before information cutoff | PMF after cutoff 0; quote after cutoff 0; frozen before tip 154,495 | prediction before cutoff 6,126 / 6,126 |
| Orientation / side | first side per pair (HOME / OVER) | over/under orientation mismatches 0 |
| Pushes and voids | pushes excluded; model probability is non-push | push probability is 0 on every row |
| Model identity | `cbb-game-model-1.0.0` 60,545; `1.2.0` 48,016; `1.3.0` 45,934 | daily fit 5,015; frozen artifacts 1,111 (MRD-A0) |
| Release by prediction time | pre-0f82c51 128,035; current spec (0f82c51 / f6f0937) 26,460 | daily pre-0f82c51 4,078; daily 0f82c51 937; frozen 1,111 |

- **433 player rows have the quote received before the prediction time.** The quote is older than the forecast, which favours the model if anything. It is not leakage: every prediction precedes its cutoff.
- **Player closing probability:** missing on 2,282 rows. Where present, it barely differs from the same-time quote: only 155 graded daily-fit contracts moved before close.

## 2. Game markets

### 2.1 Full eligible population and by release

| Population | n | D [95% CI] | Model calibration slope | Market calibration slope |
|---|---:|---|---:|---:|
| **All releases** | 154,495 | **+0.0077 [+0.0039, +0.0117]** | 0.81 | 1.07 |
| Pre-0f82c51 | 128,035 | +0.0092 [+0.0050, +0.0139] | 0.78 | — |
| **Current spec (0f82c51 / f6f0937, slates 12-02 and 12-03)** | 26,460 | **+0.0004 [−0.0076, +0.0083]** | 0.97 | — |
| Official best per market (all releases) | 2,847 | +0.0123 [+0.0076, +0.0172] | | |
| Official SPREAD (all releases) | 571 | +0.0299 [+0.0211, +0.0383] | | |
| Closing market (all releases) | 157,904 | +0.0085 [+0.0047, +0.0125] | | |

- The current specification is level with the market on two slates. The deficit is the pre-0f82c51 releases. Two slates is not evidence of parity: the interval spans ±0.008.
- The same-time market loses only +0.0005 Brier to the close. The deficit is not quote staleness.

### 2.2 Mechanism (chronological out-of-sample recalibration, by market type, all releases)

Components are Brier contributions; the information component is shown with its CI.

| Market | D | Mean bias | Dispersion | Information / resolution | Encompassing w_model [CI] | w_market |
|---|---|---:|---:|---|---|---:|
| SPREAD | +0.0117 | −0.0013 | +0.0049 | +0.0081 [−0.0013, +0.0176] | −0.27 [−0.77, 0.18] | 1.06 |
| ALT_SPREAD | +0.0090 | −0.0015 | −0.0001 | +0.0106 [+0.0057, +0.0152] | −0.25 [−0.64, 0.11] | 1.37 |
| MONEYLINE | +0.0056 | +0.0005 | −0.0019 | +0.0070 [−0.0001, +0.0141] | −0.05 | 1.17 |
| GAME_TOTAL | +0.0070 | −0.0051 | +0.0046 | +0.0076 [+0.0027, +0.0128] | −0.05 | 0.28 |
| ALT_TOTAL | +0.0071 | −0.0029 | +0.0004 | +0.0096 [+0.0043, +0.0148] | −0.13 | 1.20 |
| AWAY_TEAM_TOTAL | +0.0108 | −0.0070 | +0.0033 | +0.0146 [+0.0078, +0.0223] | −0.35 | 1.37 |
| HOME_TEAM_TOTAL | +0.0049 | −0.0027 | +0.0025 | +0.0051 [+0.0007, +0.0095] | +0.07 | 0.94 |

**Margin (497 games).**
- Model RMSE 12.22 vs same-time market 11.78 and closing market 11.72. Squared-error gap +10.4 [+4.7, +16.1].
- Mincer–Zarnowitz β: model 0.92, market 0.97.
- Encompassing: model −0.25 [−0.66, 0.15], market 1.21.
- Standardized-residual variance 1.11: model margin SD is about 5% narrow.

Where the RMSE gap to the market is concentrated:

| Stratum | RMSE gap | Model β | Market β | Favourite overrating |
|---|---:|---:|---:|---:|
| Neutral site | 0.67 | 0.46 | 0.70 | +2.6 |
| Home venue | 0.32 | — | — | — |
| Early season (fewer than 6 games played) | 0.54 | — | — | — |
| 6 or more games played | 0.33 | — | — | — |
| Low-mismatch games | — | −0.01 | 0.25 | +3.2 |
| With an availability change | 0.13 | — | — | — |
| No availability change | 0.52 | — | — | — |

**Total (497 games).**
- Model RMSE 17.38 vs market 16.98; gap +13.7 [+2.4, +25.0].
- Model β 0.91; encompassing model −0.07, market 1.12.

**Counterfactuals (chronological; ΔBrier vs the incumbent).** These are diagnostics, not candidates.

| Market | Relocate the incumbent's shape to the market-consistent mean (oracle) | Chronological linear mean recalibration |
|---|---|---|
| SPREAD | −0.0118 [−0.0197, −0.0041] | −0.0009 [−0.0054, +0.0035] |
| ALT_SPREAD | −0.0093 [−0.0144, −0.0041] | −0.0012 [−0.0042, +0.0017] |
| ALT_TOTAL | −0.0070 | +0.0011 |
| MONEYLINE | −0.0057 | +0.0008 |

- After relocation, ALT and MONEYLINE contracts are level with the market (ALT_SPREAD −0.0003 [−0.0011, +0.0005]). The incumbent's distribution shape and width are therefore adequate.
- Chronological linear recalibration with α + βμ, margin and total, does not move the incumbent.

**Game conclusion.**
- The game deficit is almost entirely **conditional-mean information** (§5 mechanism 1/5): the model's expected margin and total carry no information beyond the market (encompassing weight ≤ 0).
- **Variance, tails and calibration are second order.** The dispersion component is ≤ 0.005 on main lines and ≈ 0 on ALT lines, and the oracle relocation erases the gap.
- Linear recalibration cannot fix it.
- The margin information gap is concentrated in neutral-site, early-season and low-mismatch games, with favourites overrated there. That points to strength estimation (§6.2), not margin scaling (§6.3).
- The current release is at parity on a small sample.

## 3. Player markets (fit-separated)

### 3.1 Production daily walk-forward fit (baseline), one graded contract per player × stat

| Stat | n | D [95% CI] | Dispersion component [CI] | Information [CI] | Model calibration slope [CI] | Market calibration slope | Model logit SD / market | Model–market correlation | Mean-information slope |
|---|---:|---|---|---|---|---:|---|---:|---:|
| **ALL** | 2,958 | −0.0018 [−0.0073, +0.0042] | +0.0024 [−0.0000, +0.0047] | −0.0039 [−0.0079, +0.0005] | 0.45 [0.28, 0.67] | 1.03 | 0.49 / 0.22 | 0.41 | 0.35 |
| PTS | 717 | +0.0019 [−0.0070, +0.0122] | **+0.0081 [+0.0025, +0.0136]** | −0.0049 [−0.0111, +0.0016] | 0.12 [−0.14, 0.44] | 0.71 | 0.49 / 0.12 | 0.14 | 0.18 |
| PRA | 530 | −0.0012 [−0.0126, +0.0097] | −0.0009 | +0.0000 | 0.29 [−0.05, 0.65] | 1.22 | 0.51 / 0.12 | 0.26 | 0.30 |
| AST | 511 | +0.0033 [−0.0056, +0.0134] | +0.0007 | +0.0021 | 0.53 [0.21, 0.82] | 1.00 | 0.50 / 0.27 | 0.45 | 0.59 |
| REB | 625 | −0.0059 [−0.0133, +0.0023] | −0.0015 | −0.0039 | 0.75 [0.38, 1.15] | 1.14 | 0.46 / 0.22 | 0.47 | 0.75 |
| FG3M | 505 | −0.0056 [−0.0155, +0.0043] | −0.0006 | −0.0042 | 0.74 [0.37, 1.18] | 1.19 | 0.49 / 0.33 | 0.71 | 0.68 |
| PR | 70 | −0.0165 [−0.0449, +0.0128] | — | — | — | — | — | — | — |

**Distribution (full PMF).**
- PIT variance by stat: ALL 0.0814, PTS 0.0829, PRA 0.0813, AST 0.0844, REB 0.0826, FG3M 0.0802. Nominal is 0.0833.
- PIT means are 0.49–0.52; PMF mean errors are −0.12 to +0.14.
- The predictive distributions are therefore neither too narrow nor too wide, and are unbiased.

**Minutes vs rate (diagnostic only).** Realized minutes are never a forecast input.
- PTS error variance is 42.2, of which the rate part is 33.3 and the minutes part 6.2.
- The deficit sits in contracts with large minutes error: D +0.0108 [−0.0032, +0.0246] vs −0.0069 for small minutes error. The pattern is the same in PRA and AST.

**Encompassing (ALL).** Model 0.32 [0.10, 0.51], market 0.74 [0.34, 1.10]. The model adds information to the market overall.

**Official actionable.** 11 contracts in 2 clusters, D +0.069: not interpretable.

### 3.2 Other populations

**Current spec, daily fit** (n = 351, 2 slates)
- D −0.0122 [−0.0273, +0.0051].
- FG3M −0.0448 [−0.0634, −0.0225] on n = 63. It is significant but rests on two slates and is not a claim.
- The PIT mean of 0.47 and PMF mean error of +0.59 suggest a slight over-projection on these slates.

**Frozen opening artifacts (reference only)**
- D +0.0164 [+0.0041, +0.0289]; PTS +0.0332; PRA +0.0246.
- PIT mean 0.56: the frozen model under-projected by −0.81 on average, a stale-information signature.

### 3.3 Player conclusion

- **The production daily fit is level with the market** overall and in every stat. No category is significantly worse; PTS is +0.0019 [−0.0070, +0.0122].
- **The calibration-slope finding is real but not a distribution-width defect.** Model probabilities at the lines are about twice as spread as the market's (logit SD 0.49 vs 0.22), while the full PMFs are correctly dispersed (PIT variance nominal).
  - The extra spread is location noise: the model's mean deviates from the line with little information. For PTS the mean-information slope is 0.18 and the model–market correlation 0.14.
  - Only for PTS does chronological slope recalibration recover a significant amount (+0.0081).
- **Recalibration is market-conditioned.** At a market line, logit-slope shrinkage pulls the model probability toward 0.5, i.e. toward the market's median.
  - A player correction of that form is a market-conditioned model, not an independent originator (§14). It is not admissible as an originator correction and is recorded as a limitation.
- **Widening the PMFs instead would degrade calibrated distributions.** PIT variance is already nominal, and the oracle-free evidence does not support it.
- **The mechanism an independent originator can attack is location error from minutes and rate.**
  - The market-relative loss concentrates where minutes error is large.
  - That is exactly the target of the frozen P4R (game-script minutes) and P4R5C candidates, which are in prospective validation (decisions by 2027-02-15). §16 forbids repeating their development.

## 4. Numerical priority ledger (§5 deliverable)

| Rank | Deficit (baseline population) | D [95% CI] | Principal mechanism (observational, not causal) | Admissible correction within §16 |
|---|---|---|---|---|
| 1 | Game SPREAD / ALT_SPREAD / MONEYLINE, pre-0f82c51 releases | +0.0092 (all markets); SPREAD +0.0117, ALT_SPREAD +0.0090 | Conditional-mean information (margin RMSE +0.43; neutral site, early season, low mismatch); dispersion second order | One integrated game correction targeting strength estimation in the concentrated strata (§6.2); linear margin rescaling alone is shown ineffective (−0.0009 to −0.0012 n.s.) |
| 2 | Game totals and team totals | +0.0049 … +0.0108 | Conditional-mean information (total RMSE +0.40); small negative mean-bias component | Covered by frozen T1C (prospective); no new totals work |
| — | Game, current spec (12-02 and 12-03) | +0.0004 [−0.0076, +0.0083] | Inconclusive (2 slates) | Monitor; any game correction must be evaluated against the current spec |
| 3 | Player PTS / PRA (production daily fit) | +0.0019 n.s. / −0.0012 n.s. | Location noise (mean information slope 0.18 / 0.30); minutes-error concentration; PMF dispersion correct | P4R / P4R5C (frozen, prospective). Recalibration toward 0.5 is market-conditioned, so it is a limitation, not a correction |
| 4 | Player AST | +0.0033 n.s. | Same as PTS, weaker | Same |
| Protect | FG3M, REB | −0.0056 / −0.0059 n.s. | Model competitive | Must not degrade |

**The "PTS clearest demonstrated weakness" premise (§7) does not hold on the authenticated baseline.**
- It came from the mixed-fit population (MRD-A0).
- On the production fit, PTS is level with the market.
- §7.1's decomposition is answered by §3.1: the rate part dominates the variance; the market-relative loss is in minutes-error contracts; dispersion is nominal.

**§16 budget use.**
- **Game:** one game correction is justified, targeting the strength-information gap (§6.2/§6.3) in neutral-site, early-season and low-mismatch games. It is not yet constructed; it must be preregistered (§14) before estimation and evaluated against the current spec.
- **Player:** no new independent correction is supported beyond the frozen P4R / P4R5C. The budget slot is left unused and the limitation documented.
- **Combined candidate:** evaluate at most one, only if the game correction passes.
