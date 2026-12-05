# CBB Originator: projection accuracy before website publication

**Date:** 2026-12-05.

**Starting point**
- The December 4 scorecard: `docs/operations/CBB_MARKET_RELATIVE_OPTIMIZATION_FINAL.md`.
- Droplet production f6f0937, rollback 0f82c51.

**Branch:** `research/s14-20261202`.

**Evidence**
- `scripts/acc_survey.py`: game, production snapshots.
- `scripts/acc_player.py`: player, production daily fit.
- `scripts/acc_hist.py`: player, S12 walk-forward folds F2025 / F2026.
- `results/`.
- The registered MRD-P0 player path, re-run on data through 12-04: `results/mrd_p0_player_20261204.json`.

## Decision summary

| Component | Decision | Main reason |
|---|---|---|
| Game: pre-tip minutes and replacement adjustment | **Retain incumbent.** No candidate built | Records cannot support it. Only 17 of 637 games had a material confirmed absence before tip. The outcome slope excludes the full adjustment, and the same-time market does not move with the signal |
| Game totals | **Await T1C** (and TR), on their registered protocols | Untouched |
| Player: rotation 6–8 minutes | **Await P4R** | No residual bias beyond what P4R targets |
| Player: little or no history | **Retain incumbent** | No significant bias (133 played player-games). The residual is noise, plus a coverage gap that is not a projection fault |
| Player: scoring per minute when a teammate is out | **Retain incumbent** | Not repeatable historically. S12 R_RDU, the same mechanism, was rejected |
| Additional player correction | **None** | Every repeatable residual is already tested and rejected, already under prospective test, or below the minimum meaningful effect |

- **No candidate was frozen or scored.** No correction was justified, so the work closes here.
- **Production, collectors and publishing:** unchanged. WizardOfOdds publication is still `disabled`.

## 1. Game projections: does pre-tip availability add information?

### What production already does

- **Team ratings:** `top_down_home/away` come from point-in-time ridge ratings through D-1. They include every game the team played with or without each player.
- **Player-layer availability term:** every game snapshot records it.
  - `availability_delta` = expected player points of the scored set − those of all candidates at the model's own p_play.
  - The game mean uses `gamma = 0`. It was eliminated in 1.3.0 on 2026-11-29 as not identifiable.
  - A `gamma = 0.3` version is logged as `shadow_exp_*` and never priced.
- **R_RD (S12):** moves κ = 0.53 of a confirmed-absent player's expected minutes to present teammates.
  - With γ = 0, the minutes go in proportion to playing probability, not by role.
  - It changes `min_mu` only. `PTS_mu` in `model_inputs` is computed before R_RD.
  - Therefore the production `availability_delta` is the gross loss with no replacement credit.
- **Replacement-adjusted signal (constructed here):** `net = gross + Σ_present p·PTS_mu·(min_mu / min_mu_s12_base − 1)`. This credits teammates' extra R_RD minutes at their own scoring rate.

### Records

- **Coverage:** 637 settled games with a pre-cutoff production snapshot, 2026-11-19 to 12-04 (76 snapshots, median 4 per game).
- **Last pre-tip snapshot:** 17 games (17 team-games) had a material confirmed-unavailable player (p_play_base ≥ 0.5 and min_mu_base ≥ 10).
  - Mean gross loss −5.95 player points.
  - Mean R_RD replacement credit +0.32.
  - Only 2 of those games fall after R_RD went live on 12-02.
- 126 games had any non-zero difference.

### Outcome test

Residual = final − incumbent model mean. The full adjustment would have slope 1.

| Signal | Margin residual on home − away delta | Total residual on home + away delta |
|---|---|---|
| Gross, all 637 games | −0.19 (se 0.37) | +0.26 (se 0.50) |
| Net (replacement-adjusted) | −0.22 (se 0.37) | +0.19 (se 0.48) |
| Net, affected 17 games | −0.20 (se 0.41) | +0.40 (se 0.53) |

