# S14 results: remaining mathematical optimization (2026-12-02)

Directive: `S14_EXECUTION_DIRECTIVE.md` (cf30d96). Production stays `0f82c51`, rollback `ab4017e`. WU5/P5 is closed as rejected (`RESULTS_S14_P5.md`); the lockbox was not opened.

| WU | Disposition | Decisive evidence |
|---|---|---|
| WU0 TR prospective | **COLLECTING (live pre-tip shadow)** | TR had no live predictions. Collector installed; 23 early games recorded as missing |
| WU1 four-factor correction | **REJECTED (P1)** | margin 2024 UB +0.175; total 2025 UB +0.234 |
| WU2 strength/level penalty | **REJECTED (P6)** | P1 passes on totals, but the Holm-adjusted p is 0.111. P5 was never formally reached; it would also fail, since 2027 margin MSE is +0.396. See the S14-R ledger |
| WU3 component dynamics | **REJECTED (P1)** | total MSE +1.51 [+0.30, +2.70] in 2024 and +1.73 in 2025 |
| WU4 expected margin → minutes | **REJECTED (F2025 protected tier)** | BENCH_9PLUS conditional-minutes CRPS point is +0.0045 (rule ≤ 0) |
| WU6 game PMF variance/covariance (V6) | **REJECTED (gate a, 2024 and 2025)** | total CRPS UB +0.0009 in both seasons; margin CRPS 2024 UB +0.0021 |

Protocols were frozen before any computation: `PROTOCOL_S14_GAME.json` (4505f3f), `PROTOCOL_S14_WU4.json` (af1425d) and `PROTOCOL_S14_WU6.json` (fd597d8). The WU6 amendment A1 (4525864) was declared before any WU6 evaluation metric. Everything ran on the Droplet in transient units (uid cbb-originator, ≤ 1400M, one core, Nice 15, idle I/O, production paths read-only, production windows protected). The Mac did no computation.

## WU0: totals-only prospective validation (S13 TR, ν = 8, e921801)

**Authentication.** Before S14, production did not compute the challenger. The S13 protocol planned a later point-in-time reconstruction, which the directive does not accept as prospective evidence.

**Collector.** `scripts/s14_tr_shadow.py` runs under `/etc/systemd/system/cbb-s14-tr-shadow.{service,timer}`.
- **Schedule:** 12:15, 12:30, 13:45, 15:30, 16:30, 18:30, 19:45, 21:30 and 23:30 UTC, after each production forecast snapshot.
- **Isolation:** uid cbb-originator, 700M, read-only on production. It writes only `qa/s14-20261202/wu0`.
- **Method:** for each eligible slate game not yet recorded, with tip later than both now and T0 = 2026-12-02 00:55:54Z, it reproduces the production incumbent fit. It uses the earliest production snapshot's state version, training cutoff, sealed prior and rating params, and requires the production `ratings_state_id` and top-down means to match. It then computes the frozen TR fit: `s12_t.fit_robust`, sha256-pinned 6eb40c9a, ν = 8, 2 passes.
- **Record:** game identity, tip, `predicted_at`, information cutoff, state version, both ratings state ids, incumbent and TR home/away/total, model and parameter identities, and same-time GAME_TOTAL quotes per book. Rows are append-only and written only while `predicted_at` is before tip.
- **Settlement:** the final score is appended to `outcomes.jsonl` after settlement, together with closing quotes from the last capture before tip.
- **Audit:** `audit.json` classifies every 2027 DI-vs-DI game after T0 as PREDICTED_PRETIP, MISSING_NO_PRETIP_PREDICTION or PENDING. No retrospective prediction is ever written.

**Self-test** on the 12-01 production snapshots (written to `selftest.json`, never to the ledger):
- 52/52 incumbent fits reproduced exactly (ratings state id and means).
- TR − incumbent total: mean −0.13, sd 0.69.
- Market quotes were present for 52/52 games.

**Integrity so far.** 23 eligible games tipped between T0 and the collector's installation. They are recorded as MISSING_NO_PRETIP_PREDICTION and remain in the registered first-600 population. The population, acceptance rule and challenger are unchanged, and interim results are not inspected. The 19 MB S12 GSP cache is preserved until validation finishes.

## WU1: opponent-adjusted four-factor correction

**Estimator.** For each refit cutoff, a point-in-time weighted ridge fits each factor (eFG, TOV%, ORB%, FTr) as offense effect + defense effect + home effect.
- Weights are exposure × exp(−age/150), using the current and previous season, ridge 5, sum-to-zero.
- The four matchup deviations are regressed against chronological out-of-sample incumbent efficiency residuals for 2022–23 (22,352 side-games).
- The incumbent expected efficiency is an unpenalized control, so the coefficients are incremental to the ratings.
- Ridge λ = 1000 was chosen by two-fold season cross-validation.

