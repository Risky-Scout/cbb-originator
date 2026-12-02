# S14-R Phase A: authenticated rejection ledger (WU1–WU5)

**Directive and production check.** Directive `S14_R_EXECUTION_DIRECTIVE.md` (6c76617) was received truncated at Phase D1. Production was authenticated at 2026-12-02 20:01Z:
- `current` resolves to `releases/0f82c512b682568e71f6d63411d1c81bd3501ec8`.
- `ROLLBACK_RELEASE` = `ab4017e7bbdbf432d289ad2df5004831a9932673`.
- Both release trees pass `sha256sum -c` against their manifests, and there are 0 `.pyc` files in current.
- WU6 had completed (19:53Z) before this work started.

**Method.** Every statement below was re-read from the executed code (`scripts/s14_game.py`, `s14_wu4.py`, `s14_p5.py`), the frozen protocols, and the result JSONs in `results/`. New diagnostics (`scripts/s14r_diag.py`, outputs `results/s14r_wu1_diag.json` and `s14r_wu3_diag.json`) use **2022–23 estimation seasons only**. They compute no evaluation-season challenger metric, ran in one guarded unit, and took under 1 CPU-minute after prep.

**Correction to RESULTS_S14.md.** Under `PROTOCOL_S14_GAME.json`, P2–P5 are evaluated only after P1 and P6 pass. WU2 was **formally rejected at P6**. Its 2027 margin result means P5 would also have failed, but P5 was never formally reached.

## Consolidated ledger

| WU | Formal failing gate | Nature of the failure | Classification |
|---|---|---|---|
| WU1 four-factor | P1 (no component has UB < 0 in both 2024 and 2025) | Insufficient evidence. No metric is significantly worse; all eight season × component points are negative | **IMPLEMENTATION_DEFECT**, ESTIMATION_TARGET_MISMATCH, REDUNDANT_PREDICTIVE_INFORMATION (partial), INSUFFICIENT_STATISTICAL_EVIDENCE |
| WU2 strength/level | P6 (Holm-adjusted p 0.111; P5 would also fail) | Totals significantly better (2024, 2025). Margin significantly worse on 2027 live, caused solely by λ_s | **INADEQUATE_VALIDATION_DESIGN**, AUTHENTICATED_PREDICTIVE_DETERIORATION (2027 margin, λ_s only), INSUFFICIENT_STATISTICAL_EVIDENCE (totals after multiplicity) |
| WU3 dynamics | P1 | Totals significantly worse, and the deterioration grows through the season | **IMPLEMENTATION_DEFECT** (specification: league level static), AUTHENTICATED_PREDICTIVE_DETERIORATION |
| WU4 margin → minutes | Protected-tier rule (BENCH_9PLUS crps_c point ≤ 0) | Overall significantly better; bench conditional minutes significantly worse | AUTHENTICATED_PREDICTIVE_DETERIORATION (protected tier), ESTIMATION_TARGET_MISMATCH (supported, not proven) |
| WU5 / P5 shot location | Primary (PTS and FG3M ΔCRPS UB > 0) | Significantly worse on both target stats | **ESTIMATION_TARGET_MISMATCH**, AUTHENTICATED_PREDICTIVE_DETERIORATION |

## WU1: opponent-adjusted four-factor correction

### 1–5. Data, populations and exclusions
- **Fields (provider CBBD, endpoint `games/teams` via the S12 GSP cache `games.parquet`):** per side fgm, fga, three_pm, ftm, fta, orb, drb, tov_total; home, away, neutral; final points; `knowable_at`.
- **Incumbent expectations:** S12 cache `inc_hist` (2021–23 incumbent walk, reproduced exactly by `wu2_verify`) and `inc.parquet` (2024–27).
- **Completeness:** box fields are 100% present for 2021–2027, with 0 duplicate game_ids.
- **Training:** 2022–23, 22,352 side-games (2022: 10,940; 2023: 11,412), i.e. 11,176 games.
- **Evaluation:** 2024 5,719, 2025 5,753, 2026 5,751, 2027 1,292 games. 14 of 18,529 eval games had no factor feature, from the inner join on teams without history.