**Margin MSE on the 17 affected games**

| Version | Margin MSE |
|---|---|
| Incumbent | 168.8 |
| + gross × 0.3 (production shadow) | 176.5 |
| + net × 1.0 | 222.2 |

The 95% interval for the margin slope, about [−0.91, +0.53], excludes applying the full player-point delta.

### Market test

This test uses no outcome noise: does the same-time no-vig market move with the signal? It covers 513 games with a near-even quoted spread.

| Quantity | Slope [95% CI] |
|---|---|
| (market − model) margin on gross delta difference | −0.14 [−0.32, +0.03] |
| (market − model) margin on net delta difference | −0.14 [−0.31, +0.03] |
| (market − model) total on delta sum | +0.07 (se 0.15) |

The market prices these flagged absences no differently from the model. There is no sign of information the model is missing.

On the 14 affected games with a market price:

| Games | Model margin MSE | Market margin MSE |
|---|---|---|
| 14 affected | 160.1 | 146.6 |
| Unaffected | 146.7 | 137.9 |

The model–market gap is about the same with and without an absence.

### Traceable example: G-a2ce24eafa88d770, 2026-12-02 (R_RD era)

- **Absent player:** the home team's player P-32f08e1f… was ruled OUT before the 23:02Z snapshot.
  - He was 5th in last-5 minutes and had played all 7 games.
  - Pre-news forecast: p_play 0.73, 21.4 min, 8.0 PTS.
- **What the team rating already reflects:** home 86.67 vs away 59.05, built on 7 games, all with him.

**Who gains minutes (R_RD)**

| | Expected minutes | Expected player points |
|---|---:|---:|
| Absent player | −15.7 | −5.87 |
| 13 teammates combined | +8.3 (κ 0.53) | +2.86 |
| Net | — | **−3.0** |

Each teammate gains 0.26–0.75 expected minutes. Starters such as P-0732… (30.6 → 31.4 min) gain about the same as the 10th–12th men. This is the γ = 0 rule fitted in S12.

**Effect on the projected score**

| Version | Home − away margin | Total |
|---|---:|---:|
| Incumbent (γ = 0, priced) | 27.63 | 145.78 |
| Shadow γ = 0.3 × gross | 25.87 (−1.76) | 144.02 |
| Full net adjustment | 24.6 (−3.0) | 142.8 |
| Same-time market | 32.5 | 143.0 |
| Final | +39 (77–38) | 115 |

The market moved away from the absence direction, and the result went further still.

### Prior tests of this mechanism (not repeated)

- **GSP AV:** oracle only.
  - Realized absences are worth about −0.6 margin MSE.
  - There was no live gain, because RotoWire showed NO_REPORT at INITIAL.
- **R1 (11-24):** roster-inferred replacement. Rejected: LIVE dMSE upper bound +3.5.
- **S12 T2 / S13 T2R:** persistent absences and RAPM absences. Rejected.
- **S13 T5:** later-window RotoWire OUT with frozen coefficients. Rejected: 9 games affected, slightly harmful.

### Decision: retain the incumbent

**Why no candidate**
- Information that is both pre-tip and new reaches a material player in about 2.7% of games.
- The market reference contradicts the direction a correction would take.
- A slope this noisy would need roughly 90 affected games, about 3,300 games at the current rate, to tell a 0.5 adjustment from zero.

**What would make it testable again:** a materially different information source (an earlier or more complete lineup feed) that raises the share of affected games.

**Totals:** T1C (24 of 1,500 finals) and TR (108 finals after T0; 87 settled in the ledger, 21 missing pre-tip) continue on their registered protocols. Neither was touched.

## 2. Player projections

### Headline: production daily-refit model only

- Registered MRD-P0 code path, data through 12-04.
- Same-time no-vig market, game-clustered bootstrap with B = 2,000.
- D = model Brier − market Brier.
- **Coverage:** 3,051 paired contracts, from 5,110 settled daily-fit contracts covering 401 players and 125 games (11-18 to 12-04).
- 95 rows were graded after MRD-A0 and attributed by the same rule.