**Coefficients** (efficiency points per unit of matchup factor deviation): eFG −9.3, TOV −24.1, ORB +11.2, FTr −4.4. Average |Δ points| per side is 0.35.

**Screen** (challenger − incumbent squared error, date-block 95% CI):

| Season | margin dse | total dse |
|---|---|---|
| 2024 | −0.212 [−0.610, +0.175] | −0.639 [−1.224, −0.102] |
| 2025 | −0.503 [−0.893, −0.113] | −0.225 [−0.698, +0.234] |
| 2026 | −0.166 [−0.512, +0.175] | −0.440 [−0.931, +0.048] |
| 2027 | −0.450 [−1.267, +0.306] | −0.673 [−1.724, +0.374] |

Every point estimate improves, but neither component has an upper bound below 0 in both 2024 and 2025. **REJECTED at P1.**

## WU2: separate strength / level regularization

**Estimator.** The incumbent ridge with the O/D penalty replaced by λ_s Σ(s − s0)² + λ_l Σ(l − l0)². League and pace terms, constraints, decay and the prior chain are unchanged.

**Reproduction.** λ_s = λ_l = 2.5 (λ_original / 2) reproduces all 15,119 incumbent walk predictions for 2021–23 exactly (max diff 0.0 points). The exact streaming solver used for estimation reproduces them to 1.4e-12.

**Estimation.** Nelder–Mead over 34 evaluations on 2022–23 margin + total SSE gives **λ_s = 2.18, λ_l = 6.10** (incumbent 2.5 / 2.5).
- Total SSE: 3,114,474 → 3,091,543.
- Margin SSE: 1,431,637 → 1,431,032.

| Season | margin dse | total dse |
|---|---|---|
| 2024 | −0.095 [−0.234, +0.043] | **−2.132 [−3.377, −0.854]** |
| 2025 | −0.175 [−0.330, −0.012] | **−1.362 [−2.714, −0.129]** |
| 2026 | −0.236 [−0.419, −0.069] | −1.813 [−3.155, −0.425] |
| 2027 live | **+0.396 [+0.087, +0.738]** | +0.153 [−3.328, +3.192] |

- **P1:** passes on totals (one-sided p = 0.0185, Bonferroni ×2 = 0.037).
- **P5 fails:** the 2027 live margin MSE point is +0.396, above the ≤ 0 rule.
- **P6 fails:** Holm across WU1–WU3 gives 3 × 0.037 = 0.111, above 0.05.

PMF scoring could not change either result, since P5 is an MSE rule on point predictions. **REJECTED.**

Protected subsets (point MSE differences, 2024 / 2025) were all within +1.0; the largest was the 2024 |spread| ≥ 12 margin at +0.20. 2027 ngp0–3 margin was +0.37. Closing market (2024/2025): challenger − close MSE was margin +5.8 / +8.9 and total +6.9 / +8.3, so the market is better.

## WU3: component-specific temporal dynamics

**Estimator.** A dynamic ridge, solved exactly as a Kalman filter.
- Efficiency state is O, D, μ, h; pace state is P, π.
- Each season starts at the incumbent prior chain, with prior precision equal to the incumbent λ and the same sum-to-zero constraint.
- Daily random-walk variances are q_O, q_D and q_P.

**ML estimates** (2022–23): **q_O = 3.64e-4, q_D = 4.18e-4, q_P = 3.60e-3** (σ² = 149.4, σ²_p = 12.5). Offense and defense rates are statistically indistinguishable.

| Season | margin dse | total dse |
|---|---|---|
| 2024 | −0.077 [−0.356, +0.185] | +1.514 [+0.303, +2.702] |
| 2025 | −0.560 [−0.900, −0.225] | +1.732 [+0.575, +2.978] |
| 2026 | −0.396 [−0.755, −0.056] | +1.808 [+0.303, +3.385] |
| 2027 | +0.216 [−0.020, +0.463] | +0.651 [+0.048, +1.423] |

Rating stability (mean absolute daily change of team strength s) is 0.221 vs 0.215 for the incumbent in 2024, with similar values in other seasons. **REJECTED at P1:** totals are significantly worse.

## WU4: expected game margin and player minutes (P4)

**Estimator.** m′ = μ_RRD × exp(θ · x), where x is role tier × (expected signed margin / 10, centered |margin| / 10), using the incumbent walk's pregame margin. σ′ = σ × exp(δ · tier × centered |margin| / 10). Coefficients were cross-fit across F2025 and F2026 and passed to the B1 law; everything else is unchanged.

**F2025 coefficients** (fit on F2026):
- TOP5 |margin|: −0.031 (top-five minutes fall about 3% per extra 10 points of mismatch).
- BENCH |margin|: +0.033.
- Signed terms: |θ| < 0.006.
- Dispersion δ: TOP5 −0.013, ROTATION −0.039, BENCH 0.000.
- The F2026 fit is nearly identical.