### 6–7. Estimator and objective
- **Factor stage (`factor_fit`):** each cutoff fits value = league + o_team + d_opp + hca·loc by weighted ridge. The weight is exposure / mean exposure × exp(−age/150), with λ = 5 on every team effect, a soft sum-to-zero and current + previous season. Point-in-time: only games with `knowable_at < cutoff` are used, by construction.
  - Numerators and denominators: eFG = (fgm + 0.5·3pm)/fga; TOV = tov/(fga − orb + tov + 0.475·fta); ORB = orb/(orb + opp drb); FTr = fta/fga.
- **Matchup feature:** z_f = o_off + d_def + hca·loc.
- **Residual stage (`ridge_fit`):** weighted least squares of the out-of-sample incumbent efficiency residual y = 100(pts − exp)/poss on **[1, c, standardized z]**, where c = incumbent expected efficiency. Ridge λ_β = 1000 is applied to z only, chosen by 2-fold season CV.
- **Inference (`wu1_pred`):** applies only **poss·β·z/100**. The fitted intercept and control term `13.22 − 0.121·c` are dropped.

### 8–9. Parameters and identifiability
- β_std = (eFG −0.289, TOV −0.545, ORB +0.404, FTr −0.231). The closed-form ridge solve is unique.
- **Collinearity:** corr(c, z_eFG) = 0.82, corr(c, z_TOV) = −0.50; VIF c 7.9, eFG 4.6. eFG and FTr carry the wrong sign conditional on c, which shows they are partly proxying the incumbent's own error.

### C2 decomposition (new; 2-fold season CV on 2022–23)

Percentage of incumbent weighted SSE removed:

| Rule | CV wSSE reduction | Mean applied level (eff / 100) |
|---|---|---|
| Incumbent | 0 | 0 |
| **Fitted [1, c, z], z-term only applied (AS IMPLEMENTED)** | **0.05%** | 0.00 |
| [1, c] only (recalibration) | 0.69% | +0.65 / +1.20 |
| z only (fit and apply) | 0.50% | 0.00 |
| [1, z] | 0.86% | +0.75 / +1.10 |
| **[1, c, z] applied in full** | **0.90%** | +0.63 / +1.22 |

**Conclusion.** The implemented inference rule is inconsistent with the fitted model and discards about 94% of the fitted improvement (0.05% vs 0.90%).
- Most of the discarded signal is incumbent **recalibration**: a level shift of +0.93 per 100 possessions at the mean c (sd of the omitted term 1.02) and 12% slope shrinkage.
- The incremental four-factor information beyond recalibration is about 0.21 percentage points (0.90% vs 0.69%).
- On its own the factors carry 0.50%, largely shared with c.

### C1 shrinkage and persistence (new; full-season weighted least squares 2021–23)

Implied factor-specific ridge, λ = unit noise variance / between-team variance, in the same weight units as the implemented λ = 5:

| Factor | eFG | TOV | ORB | FTr |
|---|---|---|---|---|
| λ offense | 5.9–7.0 | 5.5–7.1 | 3.3–4.2 | 11.4–11.6 |
| λ defense | 6.7–7.3 | 4.5–5.5 | 6.5–8.5 | 6.4–6.7 |
| Year-over-year corr, offense | 0.64–0.66 | 0.45–0.48 | 0.61–0.63 | 0.37–0.40 |
| Year-over-year corr, defense | 0.61–0.68 | 0.58–0.60 | 0.59–0.66 | 0.62 |

The common λ = 5 is within about 2.3× of every factor-specific value. FTr offense is under-shrunk and ORB offense over-shrunk. Persistence differs by factor (0.37–0.68), so a common 150-day decay with an unweighted previous season is not tailored to roster turnover. These are moderate misspecifications; the dominant defect is the C2 inference rule.