| Stat | n | D [95% CI] |
|---|---:|---|
| All | 3,051 | −0.0022 [−0.0080, +0.0036] |
| PTS | 736 | +0.0011 [−0.0080, +0.0106] |
| PRA | 548 | −0.0031 [−0.0141, +0.0077] |
| AST | 530 | +0.0039 [−0.0049, +0.0130] |
| REB (protected) | 644 | −0.0051 [−0.0124, +0.0025] |
| FG3M (protected) | 516 | −0.0066 [−0.0159, +0.0031] |

The model is still level with the market. This is unchanged from 12-04: −0.0018 on 2,958 contracts.

### Residual error of the daily-refit model

**Population:** every DAILY_WALK_FORWARD production run, taking the last run before each player's cutoff, joined to 2026-27 finals.
- 1,013 games, 8,108 players, 20,871 played player-games.
- Bootstrap clustered by game.
- Rate ratio = realized PTS per minute ÷ predicted, for players with at least 5 minutes.

| Segment | Played | Participation bias | Minutes bias (played) | Points given minutes | PTS per minute ratio |
|---|---:|---|---|---|---|
| All | 20,871 | −0.015 [−0.020, −0.011] | −0.03 [−0.12, +0.05] | +0.04 [−0.02, +0.11] | 1.004 [0.996, 1.012] |
| Rotation 6–8 | 4,906 | +0.003 [−0.004, +0.009] | +0.11 [−0.06, +0.28] | −0.13 [−0.24, −0.01] | 0.983 [0.967, 1.003] |
| Top 5 | 8,495 | −0.009 | −0.02 [−0.21, +0.15] | +0.24 [+0.13, +0.34] | 1.023 [1.013, 1.034] |
| Bench 9+ | 7,470 | −0.021 | −0.14 [−0.31, +0.03] | −0.12 [−0.22, −0.02] | 0.973 [0.956, 0.993] |
| No history (COLD_NO_HISTORY) | 133 (341 players) | +0.012 [−0.005, +0.031] | −1.32 [−2.71, +0.20]; MAE 7.0 | +0.51 [−0.26, +1.30] | 1.085 [0.959, 1.216] |
| Transfer-in | 1,089 | −0.018 | −0.05 [−0.54, +0.41] | +0.31 [+0.02, +0.61] | 1.039 [0.999, 1.078] |
| Teammate confirmed out | 342 (34 games) | −0.003 | +0.17 [−0.40, +0.84] | +0.43 [+0.01, +0.86] | 1.046 [0.992, 1.104] |

Players who played but had no projection at all: 568 player-games averaging 15.7 minutes, 2.2% of team minutes. They are roster omissions, a coverage gap rather than a projection error.

**Repeatability: the same rate ratios on the S12 walk-forward folds (native incumbent)**

| Segment | F2025 | F2026 | 2026-27 production |
|---|---|---|---|
| Top 5 | 1.013 [1.008, 1.016] | 1.018 [1.014, 1.022] | 1.023 |
| Rotation 6–8 | 0.966 [0.959, 0.975] | 0.973 [0.967, 0.980] | 0.983 |
| Bench 9+ | 0.951 [0.942, 0.960] | 0.951 [0.942, 0.960] | 0.973 |
| Transfer-in | 1.026 [1.002, 1.048] | 1.081 [1.061, 1.100] | 1.039 |
| Teammate absent | 1.000 [0.995, 1.005] | 0.998 [0.993, 1.003] | 1.046 (n.s.) |

### What P4R and P4R5C already test

- **P4R:** reliability-weighted game-script minutes on rows with appearance history (COLD_NO_HISTORY protected).
  - F2026 development: rotation 6–8 crps_c −0.0051 [−0.0072, −0.0030]; PTS −0.0029; PRA −0.0044.
  - Affected teammates crps_c −0.0099.