**Checks.** CRN pre-check: R_RD reproduced exactly on F2025 and F2026 (25 games each, diff 0). Merge: participation columns unchanged (diff 0).

**F2025, P4 − R_RD:**

| Subset | crps_c | crps_u |
|---|---|---|
| overall | **−0.00606 [−0.00844, −0.00362]** | **−0.00395 [−0.00491, −0.00288]** |
| TOP5_MINUTES | −0.01698 [−0.02175, −0.01176] | −0.01475 |
| ROTATION_6_8 | −0.00074 [−0.00176, +0.00020] | −0.00055 |
| BENCH_9PLUS | **+0.00452 [+0.00203, +0.00728]** | −0.00106 |

- **Stat guards:** all 12 stat/combination upper bounds are within 0.005 × level (largest AST +0.11%).
- **Protected-tier rule fails:** BENCH_9PLUS conditional-minutes CRPS point is +0.0045, against a rule of ≤ 0.
- **Bias:** conditional-minutes bias is TOP5 +0.43 (R_RD +0.38), ROTATION +0.25 (+0.25), BENCH +0.70 (+0.72).

Both seasons were required to pass, so the F2025 failure closes WU4 under the terminal rule. The F2026 simulation was stopped and not evaluated. **REJECTED.**

## WU6: existing game PMF optimization (V6)

**Mean basis.** Incumbent means. No WU1–WU3 mean was accepted, so the residual basis is the S10 one, and the S10 refit of the sealed four-parameter law was not repeated.

**Estimator (V6).** Multiplicative increments on top of the sealed law:
- sd_m = sd_m_sealed · exp(b_m1(|pm|/10 − c1) + b_m2(posŝ − 68)/10); sd_t is analogous.
- ρ = tanh(r0 + r1 · pm/10).
- Fit by bivariate Gaussian maximum likelihood on the 2022–23 incumbent walk (11,176 games, chronological, out of sample), with c1 = 0.791.
- The PMF is the unchanged production joint (endgame/OT kernel, pushes, alternates, team totals).

**Defect fixed before evaluation (amendment A1, 4525864).** The 2022–23 games-played rule compared microsecond timestamps against nanoseconds. After the fix it reproduces the incumbent's own ngp on all 5,719 2024 games (0 mismatches), and 14.2% of 2022–23 rows have ngp ≤ 3. Only the corrected fit was evaluated; the invalid first fit was never scored.

**Coefficients** (estimate ± se):

| b_m(|pm|) | b_m(pace) | b_t(|pm|) | b_t(pace) | r0 | r1(pm) |
|---|---|---|---|---|---|
| +0.029 ± .010 | +0.050 ± .019 | −0.017 ± .010 | +0.030 ± .019 | +0.009 ± .011 | +0.006 ± .010 |

Mean NLL per game fell from 6.23929 (sealed sd, constant ρ) to 6.23735. Newton converged in 4 iterations, with max gradient 9e-11.

**Diagnostics** (reported, not gated; incumbent z² = r²/sd²):
- Margin z² ranges from 0.96 to 1.08 across seasons 2022–2027; total z² from 0.96 to 1.03.
- Margin is under-dispersed in mismatches (|pm| ≥ 12) and at high pace. This is what V6 targets.
- Totals carry a persistent positive mean bias of +0.2 to +1.5 points. That is a mean defect, not a dispersion one, and is out of WU6 scope.
- Residual margin/total correlation is about 0.0–0.06.

**Evaluation.** Production-joint PMF scoring of the incumbent and V6 on identical games, paired by game, with a date-block bootstrap (2,000 reps, seed 20261130). V6 − incumbent:

| Season | n | margin CRPS | total CRPS | ML log loss | ATS Brier @close | O/U Brier @close | cov90 margin / total (V6) |
|---|---|---|---|---|---|---|---|
| 2024 | 5,719 | +0.00007 [−0.00194, **+0.00212**] | −0.00057 [−0.00202, **+0.00086**] | −0.00042 [−0.00089, −0.00000] | −0.00019 [−0.00030, −0.00010] | −0.00001 [−0.00005, +0.00002] | 0.909 / 0.913 |
| 2025 | 5,753 | −0.00238 [−0.00440, −0.00056] | −0.00058 [−0.00204, **+0.00095**] | +0.00034 [−0.00007, +0.00071] | −0.00020 [−0.00030, −0.00011] | −0.00000 [−0.00004, +0.00003] | 0.906 / 0.916 |
| 2027 live | 1,292 | −0.00767 [−0.01474, −0.00073] | −0.00328 [−0.00772, +0.00114] | +0.00054 [−0.00018, +0.00122] | −0.00074 [−0.00096, −0.00053] | −0.00005 [−0.00015, +0.00005] | 0.904 / 0.906 |

