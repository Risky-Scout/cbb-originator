# CBB Originator — Final Production Readiness (Final Completion Mandate §18)

Status: DRAFT 2026-12-03 (sections marked PENDING are filled when the running computations finish).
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
| Is the production model operational? | Yes. Release 0f82c51 (live since 2026-12-02 01:07Z; rollback ab4017e) produced every scheduled forecast; 2 of 4 availability refreshes on 2026-12-02 published forecasts but their exports were cut by the Phase B watchdog (defect D-1, §D). |
| Is the daily lifecycle fully autonomous? | Yes on the Droplet (settlement, state, walk-forward refit, morning forecast, 4 availability refreshes, 10-min quote wakes, exports, retention, health). No MacBook step. D-1 can delay a window's workbooks on large slates until the next export. |
| Has the model been mathematically improved? | In development, yes; in production, not yet. P4R (constrained game-script minutes allocation) passed its registered gate on F2026; T1C (totals) passed its development gate. Both require prospective confirmation before pricing (frozen shadows running / to be frozen). PENDING: P4R5C combination. |
| Is market superiority established? | No, in no category. Closing markets beat the game model on totals and margin in every season (T1C narrows but does not close the gap); same-line player prop Brier is statistically indistinguishable from the market (model − market +0.0020 [−0.0152, +0.0192], 356 lines). |
| Is the model validated for actionable use? | No. Actionability stays fail-closed (SHADOW_ONLY, wagering disabled). |
| Genuine remaining dependencies | Prospective confirmation of T1C (≤ 2027-02-15) and of the player candidate (≤ 2027-02-15); owner exact-SHA authorization for the D-1 successor; owner decision on 2026-27 shot acquisition (WU5-C FG3M shadow). |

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
| P4R5C (P4R + WU5-C FG3M component) | P4R amendment A1 (1bd0a71) | PENDING | — |
| WU6 | S14-FINAL | REJECTED (earlier) | — |
| D-1 (availability Phase B watchdog) | bounded corrective pass | successor PENDING | §D, §E |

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
* Production integration: PENDING (frozen player shadow per protocol: first 25,000 settled played player-games after T0 or
  2027-02-15; never used for pricing until CONFIRMED).

### B.4 WU5-C — shot-range conversion

* Data: 2025-26 CBBD shooting plays (owner-authorized compact acquisition; 258 calls; 99.55% of DI games, FGA exact 99.44%).
* Fit (F2025): k RIM 53.3, JUMPER 155.8, THREE 359.9, FT 23.7; ω_PTS 0.2865, ω_FG3M 0.2686.
* F2026 gate (P5C − R_RD): FG3M −0.00018 [−0.00032, −0.00003], Holm 0.008, guards pass → PASS;
  PTS −0.00040 [−0.00103, +0.00030], p 0.10 → FAIL. Other stats exactly unchanged.
  Note: BENCH FG3M +0.00021 [0.00004, 0.00039] (within the 0.005×level guard).
* Production: requires 2026-27 shooting-play acquisition, which the owner authorization does not cover → owner decision (§F).

## C. Complete performance scorecard — PENDING

## D. Production health — PENDING (partial)

### D-1 availability Phase B watchdog (authenticated operational defect)
* 2026-12-02 15:00Z and 21:00Z refreshes: forecasts completed and persisted (62 / 61 games, snapshot index appended),
  exports cut at the 1,800 s watchdog (PHASE_B_WATCHDOG_ABORT). Availability changes therefore reached the forecast
  snapshots; that window's workbooks lagged until the next export.
* Not caused by research units (none active 14:12–16:00Z or 20:16–21:35Z).
* Export step grows with the season: 141–217 s (11-25/26) → 361–378 s (12-02), ≈ +25 s/day — an unbounded cumulative
  rebuild; the PMF-evidence step costs 92–153 s on ~61-game slates (per-PMF DataFrame construction).

## E. Final deployment handoff — PENDING

## F. Outstanding prospective confirmation — PENDING
