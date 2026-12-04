# MRD-A0 — Model attribution and evaluation integrity (2026-12-04)

Governing: docs/operations/CBB_P0_MODEL_ATTRIBUTION_DIRECTIVE.md (before any work under
CBB_MARKET_RELATIVE_DEFICIT_CORRECTION.md). Read-only investigation, executed 2026-12-04 04:06Z on the Droplet
(systemd-run, MemoryMax 1400M, no swap, 1 CPU, nice 10, 18 s CPU; outside every production window). Script
`scripts/mrd_attribution.py`; results `results/attribution_results.json` (sha256 ba89f873…),
per-contract attribution `results/contract_attribution.parquet` (97b8498f…, 6,193 rows).

Production was not touched. No receipt, table, workbook, frozen candidate or shadow evidence was modified or deleted.

## 1. Verdict

* The 1,126 contracts labelled `cbb-v2-jm1-final-shadow-1.0.0` are **not** from a separate shadow/challenger model.
  They are **production quote-tick predictions scored with the frozen opening artifacts** (JM1_FINAL trained through
  2025-26, artifact commit e1353e5, jm1_final sha256 b932fa21…) instead of the promoted daily walk-forward fit.
  The label is the production layer's generic constant `PRODUCTION_VERSION = "cbb-v2-jm1-final-shadow-1.0.0"`
  (cbb_platform/prod/config.py: "Production (shadow) constants" — the whole V2 production layer was SHADOW_ONLY
  readiness at the time).
* Cause (already documented in code, cbb_platform/prod/model_source.py `scoring_model`): until the 2026-11-24 tick fix
  (release 4f0de48) quote ticks called `run.daily` without a model and scored near-tip PMFs with the frozen artifacts,
  while lifecycle forecasts used the daily fit. One rule now serves both paths.
* They are in the market-performance table because they **were the official production predictions of those slates**:
  the latest pre-cutoff prediction is the graded one, and near tip that was the tick's. Inclusion was by design of the
  grading rule; the fit used to produce them was the defect. They appear in official Grades (11-20, 11-22, 11-23 files
  carry the label), Boards (11-23 carries it) and the cumulative Performance workbook (Selections sheet: 1,126 rows in
  every edition 11-24 → 12-03), pooled into its Overall / By Stat / By Engine aggregates.
* **Attribution contamination of the evaluation baseline is confirmed** (mixed fitted models pooled into one
  "model" statistic), **not** contamination of production by a shadow candidate. The readiness report's market
  statement ("PTS significantly worse than the market") rested on that mixed baseline and is withdrawn (§5).
* Live prospective shadows (T1C, P4R, P4R5C, TR) are strictly isolated (§6). No shadow prediction has ever entered
  production pricing, Boards, Grades, Performance or public payloads.

## 2. Per-contract attribution (item 1)

Every one of the 6,193 contracts was traced to its prediction receipt (0 missing): `ticks/<K…>/tick.json` (quote tick)
or `forecasts/<day>/<F…>/snapshot.json` (lifecycle run). Its PMF was found in that receipt's `pmfs.parquet` for all
6,193 rows, with the PMF `model_version` equal to the row's `model_version` in all 6,193 (0 mismatches) — the fitted
model is authenticated by the original PMF receipt.

| Fit | Source | Rows | Slates | Release(s) recorded in receipt |
|---|---|---:|---|---|
| FROZEN_OPENING_ARTIFACTS (`cbb-v2-jm1-final-shadow-1.0.0`) | quote tick | 1,126 | 11-17 … 11-23 (predicted 11-18 00:13Z … 11-24 02:40Z) | 366426b, 3d702b6, 85bc0fc, a9a3968, c11cb62, f618b28, 01d4ab1, 2199f81 |
| DAILY_WALK_FORWARD (`cbb-jm1-2026-27-<date>`) | lifecycle run | 749 | 11-18 … 12-02 | recorded from 11-23 (2199f81 … 0f82c51); 11-18 … 11-20 runs predate the commit field |
| DAILY_WALK_FORWARD | quote tick | 4,318 | 11-24 … 12-03 | 1f5ce4b … 0f82c51 (every tick records its release) |