Incumbent CRPS levels: margin 6.43 / 6.47 / 7.02, total 9.35 / 9.20 / 9.72.

**Gate:**
- **(a) fails** in both 2024 and 2025: the total CRPS UB is above 0 in both, and the 2024 margin UB is +0.0021.
- (b) ML log loss passes, (c) close Brier passes, (d) coverage passes, and (e) the 2027 points pass.

**REJECTED** under the terminal rule: no re-tuning and no alternative predictor set. The improvement is real but tiny: about 0.04% of CRPS on margin in 2025 and 2027, and a small ATS Brier gain. It is not statistically supported on totals or on 2024 margin.

**Market** (reported separately, never a gate). Closing-line calibration of the incumbent joint (logit slope): ATS 0.08 / −0.10 / −0.40 and O/U −0.00 / −0.21 / +0.29 for 2024 / 2025 / 2027. V6 does not change these meaningfully. Neither model's cover/over probability carries information beyond the close. There is no market-superiority claim.

**Compute.** Prep, diagnostics and fit took under 1 CPU-minute. Scoring 24 chunks took 278 CPU-minutes, within the amended 300. The pre-amendment 2024 incumbent attempt timed out after 34 CPU-minutes and produced no output. Total WU6 was about 313 CPU-minutes, which **exceeds the original 120 CPU-minute budget**. Amendment A1 recorded this before any metric existed.

## Integration status

No work unit passed its gate, so **there is no statistically supported enhancement to integrate and no successor SHA**. Production stays `0f82c51` (rollback `ab4017e`), and nothing was deployed or staged.

## Production health (2026-12-02)

- **Morning lifecycle on 0f82c51 completed naturally:** prep 11:18, warmup 11:23, walk-forward 11:55, forecast 12:19, exports 12:29, health 12:34Z.
- **Availability 10:00 ET (15:00Z) ended PHASE_B_WATCHDOG_ABORT** after 2,131 s, so that refresh did not publish. The 13:00 ET refresh published, though slowly at 1,652 s. This is the first watchdog abort since at least 11-26. **S14 did not cause it:**
  - No WU6 unit ran between 14:12Z and 16:00Z.
  - The WU0 collector's 15:30Z run used 3.6 CPU-seconds.

  It is reported as an open production observation and was not investigated or changed further, as that is outside S14 scope.
- **Hourly retention exited TEMPFAIL** at 07:55, 11:55, 15:55 and 16:55Z ("CBB writer lock busy > 600 s; prune-scratch skipped"). This is designed skip behavior while production holds the writer lock; later runs succeeded.
- **Failed transient units:** three of my S14 units (two detached runs and the WU6 timeout) are now reset. The listed Massey and NBA failed units belong to other projects and were not touched.

## Resources and storage

| Item | Value |
|---|---|
| S14 QA directory (Droplet) | 488 KB (WU0 ledger and audit, scripts, result JSONs). All WU1–WU6 intermediates were deleted: gwork wu1/wu2/wu3 matrices, w6 frame and score chunks, inc_hist_poss, the WU4 research venv and em/eval files |
| S12 GSP cache | 19 MB, **retained**: WU0's frozen TR code and the TR validation depend on it |
| Droplet disk free | 46.2 GB (gate 41.3 GB) |
| Peak unit memory | < 1.4 GB per unit (MemoryMax); MemAvailable stayed above the 4 GiB admission gate |
| Mac | No computation; nothing created outside the repo, nothing to remove |

**Compute:** S14 transient units used 366 CPU-minutes in total (57 units, from journald). Of that, WU6 used about 313 and WU1–WU4 together about 53; WU4 covered F2025 only. Everything ran in single-core transient units at Nice 15 with idle I/O. The WU0 collector uses 2–4 CPU-seconds per run.

**Retained by design:** the WU0 collector timer (`cbb-s14-tr-shadow.timer`), its ledger, and the GSP cache, until the registered first-600-finals population settles. After that, the timer and units are disabled and removed.

## WU0 integrity (separate)

As of 19:45Z, 4,137 eligible games are scheduled:
- 63 PREDICTED_PRETIP: the full 12-02 slate, predicted at 12:30Z from the 12:19Z INITIAL snapshot, with the incumbent reproduced exactly for all of them.
- 22 MISSING_NO_PRETIP_PREDICTION: games that tipped between T0 and the collector's installation. The count fell from 23 to 22 because one game left the eligible schedule (4,138 → 4,137).
- 4,052 PENDING.

Settlement of the 12-02 games begins with tomorrow's runs. There has been no retrospective substitution and no change to the challenger, population or stopping rule.
