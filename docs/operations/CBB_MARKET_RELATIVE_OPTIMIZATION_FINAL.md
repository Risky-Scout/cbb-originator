# CBB Originator: market-relative optimization, final scorecard (§19)

**Date:** 2026-12-04.

**Governing documents**
- `CBB_MARKET_RELATIVE_DEFICIT_CORRECTION.md` (20 §)
- `CBB_P0_MODEL_ATTRIBUTION_DIRECTIVE.md`

**Branch:** `research/s14-20261202`.

**Evidence:** `docs/audits/2026-12-04-market/`
- `MODEL_ATTRIBUTION_REPORT.md` (MRD-A0)
- `MRD_P0_DECOMPOSITION.md` (MRD-P0)
- `PROTOCOL_MRD_GC1.json`
- `results/`

## Final verdict

**The incumbent is preserved. No new enhancement is integrated, and no successor SHA is proposed.**

- **Integration:** no correction constructed under this directive passed its registered gate, so there is nothing independently supported to integrate (§18).
- **Market superiority:** not established in any category.
- **Player markets:** the production daily-fit model is statistically level with the market in every category.
- **Game markets:** the market remains superior on the full 2026-27 population. The current release is inconclusive: level with the market on two slates.
- **Prospective candidates:** the frozen T1C, P4R and P4R5C remain the only open routes to improvement. They are collecting prospectively under unchanged protocols.

## 1. Evaluation integrity (P0 attribution directive)

- **What the "shadow" contracts were:** the 1,126 contracts labelled `cbb-v2-jm1-final-shadow-1.0.0` are pre-11-24 production quote-tick predictions. They were scored with the frozen opening artifacts (frozen commit e1353e5, jm1 b932fa21) before the tick fix 4f0de48. They are not a shadow model.
  - They were official in Grades, Boards and Performance.
  - Nothing was overwritten: a daily-fit prediction exists for all of them.
- **Source of the readiness figure:** the "3,722 lines, PTS significantly worse" figure is production `ops/reports/cumulative.json` `market_benchmark`, reproduced exactly. It mixed the two fits.

| Fit | Lines | D | PTS D |
|---|---:|---|---|
| Production daily fit | 2,688 | −0.0028 [−0.0090, +0.0034] | +0.0001 [−0.0103, +0.0104] |
| Frozen opening artifacts | 1,034 | +0.0210 [+0.0100, +0.0320] | +0.0436 [+0.0157, +0.0715] |

- **Erratum:** the readiness erratum is published (§C.1). "PTS significantly worse" is withdrawn.
- **Isolation:** confirmed.
  - Shadows read production only and write only their own `qa/final-*` directories.
  - The release references no shadow output.
  - WizardOfOdds publication is disabled.

**Reporting-pathway correction: status.**
- **Done (research side):** the erratum, and all MRD analyses on fit-separated populations.
- **Not yet in production:**
  - a model-source split of `prospective_monitor.market_benchmark` and the Performance workbook;
  - in the monitor's `line_table`, the earliest quote-side record instead of the first record by hash.
- **Impact today:** the monitor's hash-order choice has no current effect, since no line was quoted under two fits. Production receipts are unaltered.
- **What release requires:** a code change, production CI, SHADOW CI and owner exact-SHA authorization. **It is not deployed** (see §6).

## 2. Authenticated starting performance and mechanism (MRD-P0)

**Authentication**
- **Game:** 154,495 contracts on 497 games.
- **Player:** 6,126 settled contracts.
- **Repricing:** 0 differences above 1e-6 in both populations.
- **Timing:** no forecast after its cutoff and no quote after its cutoff.

| Category | Starting D (baseline population) | Principal mechanism (observational) |
|---|---|---|
| Game, all releases | +0.0077 [+0.0039, +0.0117] | Conditional-mean information. Encompassing model weight ≤ 0; oracle relocation of the incumbent shape to the market mean closes the gap; dispersion second order |
| Game, current spec 0f82c51 / f6f0937 | +0.0004 [−0.0076, +0.0083] | Inconclusive (2 slates) |
| SPREAD | +0.0117 [+0.0040, +0.0196] | Margin information. RMSE 12.22 vs market 11.78; concentrated in neutral-site, early-season and low-mismatch games |
| MONEYLINE | +0.0056 [−0.0006, +0.0123] | As spread |
| GAME_TOTAL / team totals | +0.0070 / +0.0049 … +0.0108 | Total information. RMSE 17.38 vs 16.98 |
| Player ALL (production daily fit) | −0.0018 [−0.0073, +0.0042] | Level with the market |
| PTS | +0.0019 [−0.0070, +0.0122] | Location noise. Mean-information slope 0.18; PMF dispersion nominal (PIT variance 0.0829); loss concentrated in large-minutes-error contracts |
| PRA | −0.0012 [−0.0126, +0.0097] | As PTS |
| AST | +0.0033 [−0.0056, +0.0134] | As PTS, weaker |
| FG3M (protected) | −0.0056 [−0.0155, +0.0043] | Competitive |
| REB (protected) | −0.0059 [−0.0133, +0.0023] | Competitive |