### 10–13. Results and gate
- Margin dse, 2024 / 2025: −0.212 [−0.610, +0.175] / −0.503 [−0.893, −0.113].
- Total dse, 2024 / 2025: −0.639 [−1.224, −0.102] / −0.225 [−0.698, +0.234].
- One-sided p: margin 0.152 / 0.004, total 0.009 / 0.159.
- **P1 failed on insufficient evidence**, not deterioration. This was measured with the defective rule.

## WU2: separate strength (s) and level (l) regularization

**D1 verification (code `fit_sl` / `SLWalk`).**
- **Convention:** production predicts exp_home = μ + o_home + d_away + h·loc, so d is points allowed. s = o − d is net strength and l = o + d is the scoring level.
- **Penalty:** λ_s(s − s0)² + λ_l(l − l0)² = (λ_s + λ_l)(o² + d²) + 2(λ_l − λ_s)·o·d about the prior, which gives Q = [[λs+λl, λl−λs],[λl−λs, λs+λl]]. The code builds exactly this matrix.
- **No double penalty:** the original `lam_off` / `lam_def` are not added (`GR.fit` is called only for the team set and the pace block).
- **Reproduction:** λ_s = λ_l = 2.5 gives diag 5 and off-diagonal 0, and reproduced all 15,119 incumbent walk predictions for 2021–23 with max diff 0.0. The fast path reproduces them to 1.4e-12.
- **Prior centre:** the prior centre (o0, d0, μ0, h0) is the incumbent's sealed prior chain, with GF.prior(2027) for 2027.

**Exact separability (new, from the 34-evaluation path in `wu2_fit.json`).** Margin SSE depends only on λ_s and total SSE only on λ_l. For example, (2.5, 4.122) leaves Δsse_m at exactly 0.0, and (4.122, 2.5) leaves Δsse_t at exactly 0.0. This holds because margin is a function of (s, h) and total of (l, μ) under equal side weights and the separate sum-to-zero constraints. So the joint Nelder–Mead found two independent 1-D optima:
- λ_s = 2.18: in-sample margin SSE −604 of 1,431,637 (**−0.04%**).
- λ_l = 6.10: in-sample total SSE −22,932 of 3,114,474 (**−0.74%**).

**Results.**
- Total dse: 2024 −2.132 [−3.377, −0.854], 2025 −1.362 [−2.714, −0.129], 2026 −1.813 [−3.155, −0.425]. Significantly better in every evaluated season. The gain is largest early in the season (2024 Nov–Dec −3.76).
- Margin dse: 2024 −0.095, 2025 −0.175, 2026 −0.236. **2027 live +0.396 [+0.087, +0.738]**: significantly worse, and attributable **solely** to λ_s moving from 2.5 to 2.18 because of separability.

**Gates.**
- P1 passed on totals (primary p = max(0.000, 0.0185), Bonferroni ×2 = 0.037).
- **P6 failed:** Holm across WU1–WU3 multiplied the only eligible p by 3, giving 0.111.

**Classification evidence.**
- *INADEQUATE_VALIDATION_DESIGN:* the protocol tied two separable parameters into one accept/reject decision. A parameter with negligible in-sample value (λ_s, −0.04%) vetoed a parameter with significant out-of-sample value (λ_l). It also applied Bonferroni ×2 and Holm ×3 together, although only one WU was P1-eligible.
- *AUTHENTICATED_PREDICTIVE_DETERIORATION:* the 2027 margin effect of λ_s.
- *INSUFFICIENT_STATISTICAL_EVIDENCE:* totals after the stacked multiplicity correction.
- **The level-regularization hypothesis (λ_l) has not been refuted.**

## WU3: component-specific temporal dynamics (Kalman dynamic ridge)

**Implementation (`kf_season`).**
- **State:** (o, d, μ, h) for efficiency and (pace, π) for pace.
- **Initial covariance:** the incumbent prior precision (λ_off = λ_def = 5, league 10, soft sum-to-zero 1e3/n).
- **Observation variance:** 70/poss, in σ² units, which matches the incumbent weights.
- **Likelihood:** σ² is concentrated out, which is valid because every variance term scales with σ².
- **Process noise:** **q = 0 for μ, h and π** (`qv[2n:] = 0`, `qpv[n] = 0`).
- **ML estimates:** q_O = 3.64e-4, q_D = 4.18e-4, q_P = 3.60e-3. Nelder–Mead improved the log-likelihood from −57984.4 to −57962.8. Offense and defense rates are indistinguishable.