- **P4R5C:** P4R plus the calibrated shot-quality factor (ω₃ 0.269) on FG3M / PTS rates.
- **Prospective progress:** P4R 388 of 25,000 player-games. P4R5C has T0 12-05 and 4 games captured.

### Assessment against the three questions

1. **Rotation 6–8 playing time.** The minutes bias of +0.11 is not significant, and participation is unbiased. The residual is spread (MAE 5.4), which is exactly what P4R targets. → **Await P4R.**
2. **Players with little or no history.**
   - Minutes −1.32 is not significant on 133 played player-games, but noisy (MAE 7.0).
   - Earlier evidence: M1/D1 cold-start dispersion challengers were rejected (11-24/25).
   - The unprojected-player gap is coverage, not a correction. → **Retain incumbent.**
3. **Scoring per minute when a teammate is out.**
   - +4.6% in production on 34 games, not significant.
   - 1.000 and 0.998 in two full historical seasons.
   - S12 R_RDU, the same mechanism, was rejected: affected-teammate PTS +0.00041 [+0.00001, +0.00087] in F2025. → **Not repeatable; retain incumbent.**

### Other repeatable residuals, and why neither becomes a candidate

**Role-tier rate compression**
- Top-5 scorers are under-predicted per minute and bench players over-predicted, in all three seasons.
- Challenger C1 (PTS role term), declared in PHASE4_PROTOCOL, already targeted this. It was rejected on 11-25: F2026 strong, but it failed LIVE early-season G3 and the combinations gate.
- Re-testing it would repeat a rejected experiment without a new hypothesis.

**Transfer-in rate under-prediction (+2.6% to +8.1%)**
- It is distinct and repeatable, but too small to matter.
- Removing the measured bias (0.31–0.68 points) on 5.2% of played rows, under a Gaussian approximation with σ ≈ 4.5, gains at most about 0.0004–0.0021 PTS CRPS per played row.
- That is ≤ 0.08% of the 2.74 PTS CRPS level, against P4R's development gain of −0.0042.
- It also cannot address the documented source of the market gap, location noise with slope 0.18.

**Decision:** no additional player correction. Await P4R and P4R5C.

## 3. Pending evidence

| Test | Status | Decision rule (registered, unchanged) |
|---|---|---|
| T1C (game totals) | 24 of 1,500 finals | Registered T1C protocol |
| TR (totals robust ν = 8) | 108 finals after T0; 87 settled, 21 missing pre-tip | First 600 finals |
| P4R (minutes) | 388 of 25,000 player-games | Overall crps_c upper bound < 0; protected-tier points ≤ 0 |
| P4R5C (minutes + shot quality) | T0 12-05, 4 games captured | As P4R plus the FG3M rule |

- **Deadline:** all four decide by 2027-02-15 at the latest.
- **Deployment:** any CONFIRMED candidate still needs CI, SHADOW CI and an owner exact-SHA deploy.

## 4. Execution and isolation

**Runs**
- Five read-only guarded units: `run-u-acc-survey`, `run-u-acc-player`, `run-u-acc-hist`, `run-u-acc-mrdpl2` and `run-u-acc-cnt`.
- Limits: cbb-originator, 1 core, MemoryMax 1400M, no swap, 07:22–07:45Z, outside production windows. Each finished in under 2 minutes.

**Writes:** `qa/s14-20261202/acc/`, under 300 KB.
- The MRD-P0 player re-run wrote to `acc/mrd`, using a symlink to the existing MRD-A0 attribution.
- The 12-04 results are unaltered.

**Disk:** 37.15 GiB free at 07:22Z, below the 38.5 GiB heavy-job gate. No heavy job, simulation or model fit was started.

**Not modified:** production f6f0937, the collectors, T1C / TR / P4R / P4R5C, NBA, Massey, CBB In-Play and the website destination.
