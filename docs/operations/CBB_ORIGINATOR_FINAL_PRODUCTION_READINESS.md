# CBB Originator — Final Production Readiness (Final Completion Mandate §18)

Status: FINAL 2026-12-03. Production: release **f6f0937** (D-1 corrective pass), deployed 2026-12-03 21:46:56Z under owner exact-SHA authorization; rollback 0f82c51. Natural-run verification: §E.1.
Governing: CBB_ORIGINATOR_FINAL_COMPLETION_MANDATE.md, CBB_ORIGINATOR_P0_NO_REBUILD_ADDENDUM.md,
CBB_ORIGINATOR_FINAL_MINUTES_CORRECTION_DIRECTIVE.md. Execution log, deviations and incident I-1:
docs/audits/2026-12-03-final/EXECUTION_LOG.md.

**Evidence status (read first).** Every historical season, including F2026 (2025-26), has been examined during
development (the owner authorized read-only access to the protected season for S14-FINAL). F2026 is therefore
DEVELOPMENT evidence, not an untouched holdout. The only genuine confirmation available is prospective 2026-27 data
collected after a candidate is frozen; no candidate in this report has such confirmation yet.

## A. Executive verdict

| Question | Answer |
|---|---|
| Is the production model operational? | Yes. 0f82c51 produced every scheduled forecast through 2026-12-03. On 2026-12-02 the Phase B watchdog cut 2 of 4 refreshes' exports (D-1). The output-identical correction f6f0937 has been live since 21:46:56Z (rollback 0f82c51). Its first natural refresh (18:00 ET) PUBLISHED with Phase B 695 s, versus 942–971 s for the day's earlier refreshes. Morning verification with all five workbooks is scheduled automatically (§E.1). |
| Is the daily lifecycle fully autonomous? | Yes on the Droplet (settlement, state, walk-forward refit, morning forecast, 4 availability refreshes, 10-min quote wakes, exports, retention, health). No MacBook step. The D-1 export lag is corrected in f6f0937. |
| Has the model been mathematically improved? | In development, yes; in production, not yet. P4R (constrained game-script minutes allocation) passed its registered gate on F2026. The P4R + WU5-C FG3M combination (P4R5C) also passed. T1C (totals) passed its development gate. None is confirmed prospectively. T1C and P4R have frozen automatic shadows that are never used for pricing. P4R5C has a frozen automatic shadow from 2026-12-05 (owner authorized 2026-27 shot acquisition 2026-12-03). |
| Is market superiority established? | No, in no category. Game markets (2026-27 production, 2,733 graded official selections): same-book no-vig market Brier 0.2357 vs model 0.2451; the market is better in ML, spread, total and team totals. Historical closing markets beat the game model on totals and margin in every season; T1C narrows the gap but does not close it. Player props (2026-27 same-time lines, 3,722): model − market Brier +0.0038 [−0.0020, +0.0096], not significant overall. PTS is significantly worse than the market: +0.0118 [0.0005, 0.0231] (992 lines). **[Withdrawn 2026-12-04: mixed-fit population; production daily fit PTS +0.0001 [−0.0103, +0.0104] — see erratum §C.1.]** |
| Is the model validated for actionable use? | No. Actionability stays fail-closed (SHADOW_ONLY, wagering disabled). |
| Genuine remaining dependencies | (1) Automatic natural verification of f6f0937 on the 2026-12-04 morning (12:40Z and 14:05Z; auto-rollback only on hard failure). (2) Automatic prospective decisions for T1C, P4R and P4R5C (by 2027-02-15 at the latest). A CONFIRMED candidate still needs a successor SHA and owner exact-SHA authorization. (3) WizardOfOdds publication stays disabled by owner policy. |

## B. Mathematical changes

### B.1 Dispositions of every final candidate