**What the calibration slope means.** The model's calibration slope at player lines is 0.45 overall and 0.12 for PTS. This is location noise in probabilities about twice as dispersed as the market's, not a PMF-width defect.
- The only recalibration that removes it shrinks the probability toward 0.5 at the market line. That is conditioning on the market (§14), so it is inadmissible for the independent originator and recorded as a limitation.

## 3. Corrections (§16 budget)

### Game: MRD-GC1, information-conditioned margin calibration

- **Specification:** μ*_M = β_s·μ_M, with the total and the PMF shape held fixed.
- **Strata:** neutral or home venue × days since season start ≤ 21.
- **Fit:** 2022–23 least squares without intercept, clipped to [0.5, 1].
- **Preregistration:** `PROTOCOL_MRD_GC1.json`, commit 9d866ae, before any evaluation metric.

| Stratum | β [se] | Estimation games |
|---|---|---:|
| Early neutral | 0.754 [0.060] | 589 |
| Early home | 0.938 [0.020] | 1,567 |
| Later neutral | 0.988 [0.055] | 851 |
| Later home | 0.925 [0.013] | 8,169 |

- **Run:** 2026-12-04 15:44–15:47Z, one guarded unit per step.
- **Artifacts:**
  - `s14f_eval_gc1.json`, sha256 f04e7c54…
  - `mrd_gc1_fit.json`, sha256 d20f7652…
  - `mrd_gc1_prod.json`, sha256 fb8cc7b0…

**Development gate (S14-FINAL criteria 1–6, unweakened; primary dseM)**

| Season | dseM [95% CI] | ΔCRPS_M | ATS Brier Δ [UB] | ML log loss Δ [UB] |
|---|---|---|---|---|
| 2024 | −0.430 [−1.092, +0.246] | −0.0107 | −0.00058 [+0.00018] | −0.00012 [+0.00107] |
| 2025 | +0.070 [−0.433, +0.581] | −0.0044 | −0.00031 [+0.00034] | +0.00094 [+0.00191] |
| 2026 | −0.208 [−0.820, +0.399] | −0.0116 | — | +0.00024 [+0.00115] |
| 2027 (examined) | +0.840 [−1.247, +3.170] | +0.0096 | +0.00035 [+0.00285] | −0.00068 [+0.00118] |

**Criteria outcome**

| Criterion | Result | Detail |
|---|---|---|
| 1. Primary upper bound < 0 in 2024 and 2025 | FAIL | |
| 2. Other component upper bound ≤ 0.5 | PASS | |
| 3. CRPS points ≤ 0 | FAIL | 2027 +0.0096 |
| 4. Market Brier / log-loss upper bound ≤ 0.001 | FAIL | 2025 ML +0.0019; 2027 ATS +0.0029 |
| 5. 2027 MSE points ≤ 0 | FAIL | +0.84 |
| 6. Protected subsets | FAIL | \|spread\| ≥ 12: +1.82, +2.91 |

**G7 (2026-27 production contracts; examined, development only)**
- GC1 − incumbent on SPREAD + ALT_SPREAD + MONEYLINE: −0.0014 [−0.0034, +0.0005] (n = 56,853). It passes as registered.
- GC1 − market: +0.0076 [+0.0021, +0.0130]. The market is still superior.
- Early-neutral stratum: −0.0197 [−0.0373, −0.0027] vs the incumbent (n = 2,602 contracts, 22 games).
- Current spec: +0.0005 vs the incumbent.

**Verdict: REJECTED_BY_REGISTERED_GATE.** The terminal rule applies: no re-specification, re-fit or amended strata.
- The early-neutral over-separation is real (β 0.75 historically; the 2027 stratum result above).
- It is too small a share of games to move season-level margin accuracy.
- Shrinkage harms large-spread games.

### Player correction

**None constructed (budget slot unused).**
- The authenticated baseline shows no significant player deficit.
- The admissible mechanism, minutes and rate location error, is exactly what the frozen P4R / P4R5C target. §16 forbids repeating their development.
- The only effective recalibration is market-conditioned.

### Combined candidate