Notes:
* `engine_id` names the deployed scoring **code** (correction stack), not the fitted parameters. It is recorded in the
  receipt for 2,603 rows and imputed for the rest from `ENGINE_HISTORY` by prediction time
  (performance.read_dataset → engine.legacy_engine). For the frozen rows the imputed engine (JM1_FINAL / RA2V1#437c07dc)
  is the correct code identity but hides that the fit differed — this is why the Performance "By Engine" tab pooled them
  with daily-fit rows.
* `tick.json.artifact_sha256.jm1_final` (b932fa21…) appears in **every** tick, before and after the fix: its scope is
  the frozen-opening hash gate ("artifact_sha256_scope: FROZEN_OPENING_HASH_GATE (the scoring model is
  tick.scoring.model_identity)"). It is not the scoring fit for post-fix ticks; the PMF receipt's model_version is.
* Engine population "JM1_FINAL" (daily fit, 105 settled lines 11-18 … 11-20) is a production engine version distinct
  from the frozen rows sharing the same code engine id.

## 3. Overwrites / replacement (item 4)

* `eval_key` (game|player|stat|slate) is unique: 0 keys carry two model versions; no row was overwritten.
* For all 1,126 frozen rows a daily-fit lifecycle prediction for the same game × player × stat exists in the original
  run receipts (`forecasts/<day>/F…/pmfs.parquet`). It was superseded by the later (near-tip) tick prediction under the
  grading rule, never deleted — the counterfactual remains replayable.
* No production prediction was mis-attributed in the receipts; the attribution gap is only in the reporting layer
  (label wording, imputed engine, pooled aggregates).

## 4. Separated populations — production-only market-relative metrics (items 6–8)

Same-time book no-vig market; settled (WIN/LOSS), oriented to OVER, non-push model probability. D = model − market
(positive = market better), 95% CI clustered bootstrap by game (B = 2000, seed 20261204). Calibration = logistic
recalibration intercept / slope on logit p. Closing = same contracts vs the closing no-vig at the exact line
(EXACT_LINE). Categories without de-vig pairs (STL, BLK, TOV, PA, RA, STOCKS) have no same-time market comparison.

### 4.1 Production daily walk-forward fit, cumulative (all engine versions 11-17 → 12-03)

| Stat | n | Brier model | Brier market | ΔBrier [95% CI] | ΔLogLoss [95% CI] | Cal. int / slope model | market | ΔBrier vs close |
|---|---:|---:|---:|---|---|---|---|---|
| ALL | 2,941 | 0.2438 | 0.2455 | −0.0017 [−0.0073, +0.0039] | −0.0018 [−0.0147, +0.0105] | −0.18 / 0.45 | −0.29 / 1.01 | −0.0011 [−0.0068, +0.0047] |
| PTS | 713 | 0.2510 | 0.2492 | +0.0019 [−0.0069, +0.0113] | +0.0070 [−0.0121, +0.0285] | −0.31 / 0.12 | −0.35 / 0.71 | +0.0039 [−0.0053, +0.0139] |
| AST | 508 | 0.2469 | 0.2433 | +0.0036 [−0.0056, +0.0129] | +0.0071 [−0.0137, +0.0273] | −0.05 / 0.51 | −0.14 / 0.97 | +0.0039 [−0.0055, +0.0134] |
| PRA | 527 | 0.2475 | 0.2484 | −0.0009 [−0.0119, +0.0098] | +0.0017 [−0.0231, +0.0255] | −0.24 / 0.28 | −0.33 / 1.26 | −0.0009 [−0.0121, +0.0098] |
| FG3M | 502 | 0.2340 | 0.2396 | −0.0056 [−0.0153, +0.0038] | −0.0098 [−0.0314, +0.0104] | −0.14 / 0.73 | −0.33 / 1.16 | −0.0056 [−0.0153, +0.0037] |
| REB | 622 | 0.2387 | 0.2447 | −0.0060 [−0.0134, +0.0017] | −0.0117 [−0.0271, +0.0036] | −0.16 / 0.75 | −0.25 / 1.11 | −0.0061 [−0.0134, +0.0016] |
| PR | 69 | 0.2343 | 0.2524 | −0.0181 [−0.0471, +0.0106] | −0.0365 [−0.0980, +0.0238] | −0.10 / 0.72 | (unstable) | −0.0114 [−0.0422, +0.0189] |

### 4.2 Currently deployed specification (0f82c51 math; f6f0937 output-identical), predictions ≥ 2026-12-02 01:07Z

| Stat | n | ΔBrier [95% CI] | ΔLogLoss [95% CI] |
|---|---:|---|---|
| ALL | 334 | −0.0125 [−0.0278, +0.0063] | −0.0258 [−0.0593, +0.0114] |
| PTS | 77 | −0.0130 [−0.0378, +0.0155] | −0.0260 [−0.0806, +0.0281] |
| FG3M | 60 | −0.0471 [−0.0663, −0.0252] | −0.0984 [−0.1377, −0.0497] |
| REB | 69 | −0.0092 [−0.0262, +0.0119] | −0.0190 [−0.0573, +0.0275] |
| PRA | 62 | −0.0013 [−0.0281, +0.0265] | −0.0020 [−0.0578, +0.0588] |
| AST | 54 | +0.0119 [−0.0130, +0.0361] | +0.0242 [−0.0321, +0.0781] |

Two slates only (≈ 60 games): no claim; the FG3M interval excludes zero but is a two-slate, multiple-category result and
is not evidence of market superiority (directive §14 requires prospective confirmation).

### 4.3 Frozen opening artifacts (defect period, reference only — not a production-model statistic)

| Stat | n | ΔBrier [95% CI] | ΔLogLoss [95% CI] |
|---|---:|---|---|
| ALL | 886 | +0.0164 [+0.0041, +0.0289] | +0.0366 [+0.0093, +0.0641] |
| PTS | 204 | +0.0332 [+0.0093, +0.0616] | +0.0748 [+0.0238, +0.1386] |
| PRA | 170 | +0.0246 [+0.0017, +0.0484] | +0.0559 [+0.0073, +0.1029] |
| AST | 153 | +0.0132 [−0.0086, +0.0340] | |
| REB | 196 | +0.0076 [−0.0137, +0.0287] | |
| FG3M | 137 | +0.0008 [−0.0131, +0.0141] | |

Per-engine-version daily-fit populations (JM1_FINAL 105; RA2V1#437c07dc 24; #a4b0cb64 564; #03e534d2 280;
#972018d0 1,161; #866789e4 807) are in results/attribution_results.json → populations["ENGINE …"]; none is pooled with
another fit.

## 5. Reconciliation of the 3,722-line readiness statement (item 5)

* Readiness report (5cf0d4f / 0afa49a) §C.1: 3,722 same-time lines (PTS 992, AST 618, PRA 641, FG3M 597, REB 793,
  PR 81), ΔBrier +0.0038 [−0.0020, +0.0096]; PTS +0.0118 [+0.0005, +0.0231] "significantly worse".
* Source located and reproduced exactly: the production prospective monitor's report
  `ops/reports/cumulative.json → market_benchmark` (cbb_platform/prod/prospective_monitor.py: one row per quoted
  (game, player, market, line) across all quote ticks, per-book no-vig averaged over books, settled / non-push / clean,
  game-clustered interval). Re-running the live release's own functions read-only (`scripts/mrd_monitor_split.py`,
  results/monitor_split.json sha256 7d06eb09…) gives 3,722 lines, ΔBrier +0.0038 [−0.0020, +0.0096] — identical.
  (It is a different population from the graded-contract table of §4: every quoted line, not one graded contract per
  player × stat; both are reported, never combined.)
* That population pooled both fits. Split by the model_version of each line's quote-side record:

  | Monitor population | Lines | ΔBrier [95% CI] | ΔLogLoss [95% CI] | PTS ΔBrier [95% CI] (lines) |
  |---|---:|---|---|---|
  | All (as published) | 3,722 | +0.0038 [−0.0020, +0.0096] | +0.0107 [−0.0021, +0.0235] | +0.0118 [+0.0005, +0.0231] (992) |
  | Production daily fit | 2,688 | −0.0028 [−0.0090, +0.0034] | −0.0037 [−0.0174, +0.0100] | +0.0001 [−0.0103, +0.0104] (725) |
  | Frozen opening artifacts | 1,034 | +0.0210 [+0.0100, +0.0320] | +0.0481 [+0.0239, +0.0722] | +0.0436 [+0.0157, +0.0715] (267) |

  Daily fit by market: AST +0.0017 [−0.0082, +0.0116]; FG3M −0.0083 [−0.0184, +0.0018]; PR −0.0102 [−0.0418, +0.0215];
  PRA −0.0028 [−0.0147, +0.0091]; REB −0.0051 [−0.0127, +0.0025].
* The same conclusion holds on the graded-contract population (§4): mixed PTS +0.0089 [−0.0001, +0.0186] (917);
  daily fit +0.0019 [−0.0069, +0.0113] (713); frozen +0.0332 [+0.0093, +0.0616] (204).
* Latent monitor defect (no current effect): line_table keeps the first quote-side record per line **by record_id**,
  a SHA-256 hash, i.e. an arbitrary tick's prediction rather than the earliest. No settled line was quoted under two
  fits (0), so the published split is unaffected; within one fit it can still pick a later tick. To be fixed together
  with the model-source split (§7).
* **Correction:** "PTS significantly worse than the market" is withdrawn as a statement about the production model.
  The authenticated production baseline is §4.1: no category is significantly different from the same-time market in
  either direction. The directive §3 starting evidence (player rows) is superseded by §4.1 for all MRD work. The game
  market figures (2,733 official game selections) are unaffected: the game model has a single version (1.3.0) over the
  whole game evaluation period; they are re-authenticated in MRD-P0.
* Material new observation for MRD-P0 (no correction made here): the production model's calibration slope is well
  below 1 (overall 0.45; PTS 0.12; PRA 0.28; AST 0.51) while the market's is ≈ 1 — equal Brier with much flatter
  realised-vs-predicted dependence, i.e. the model's probabilities are over-dispersed relative to outcomes. This is the
  priority diagnostic for P0, replacing the withdrawn "PTS mean deficit" premise.

## 6. Isolation of prospective shadows (item 9)

* cbb-final-t1c/p4r/p4r5c-shadow units: User cbb-originator; ReadOnlyPaths=/var/lib/sports-models;
  ReadWritePaths only their own qa/final-* directory; MemoryMax 700–1000M; last Result success.
* The live release (f6f0937) has no reference to qa/final-*, qa/s14-*, FINAL-P4R/FINAL-T1C identifiers.
* Production performance tables contain only the two production-pathway fits; no row carries a challenger identity.
* WizardOfOdds publication is disabled (env WIZARDOFODDS_PUBLICATION=disabled; launcher refuses otherwise); the local
  public payload is rebuilt row-for-row from Boards (WIZARDOFODDS_ROW_QA), so it can only contain Board rows.

## 7. Correction of the reporting pathway (item 10)

Done now (no receipt modified):
* This report and results supersede the readiness report's player-market statement (erratum added to
  docs/operations/CBB_ORIGINATOR_FINAL_PRODUCTION_READINESS.md §C.1).
* All MRD work uses fit-separated populations from contract_attribution.parquet; mixed statistics are reference only.

Required production change (prepared after the D-1 gate; deploy only on exact-SHA owner authorization via CI + SHADOW
CI): (a) the prospective monitor (cumulative.json market_benchmark and strata) must report by model source and choose
the earliest record per line (prediction_as_of, then record_id) instead of hash order; (b) the Performance workbook must
stop pooling fitted models. Minimal, schema-preserving change: carry a
`model_source` (DAILY_WALK_FORWARD / FROZEN_OPENING_ARTIFACTS, derived from the row's receipt model_version) and break
"By Engine" down by engine × model source, with the frozen-artifact rows flagged as defect-period rows; Overall keeps
the published-history total and adds a production-daily-fit line. Original evaluation receipts stay immutable. Not
started before the gate because the Performance sheet contract is part of the pending D-1 natural verification.