| Candidate | Registered protocol | Disposition | Key evidence |
|---|---|---|---|
| WU2-L (game, level/strength split) | PROTOCOL_S14_GAME (S14-FINAL) | REJECTED_BY_REGISTERED_GATE | Holm p 0.0185; fails criteria 3, 5; 2027 dseT +0.151 [−3.33, 3.19] |
| WU1-C (game, factor block, total+margin) | S14-FINAL | REJECTED_BY_REGISTERED_GATE | fails criteria 2–6; 2027 dseM +2.53; ATS/ML UB > 0.001 |
| WU3-C (game, zero-q correction) | S14-FINAL | REJECTED_BY_REGISTERED_GATE | total worse: 2025 dseT +1.63 [0.11, 3.20]; bias 0.58 → 1.26 |
| T1C (WU1-C totals only, incumbent margin) | PROTOCOL_FINAL_GAME_T1C (0ff51cb) | DEVELOPMENT PASS → PROSPECTIVE_VALIDATION_RUNNING | §B.2 |
| WU4-C (player minutes game-script) | PROTOCOL_S14F_PLAYER | REJECTED_BY_REGISTERED_GATE (record preserved) | rotation crps_c +0.00123 [−0.00084, 0.00329]; cold crps_u +0.00158 [0.0006, 0.0028]; ρ renormalization moved r=0 rows |
| P4R (corrected WU4-C: KKT constrained allocation) | PROTOCOL_FINAL_PLAYER_P4R (1849ed3) | DEVELOPMENT PASS (same gate as WU4-C, not weakened) | §B.3 |
| WU5-C (shot-range conversion factors) | PROTOCOL_S14F_PLAYER (A1/A2) | FG3M: DEVELOPMENT PASS; PTS: REJECTED_BY_REGISTERED_GATE | §B.4 |
| P4R5C (P4R + WU5-C FG3M component) | P4R amendment A1 (1bd0a71) | DEVELOPMENT PASS (union of the P4R gate and the WU5-C FG3M gate, Holm ×2) | §B.5 |
| WU6 | S14-FINAL | REJECTED (earlier) | — |
| D-1 (availability Phase B watchdog) | bounded corrective pass | SUCCESSOR f6f0937, output-identical, awaiting authorization | §D, §E |

### B.2 T1C — game totals

* Previous deficiency: the incumbent game model (1.3.0) total is too separated / biased on totals (S08/GSP); market beats it.
* Specification: WU1-C total (ridge on team four-factor block, lambda_beta 1000, frozen s14f_wu1c_fit.json) with the
  incumbent margin exactly (margin difference ≤ 1.4e-14); joint PMF through the production 1.3.0 pathway
  (GMod.targets → build → canonical → coherence).
* Development (Gaussian dseT, T1C − incumbent): 2024 −3.26, 2025 −1.39, 2026 −2.07, 2027 −3.35; dcrpsT 2027 −0.0498.
  Production-PMF 2027 (n 1,292): PMF total CRPS −0.0434 [−0.076, −0.013]; O/U Brier −0.0016 [−0.0031, −0.0001];
  ML log loss and ATS Brier ≈ 0 (max |ΔP_home| 0.0004). Gate D: PASS (5/5).
* **Caution:** 2025 PMF chunk 0 (n 1,439): PMF total CRPS +0.0204 [−0.008, 0.049] and O/U Brier +0.00134
  [0.00004, 0.0024] — worse. The development pass is not uniform across seasons.
* Market: closing-total MSE gap to market 5.7–13.7 (T1C) vs 8.8–17.0 (incumbent) by season: the market remains superior.
* Production integration: NOT integrated (shadow only). Frozen collector cbb-final-t1c-shadow.timer (hashes in
  qa/final-t1c/FROZEN_SHA256SUMS), first live run 2026-12-03 12:20Z: 24 games predicted pre-tip, coherent, 28 s CPU.
  Terminal rule: first 1,500 finals after T0 (2026-12-03 12:00Z) or 2027-02-15 → CONFIRMED iff dseT UB < 0, PMF total
  CRPS point ≤ 0, ML log-loss and ATS Brier UB ≤ 0.001 (decision.json, automatic).

### B.3 P4R — player minutes (final player candidate)

* Previous deficiency (WU4-C): useful game-script minutes information, but unrestricted team renormalization moved
  cold-start rows and rotation 6–8 deteriorated.