**Not justified.** No component passed.

## 4. Per-category scorecard

| Category | Original deficit | Mechanism | Correction | Incumbent-relative | Market-relative after | Integration | Prospective | Remaining |
|---|---|---|---|---|---|---|---|---|
| Spread | +0.0117 (all releases) | Margin information | GC1 (rejected) | GC1 −0.0022 [−0.0051, +0.0007] on SPREAD (development) | +0.0095 [+0.0011, +0.0179] with GC1; incumbent +0.0117 | None | None | Left unchanged (market superior; current spec inconclusive) |
| Moneyline | +0.0056 n.s. | As spread | GC1 (rejected) | −0.0004 [−0.0009, +0.0001] | +0.0053 n.s. | None | None | Statistically inconclusive |
| Totals / team totals | +0.0049 … +0.0108 | Total information | T1C (frozen; not new work) | T1C development: dseT −1.4 … −3.4 (historical) | Market superior | Not integrated (prospective pending) | T1C running: 24 of 1,500 finals | Unchanged pending T1C |
| PTS | +0.0019 n.s. (daily fit); the +0.0118 premise withdrawn | Location noise / minutes | P4R / P4R5C (frozen) | P4R development pass (minutes CRPS) | Level with the market | Not integrated | P4R 388 of 25,000 player-games; P4R5C T0 12-05 | Statistically inconclusive (no deficit) |
| PRA / AST | −0.0012 / +0.0033 n.s. | As PTS | As PTS | — | Level | — | As PTS | Statistically inconclusive |
| FG3M / REB (protected) | −0.0056 / −0.0059 n.s. | Competitive | P4R5C FG3M factor (frozen) | P4R5C FG3M development −0.00027 CRPS | Level (model point estimate favourable) | — | P4R5C | Protected; unchanged |

**Evidence classes.** All 2026-27 numbers above are current-season development evidence on examined data. No prospective result exists yet for any candidate.

## 5. Production, collectors and resources

**Production**
- f6f0937 is live with rollback 0f82c51; both trees are intact.
- The D-1 natural acceptance gate passed at 2026-12-04 12:40Z: PREP, FEATURE_WARMUP, WALK_FORWARD, INITIAL_FORECAST, EXPORTS and HEALTH all PASS; public QA PASS; 0 watchdog aborts.
- All five workbooks are OK. The 14:05Z run also exited successfully.
- At 18:54Z:
  - morning, quotes, availability and retention units: last Result success;
  - no failed CBB units;
  - the 12-04 exports are complete.

**Collectors (untouched; last run 18:30–18:43Z, success)**

| Collector | Status |
|---|---|
| T1C | 24 finals after T0, 42 predicted pre-tip, 0 missing pre-tip |
| P4R | 18 games, 388 played player-games settled |
| P4R5C | T0 2026-12-05; 4 games captured; 388 CBBD acquisition calls |
| TR | Running |

**Isolation:** NBA, Massey and CBB In-Play were not touched.

**Compute and storage**

| Run | CPU / wall | Notes |
|---|---|---|
| MRD-A0 | 18 s CPU | — |
| MRD-P0 | 7 min 05 s CPU | The failed first attempt took 3 min 33 s |
| GC1 | under 1 min per step | — |
| Player smoke test | 17 s | — |

- **Limits:** every run used 1 core, MemoryMax 1400M, no swap, and started outside production windows.
- **Outputs:** 4.0 MB under `qa/s14-20261202/mrd`, plus 1.1 MB `gwork/f_gc1.parquet`.
- **Disk:** 40 GiB free (gate 38.5). Kept: frozen candidate dependencies, the GSP cache and WU0.

## 6. Remaining requirements

1. **Reporting correction (needs a successor SHA and owner exact-SHA authorization):**
   - model-source split in `prospective_monitor.market_benchmark` and in the Performance workbook (engine × fit), keeping the existing sheet schema;
   - the earliest-record line rule in the monitor.

   Production CI and SHADOW CI are required before deploy. Not started without authorization.
2. **Prospective decisions (automatic, unchanged protocols, by 2027-02-15 at the latest):**
   - T1C: 1,500 finals;
   - P4R: 25,000 player-games;
   - P4R5C: as P4R plus the FG3M rule;
   - TR: 600 games.

   A CONFIRMED candidate needs CI, SHADOW CI and an owner exact-SHA deploy before pricing.
3. **Publication:** WizardOfOdds publication stays disabled by owner policy. No real-money or unconfirmed actionable classification is enabled.

**This directive's corrective program is complete.** No further optimization program is recommended. The open questions are answered by the frozen prospective protocols.