**Frozen league level (new, 2022–23 estimation seasons, `s14r_wu3_diag.json`).** Monthly total bias (actual − predicted):

| Month | 2022 WU3 | 2022 inc | 2023 WU3 | 2023 inc | Δ total MSE 2022 / 2023 |
|---|---|---|---|---|---|
| Nov | +0.47 | +0.46 | +0.23 | +0.18 | +0.29 / +0.54 |
| Dec | +0.54 | +0.34 | +1.02 | +0.77 | +1.93 / +1.67 |
| Jan | +1.97 | +1.49 | +2.41 | +1.80 | +2.52 / +2.00 |
| Feb | +2.75 | +1.93 | +3.95 | +3.13 | +5.46 / +6.59 |
| Mar | +0.60 | −0.21 | +1.89 | +1.17 | +3.24 / +1.81 |

The WU3 total bias exceeds the incumbent's in every month, and the gap grows through the season, as a static μ/π predicts. The incumbent forgets slowly through 150-day data decay; WU3 freezes the league level once data accumulates.
- Margin is unaffected: Δ margin MSE +0.07 / −0.05 on 2022 / 2023.
- Evaluation pattern: totals +0.95 early and +1.85 / +2.20 / +2.56 late in 2024 / 2025 / 2026.

**Classification.**
- **IMPLEMENTATION_DEFECT** at specification level: the league scoring level and pace have no dynamics.
- AUTHENTICATED_PREDICTIVE_DETERIORATION on totals.
- The component-dynamics hypothesis for team ratings is **not refuted**. On margin, 2025 −0.560 [−0.900, −0.225] and 2026 −0.396 [−0.755, −0.056] are significantly better, while 2024 −0.077 and 2027 +0.216 are inconclusive.

**Incidental incumbent finding.** The incumbent itself under-predicts totals in 2022–23, by up to +3.1 in February, and in 2024–2027 by about +1.0 (2024), mixed (2025), about 0 (2026) and **+0.97 in 2027 November**, where the close is unbiased (−0.07; close − incumbent = +1.18). A league scoring-level lag is a candidate mechanism for part of the totals gap to the market. This is a diagnostic, not a gate.

## WU4: expected game margin → conditional minutes (P4)

**Data.**
- em comes from the incumbent walk (S12 cache `inc.parquet`, CBBD-derived).
- Harness rows come from S12 `rows12_F2025/F2026` (CBBD box score history, RotoWire-confirmed absences inside R_RD).
- F2025: 5,758 games, 257,828 player rows, 112,897 played; estimation on F2026 rows (112,334 played).

**Estimator.**
- θ by Poisson quasi-likelihood on played minutes, with offset log μ_RRD and L2 1e-3.
- δ by Gaussian likelihood of realized minutes.
- Both enter B1 through `b1_params(μ′, σ′)`.
- L-BFGS-B converged for both (location deviance gain 0.0047, dispersion NLL gain 0.00023).

**Results (F2025 vs R_RD).**

| Subset | Rows | crps_c |
|---|---|---|
| Overall | | **−0.00606 [−0.00844, −0.00362]** |
| TOP5 | 48,794 played | −0.01698 |
| ROTATION | | −0.00074 [−0.00176, +0.00020] |
| BENCH_9PLUS | 36,415 played | **+0.00452 [+0.00203, +0.00728]** |
| COLD_NO_HISTORY (not a gated tier) | 363 played | **+0.0709 [+0.0359, +0.1092]** |

- Overall crps_u: −0.00395 [−0.00491, −0.00288].
- BENCH_9PLUS crps_u: −0.00106 (better unconditionally).
- Stat guards passed, but AST (+0.00056), FG3M, STL, RA and STOCKS are significantly worse within the 0.5% tolerance.