* Specification (1849ed3): protected rows (no history / absent / q = 0 / no estimate) keep the R_RD table verbatim;
  θ_i = θ_tier + γ·[(μ − m̄)/10, cv − c̄, stab − s̄]; raw d_i = μ(exp(θ_i·x) − 1); KKT allocation minimizing
  Σ w (d' − d)² s.t. Σ q d' = 0 per team-game, 1 ≤ μ + d' ≤ max(38, μ); infeasible → suppressed; σ' = σ·exp(δ_tier·x).
* Fit (F2025, chronological λ_γ selection on a 60/40 date split, grid 1e-4..1): λ_γ 0.01; θ (TOP5, ROT, BENCH)
  0.147 / 0.217 / 0.321; δ 0.061 / −0.093 / 0.029; γ −0.059 / 0.045 / 0.013; κ 4.58; train CRPS 3.3700 → 3.3579;
  max |Σ q d'| 2.5e-14; 0 suppressed team-games.
* Verification before simulation: synthetic + extreme + real-path self-test PASS (protected tables and simulated
  outputs identical, 105,872 protected rows; participation unchanged; zero adjustment reproduces the incumbent exactly).
* F2026 development gate (P4R − R_RD, game bootstrap B 1000): PASS.

| Population | n played | Δ cond. minutes CRPS | Δ uncond. minutes CRPS | Δ PTS | Δ PRA |
|---|---|---|---|---|---|
| Overall | 112,504 | −0.01088 [−0.01325, −0.00840] | −0.00574 [−0.00682, −0.00458] | −0.00422 [−0.00513, −0.00329] | −0.00619 [−0.00761, −0.00478] |
| TOP5 | 47,871 | −0.01534 | −0.01405 | −0.00208 | −0.00152 |
| ROTATION 6–8 | 26,880 | −0.00512 [−0.00724, −0.00295] | −0.00483 | −0.00288 | −0.00444 |
| BENCH 9+ | 37,753 | −0.00933 | −0.00307 | −0.00790 | −0.01336 |
| COLD_NO_HISTORY | 474 | 0 exactly | 0 exactly | 0 exactly | 0 exactly |

  Participation log loss / Brier: exactly 0 in every population. TOP5 small deteriorations within the registered
  guard: AST +0.00083, FG3M +0.00036, STL +0.00032, TOV +0.00019, RA +0.00093, STOCKS +0.00044.
* Market: no player market evidence for P4R (development only).
* Production integration: NOT integrated (shadow only). Frozen collector cbb-final-p4r-shadow.timer, protocol amendment
  A2_shadow (registered before T0), hashes in qa/final-p4r/FROZEN_SHA256SUMS. T0 is 2026-12-04 00:00Z. The first live run
  (2026-12-03 16:40Z) predicted 18 games pre-tip.
  Implementation checks on the 2026-12-02 slate (63 games, 2,962 players):
  * selftest: protected rows identical (1,191); cold-start, absent and q=0 rows all protected; max |Σ q d'| 1.7e-14;
    bounds hold; 0 suppressed.
  * replay: end to end, implementation only, outside the population.
  Terminal rule: first 25,000 settled played player-games after T0, or 2027-02-15. CONFIRMED iff the overall minutes
  crps_c UB < 0 and the TOP5 / ROT / BENCH / COLD crps_c and crps_u points are ≤ 0. Never used for pricing until CONFIRMED.

### B.4 WU5-C — shot-range conversion

* Data: 2025-26 CBBD shooting plays (owner-authorized compact acquisition; 258 calls; 99.55% of DI games, FGA exact 99.44%).
* Fit (F2025): k RIM 53.3, JUMPER 155.8, THREE 359.9, FT 23.7; ω_PTS 0.2865, ω_FG3M 0.2686.
* F2026 gate (P5C − R_RD): FG3M −0.00018 [−0.00032, −0.00003], Holm 0.008, guards pass → PASS;
  PTS −0.00040 [−0.00103, +0.00030], p 0.10 → FAIL. Other stats exactly unchanged.
  Note: BENCH FG3M +0.00021 [0.00004, 0.00039] (within the 0.005×level guard).
* Production: requires 2026-27 shooting-play acquisition, which the owner authorization does not cover → owner decision (§F).

### B.5 P4R5C — P4R with the WU5-C FG3M component (amendment A1, registered before any P4R5C metric)

* Specification: R_RD arm, FG3M mean × f5c_f3 (frozen WU5-C fit; the PTS factor is not carried, since it was rejected),
  then the P4R minutes adjustment.
* F2026 (P4R5C − R_RD, n played 112,504): the minutes and all non-FG3M effects equal P4R's. FG3M −0.00027 [−0.00044, −0.00009],
  p 0.002, Holm ×2 0.004 → the FG3M gate passes. The P4R gate passes in every protected population (COLD exactly 0). Union PASS.
* Production: NOT integrated (shadow only). On 2026-12-03 the owner authorized compact 2026-27 CBBD shooting-play acquisition
  for this test.
  * Backfill: 268 calls; 1,694 of 1,781 finals covered.
  * Daily fill: ≤ 60 calls/day, ≤ 4,000 in total.
  * Collector: frozen cbb-final-p4r5c-shadow.timer, protocol amendment A3 (registered before T0 = 2026-12-05 00:00Z).
  * Selftest on 2026-12-03: factor mean 1.012, sd 0.054, 46% of players adjusted (F2026 reference: 1.011, 0.048, 49%);
    shot-derived vs box 3PA / 3PM agree 99.7% / 99.9%.
  * Replay on 2026-12-02: end-to-end implementation exercise only (1,305 rows); it is not population evidence.
  * Terminal rule: CONFIRMED iff the P4R shadow is CONFIRMED, the FG3M component beats P4R alone (UB < 0, p×2 ≤ 0.05, protected
    points within the guard), and no 12-stat deterioration beyond 0.005 × level.

## C. Complete performance scorecard

### C.1 Production, 2026-27 prospective (release lineage through 0f82c51, cumulative.json, 1,197 settled games)

> **ERRATUM 2026-12-04 (model attribution, docs/audits/2026-12-04-market/MODEL_ATTRIBUTION_REPORT.md).** The player
> market comparison below (3,722 lines; PTS 992) pools two fitted models: 1,034 lines priced before the 2026-11-24 tick
> fix by quote ticks using the frozen opening artifacts (label `cbb-v2-jm1-final-shadow-1.0.0`) and 2,688 lines from the
> production daily walk-forward fit. Split: daily fit −0.0028 [−0.0090, +0.0034], PTS +0.0001 [−0.0103, +0.0104] (725);
> frozen artifacts +0.0210 [+0.0100, +0.0320], PTS +0.0436 [+0.0157, +0.0715] (267). The statement "PTS is
> significantly worse than the market" is **withdrawn** as a statement about the production model; no production-fit
> category differs significantly from the same-time market in either direction. Original figures are retained below
> unchanged for the record. Game-market figures are unaffected (single game model version).

Player categories, 22,062 played player-games each. Signed error = mean(projection − actual). Market comparison uses the
same-time book line (no-vig), model − market; negative means the model is better.

| Stat | Signed error | Lines | Model − market Brier [95% CI] |
|---|---|---|---|
| PTS | +0.1135 | 992 | +0.0118 [+0.0005, +0.0231] (market better, significant); log loss +0.0299 [+0.0045, +0.0553] |
| REB | +0.0198 | 793 | −0.0010 [−0.0086, +0.0066] |
| AST | −0.0012 | 618 | +0.0055 [−0.0035, +0.0144] |
| FG3M | +0.0121 | 597 | −0.0060 [−0.0144, +0.0024] |
| STL | −0.0181 | 0 | no market lines |
| BLK | +0.0012 | 0 | no market lines |
| TOV | −0.0568 | 0 | no market lines |
| PRA | +0.132 | 641 | +0.0054 [−0.0051, +0.0159] |
| PR | +0.133 | 81 | −0.0008 [−0.0287, +0.0271] |
| PA | +0.112 | 0 | no market lines |
| RA | +0.0185 | 0 | no market lines |
| STOCKS | −0.017 | 0 | no market lines |
| All lines | — | 3,722 | +0.0038 [−0.0020, +0.0096]; log loss +0.0107 [−0.0021, +0.0235] |

Game markets (CBB_Game_Performance, 2,733 graded official selections; same-book no-vig market):

| Market | Model Brier | Market Brier |
|---|---|---|
| All | 0.2451 | 0.2357 |
| Moneyline | 0.191 | 0.185 |
| Spread | 0.264 | 0.250 |
| Game total | 0.257 | 0.250 |
| Team totals | 0.254–0.258 | 0.245–0.248 |

Same-time vs closing: the figures above are same-time (entry) lines. Closing-line comparisons for game markets come from the
historical development evaluation (§B.2): the closing market beats the model on totals and margin in every season. No
category shows model superiority over either the same-time or the closing market.

### C.2 Development candidates (F2026 = development evidence, not a holdout)

* T1C, totals: §B.2. 2027 production-PMF total CRPS −0.0434 [−0.076, −0.013]; O/U Brier −0.0016 [−0.0031, −0.0001].
  2025 chunk 0 is worse (+0.0204, CI includes 0).
* P4R / P4R5C, all 12 categories (F2026, Δ CRPS vs the R_RD incumbent, n played 112,504):

| Stat | P4R5C Δ [95% CI] |
|---|---|
| PTS | −0.00422 [−0.00513, −0.00329] |
| REB | −0.00092 [−0.00127, −0.00057] |
| AST | −0.00009 [−0.00025, +0.00007] |
| FG3M | −0.00027 [−0.00044, −0.00009] (P4R alone: minutes-only effect; WU5-C alone −0.00018) |
| STL | −0.00001 [−0.00009, +0.00006] |
| BLK | −0.00001 [−0.00006, +0.00004] |
| TOV | −0.00014 [−0.00020, −0.00006] |
| PRA | −0.00619 [−0.00761, −0.00478] |
| PR | −0.00584 [−0.00713, −0.00458] |
| PA | −0.00457 [−0.00566, −0.00344] |
| RA | −0.00116 [−0.00164, −0.00067] |
| STOCKS | −0.00002 [−0.00013, +0.00008] |
| Minutes crps_c / crps_u | −0.01088 [−0.01325, −0.00840] / −0.00574 [−0.00682, −0.00458] |

  These are improvements over the incumbent, not over the market. Their market effect is unknown until the shadows settle.

## D. Production health (verified 2026-12-03 ~16:45Z)

| Item | Status |
|---|---|
| Active release | f6f0937397f3eeaeaa3f59bdcb71d91c10eb3a58 (`current` symlink), live since 2026-12-03 21:46:56Z (previously 0f82c51, from 2026-12-02 01:07Z). The health rows below were verified on 0f82c51 at ~16:45Z; post-activation evidence is in §E.1 |
| Rollback release | 0f82c512b682568e71f6d63411d1c81bd3501ec8 (ROLLBACK_RELEASE; tree sha256 verified after the deploy). ab4017e was pruned at deploy. Exactly one active and one rollback release are retained |
| Engine / parameter identity | engine JM1_FINAL+RA2V1[AST,FG3M,STL,REB]+D5+PTSC1[0]+TOVT1+DEV1+CTX1+PI2+B1#866789e4cfa9; R_RD in run.daily; game model 1.3.0; active walk-forward model cbb-jm1-2026-27-20261203 (manifest cac606a0…, promoted 11:51:56Z, gates PASS) |
| Lifecycle 2026-12-03 | MORNING_COMPLETE true; PREP, FEATURE_WARMUP, WALK_FORWARD, INITIAL_FORECAST, EXPORTS, HEALTH all PASS. 10:00 ET availability refresh PUBLISHED (Phase B 942 s, 1,016 s total). Timers armed: 13:00 / 16:00 / 18:00 ET refreshes, 10-min quotes, retention, selection audit, morning, morning-recover |
| Data freshness | state S20261203T163027Z-d28216875e9c, last_successful_sync 16:30:27Z; training cutoff D-1; RotoWire acquisition 15:00Z auth PASS (7 curated identity actions pending, flagged EXPIRING_SOON) |
| Daily workbooks (exports/2026-12-03) | Boards (Player Props, Game Lines, 60%+, 65%+, Model Coverage; 8,580 rows); Distributions (8,580); Grades for 12-02 (11 tabs, 2nd tab "Success by Stat and Role"); Performance (10 tabs); Game Performance (12 tabs) |
| Export QA | public/qa_receipt.json WIZARDOFODDS_ROW_QA PASS (120 game rows, 17 prop rows, 0 mismatches, 24 spreads checked) |
| Disk / memory | / 41 GiB free (43,508,588,544 B ≥ gate 41,339,060,224 B); MemAvailable ~6.6 GB. Research footprint: qa/s14 755 MB → see §D.2 |
| External publication | WIZARDOFODDS_PUBLICATION=disabled, AUTOMATIC_WAGERING=disabled, REAL_MONEY_ACTIONABILITY=disabled (owner policy). The validated payload is produced daily (public/cbb_public_v1.json + QA receipt). No claim of public-site update is made |
| Actionability | Game: SHADOW_ONLY (market better in every market type). Player: SHADOW_ONLY (no category shows market superiority; PTS significantly worse) |
| Incident | I-1 (bare `systemctl reset-failed`, 09:38Z) cleared other models' failed markers; nothing was restarted. EXECUTION_LOG.md |

### D.1 D-1 availability Phase B watchdog (authenticated operational defect)

* 2026-12-02 15:00Z and 21:00Z refreshes: forecasts completed and persisted (62 / 61 games, snapshot index appended),
  exports cut at the 1,800 s watchdog (PHASE_B_WATCHDOG_ABORT). Availability changes therefore reached the forecast
  snapshots; that window's workbooks lagged until the next export.
* Not caused by research units (none active 14:12–16:00Z or 20:16–21:35Z).
* Export step grows with the season: 141–217 s (11-25/26) → 361–378 s (12-02), ≈ +25 s/day — an unbounded cumulative
  rebuild; the PMF-evidence step costs 92–153 s on ~61-game slates (per-PMF DataFrame construction).
* Root causes (cProfile, production unit environment, state read-only):
  * `pmf_evidence.from_run` built one DataFrame per PMF: 28.9 s for 20 games / 7,236 PMFs.
  * `market_exports.actuals()` re-read every ticks/*/actuals.parquet on each call (4,051 reads), which is O(season²):
    the Performance component took 134.7 s on 12-02 and grows daily.
  * `game_quotes.closing` parsed the tip Timestamp per quote row.
* Correction (successor f6f0937, output-identical): column-wise from_run (1.5 s, identical frame and dtypes); per-process
  game-id index of actuals files keyed by (path, mtime_ns, size), so a file is read fully only when it contains wanted games
  (Performance 49.3 s); tip per game in `closing` (Game Grades 19 s → 10 s).
* Expected effect: Phase B time falls by roughly 2–4 min per refresh on 60-game slates. The cumulative growth term is removed.
  The watchdog stays at 1,800 s (no limit change).

### D.2 Storage

Research cleanup (Droplet, 2026-12-03 ~16:50Z): removed the D-1 profiling outputs (qa/s14/d1, 105 MB) and the per-row F2026
evaluation intermediates (work/eval_F2026_{P4C,P4R,P4R5C,P5C}, 117 MB). Compact results and gates are committed. Free disk went
from 43,505,737,728 to 43,733,942,272 B (qa/s14 755 → 538 MB). Kept: rvenv (the P4R shadow interpreter), work/f5c_factor_F2026
(P4R5C reproducibility), gwork (T1C selftest), wu0, acq/f5 compact parts. Mac: scratchpad profiler copies removed. Production
growth (~3.35 GB/day host-wide, mostly non-CBB) is managed by the retention timer. Production, rollback, receipts, the GSP cache, the WU0 collector,
the T1C/P4R/TR shadows and their frozen dependencies are preserved.

## E. Final deployment handoff

**Exact successor SHA: f6f0937397f3eeaeaa3f59bdcb71d91c10eb3a58** (branch release/final-d1-20261203; parent 0f82c51 =
production). Changes: cbb_platform/prod/pmf_evidence.py, market_exports.py, game_quotes.py, plus tests/test_d1_phase_b_perf.py.
No model, parameter, engine or schedule change: the engine id and every forecast are unchanged.

Evidence:
1. Unit tests: test_d1_phase_b_perf.py (5 identity tests against the former implementations, including cache invalidation)
   PASS. 324 affected-suite tests passed, 1 skipped.
2. SHADOW CI (release/**): run 47152488264 success. Production CI (production/final-d1-20261203): run 47152494094 success (2026-12-03 16:50:57Z).
3. Sandbox replay: component-level, on 2026-12-02 production data. Each component ran in the production availability-unit
   environment (EnvironmentFile, CBB_GAME_MODEL=SHADOW, /var/lib/sports-models read-only, outputs under qa/):
   * Performance workbook byte-identical (sha 1248af42…); the receipt differs only in writer_sha256, which causes one benign
     rewrite after deploy.
   * Game Grades result identical (256 rows, sha 2381443a…).
   * Player Grades: all 9 tables identical (sha 51f88700…).
   * pmf_evidence frame identical.
   Evidence: docs/audits/2026-12-03-final/d1/.
   A full end-to-end Phase B replay was **not** run. It needs the production MemoryMax 3,200M, which fails the research
   admission rule (MemAvailable − cap ≥ 4 GiB; MemAvailable ~6.6 GB). A full state copy would also breach the disk gate.
   Game Performance (`gperf`) could not be profiled under the 1,400M research cap. Its only changed dependency
   (`closing`) is covered by the identity unit test.
4. Exports check: the 2026-12-03 production exports on 0f82c51 are complete (§D). The successor produces identical outputs
   for the changed components.

### E.1 Deployment (owner exact-SHA authorization, 2026-12-03)

Pre-deploy verification (21:29–21:31Z):
* Both CI runs succeeded on exactly f6f0937 (production 47152494094, SHADOW 47152488264).
* Release integrity: git archive staged at releases/f6f0937….tmp. It differs from the 0f82c51 tree in exactly the 4 committed
  files, with the candidate hashes verified before. Both the 0f82c51 and ab4017e trees passed sha256 checks.
* Production health: the 16:00 ET refresh PUBLISHED at 21:22Z; morning 12-03 all PASS.
* Resources: 43.1 GB free (≥ gate); MemAvailable 6.65 GB.
* Isolation: no NBA, Massey or In-Play file, unit or timer touched.
* Staged code import-checked in the production venv.

Activation: /root/cbb-final-d1-deploy.sh (derived from the S12 script; auto-rollback on preflight failure). It waited for the
in-flight quotes tick, then deployed at 21:46:56Z. Receipt audit/final-d1-20261203/deploy_receipt.jsonl:
* PREFLIGHT OK on f6f0937;
* ROLLBACK_RELEASE = 0f82c51, tree OK;
* CBB_EXPECTED_COMMIT = f6f0937;
* units unchanged;
* ab4017e pruned.

Natural verification:
* Quotes ticks after activation succeed and are faster: idle 2.7–4.1 CPU-min versus 4–5.5 before; due tick 11.4 versus 13.3 min.
* 18:00 ET availability refresh (23:00Z, first natural Phase B): PUBLISHED, Phase B lock held 695 s versus 942 s and 971 s for
  the day's earlier refreshes on 0f82c51.
  * Boards, Distributions and Game Performance were rewritten by the refresh. Performance and Grades were rewritten by
    post-activation ticks.
  * All five workbooks are valid. Grades 2nd tab is "Success by Stat and Role". Public QA PASS, 0 mismatches.
* The morning chain of 2026-12-04, which writes all five workbooks including Grades, is verified automatically by
  cbb-final-d1-verify.timer at 12:40Z and 14:05Z (receipt audit/final-d1-20261203/verify_receipt.jsonl):
  * PASS requires every morning stage PASS, all five workbooks valid, public QA PASS, and no Phase B watchdog abort since
    deploy.
  * A hard failure (INITIAL_FORECAST or EXPORTS FAILED, a watchdog abort, or workbooks missing at 14:05Z) rolls back to
    0f82c51 with preflight. Anything else is recorded for review without action.
  * Both paths were dry-run tested.

## F. Outstanding prospective confirmation

All of the following are autonomous systemd timers on the Droplet, frozen (sha256 manifests), bounded, read-only on
production, never used for pricing, and decided automatically (decision.json). They need no owner supervision.

| Shadow | Candidate | Population / deadline | Terminal rule |
|---|---|---|---|
| cbb-final-t1c-shadow | T1C game totals | first 1,500 finals after 2026-12-03 12:00Z, or 2027-02-15 | CONFIRMED iff dseT UB < 0, PMF total CRPS ≤ 0, ML log loss and ATS Brier UB ≤ 0.001 |
| cbb-final-p4r-shadow | P4R player minutes | first 25,000 settled played player-games after 2026-12-04 00:00Z, or 2027-02-15 | CONFIRMED iff overall minutes crps_c UB < 0 and TOP5/ROT/BENCH/COLD crps_c and crps_u points ≤ 0 |
| cbb-s14-tr-shadow | TR (S13 protocol, pre-existing) | per its protocol | per its protocol |

| cbb-final-p4r5c-shadow | P4R5C (P4R + WU5-C FG3M factor) | first 25,000 settled played player-games after 2026-12-05 00:00Z, or 2027-02-15 | CONFIRMED iff the P4R shadow is CONFIRMED, FG3M (P4R5C − P4R) UB < 0 with p×2 ≤ 0.05 and protected points ≤ 0.005 × level, and 12-stat (P4R5C − INC) UB / protected points ≤ 0.005 × level |
| cbb-final-d1-verify (one-time) | f6f0937 natural verification | 2026-12-04 12:40Z and 14:05Z | PASS, or automatic rollback to 0f82c51 on hard failure |

A CONFIRMED decision makes a candidate eligible for a production successor; it still requires an exact-SHA owner authorization.

## Acceptance criteria (§17)

| # | Criterion | Disposition | Evidence |
|---|---|---|---|
| 1 | Mathematical correctness of the executable model | PASS (verified) | Production engine unchanged and CI-gated. B1/R_RD/PI2 invariants tested. Candidate allocations verified (Σ q d' ≤ 2.5e-14, protected rows exact) |
| 2 | Historical information integrity | PASS with disclosure | Point-in-time knowable_at filters. Protected season accessed (owner-authorized) → F2026 is development evidence only |
| 3 | Complete game and player distributions | PASS | Full joint game PMFs (1.3.0, coherence 100%). Player PMFs for 12 categories (Distributions 8,580 rows) |
| 4 | Quantified accuracy, all categories | PASS | §C.1 (12 categories + game markets) |
| 5 | Quantified market-relative performance | PASS (quantified); superiority NOT established | §C.1: market better in all game markets and significantly in PTS |
| 6 | CBBD acquisition and feature consumption | PASS | Daily sync 16:30Z; walk-forward through D-1; 2025-26 shot acquisition validated (99.55% coverage) |
| 7 | RotoWire availability and lineup consumption | PASS (availability, standard lineups); advanced lineups blocked by subscription tier (owner dependency, not a model failure) | 15:00Z acquisition auth PASS; refresh PUBLISHED |
| 8 | Complete automated daily lifecycle | PASS | §D lifecycle row. No MacBook step |
| 9 | Accurate daily workbooks and exports | PASS on 2026-12-03. D-1 lag on 2026-12-02 (2 windows) is corrected by successor f6f0937 | §D, §D.1 |
| 10 | Stable deployment or validated successor | PASS (activation verified); natural verification in progress. f6f0937 deployed under exact-SHA authorization; first natural refresh PUBLISHED, Phase B 695 s; morning check automatic | §E.1 |
| 11 | Verified rollback and recovery | PASS | 0f82c51 tree verified after the deploy; automatic rollback guard (cbb-final-d1-verify) tested in dry run on both pass and fail paths; morning-recover timer |
| 12 | Sustainable storage and resources | PASS | Disk above gate; retention timer; research cleanup §D.2 |
| 13 | No daily MacBook dependency | PASS | All timers on the Droplet |
| 14 | Explicit actionability classifications | PASS | Game and player SHADOW_ONLY; wagering disabled |
| 15 | Automatic continuation of prospective confirmation | PASS | §F timers frozen and running |