**Classification.**
- AUTHENTICATED_PREDICTIVE_DETERIORATION in a protected tier.
- ESTIMATION_TARGET_MISMATCH is *supported but not proven*: bench conditional-minutes bias **improved** (0.70 vs 0.72) while CRPS worsened, which means the mean-only Poisson fit with a Gaussian dispersion fit (δ_BENCH = 0.0005) does not target the B1 conditional distribution scored by CRPS. The large cold-player deterioration also suggests the tier assignment is unreliable for players without history.
- F2026 was never evaluated under the terminal rule, so the evidence is single-season.

## WU5 (P5): shot-location PTS / FG3M rates

**Data and estimator.**
- Research store CBBD play-by-play `fact.shots`, 2022–25, 472,848 player-games; the lockbox was not opened by P5. Five zones, beta-binomial shrinkage k_z by method of moments, exponent ω.
- **ω was estimated against a raw-rate proxy (2023–24), not against the native engine** (disclosed in the protocol): ω_PTS = 0.825, ω_FG3M = 0.817.

**Results (F2025, 112,897 played rows).** PTS +0.00542 [+0.00389, +0.00703], FG3M +0.00089 [+0.00050, +0.00126]. Both are significantly worse.

**Diagnostic.** Realized / native by factor quintile is monotone (PTS 0.948 → 1.035, FG3M 0.953 → 1.133), so the zone signal is real and points the right way. The native-consistent exponent is about 0.5. The proxy-calibrated ω over-corrects an engine that already regresses shooting.

**Classification.** **ESTIMATION_TARGET_MISMATCH** plus AUTHENTICATED_PREDICTIVE_DETERIORATION of the implemented estimator. The hypothesis is **not refuted**. A correct calibration needs native out-of-sample predictions on a non-evaluation season with shot rows, which means F2026 play-by-play. That requires the lockbox opening protocol and owner approval.

## Phase B (partial): data-source utilization

- **Production CBBD allowlist** (`cbb_platform/prod/cbbd_acquire.py` at 0f82c51): games, games/teams, games/players, substitutions/game, teams/roster, recruiting/players, recruiting/portal.
  - **Not acquired in production:** `plays/game` (play-by-play, shot coordinates, shooter, assisted flag) and `lineups/game` (on-court units). The research adapter knows both endpoints.
- **Game model (WU1–WU3, WU6) consumes:** team box totals, schedule and neutral flag, final score, `knowable_at`.
  - **Not consumed:** play-by-play, shot location, lineups, substitutions, RotoWire availability. Availability enters only the player path (R_RD and S11 confirmed absences).
- **Game cache integrity (2021–2027):** box fields 100% present, 0 duplicate games. Neutral share 12–13% per season (20% in early-season 2027). Overtime: 1,960 OT games, with `poss_game / poss` up to 1.125 used consistently as the efficiency denominator.
- **Not yet audited (pending the remaining directive text and owner approval where noted):**
  - Historical shot, play-by-play and lineup coverage per season. This lives in the canonical research store `data/lockbox_2025_26/canonical/cbb.duckdb`, and reading it was **blocked by the permission system as a lockbox access**; it needs owner approval.
  - Archived historical RotoWire pregame availability versus retrospective inference.

## Open corrective candidates (not yet run; await the remaining directive text)

1. **WU1-C:** the consistent full rule [1, c, z], with factor-specific shrinkage from C1. Recalibration and four-factor effects should be reported separately so four-factor value is not credited for recalibration.
2. **WU2-L:** λ_l = 6.10 with λ_s = 2.5 (incumbent). Margin predictions would then be identical to the incumbent exactly. This is post hoc with respect to 2027 margin, so it needs validation that is untouched or prospective.
3. **WU3-C:** the same filter with process noise on μ (and π).
4. **League scoring-level calibration** (incumbent total bias), shared by 1 and 3.
5. **WU5-C:** native-calibrated ω. Requires owner approval for F2026 play-by-play (lockbox protocol).
6. **WU4-C:** a distribution-targeted bench and cold-player specification.
