# S11: tested versus never-tested enhancements, and the CBBD lineup-data audit (2026-11-30)

Sources: GSP `a89e30c` (protocol `23339c9`), ROOT_CAUSE_PROTOCOL (2026-11-26), DEFECT_PROTOCOL (2026-11-25), PHASE4 (11-22/24), S10 README, Stage 09.
Counts come from the read-only canonical store `data/canonical` (CBBD lineage).

## 1. GSP a89e30c: what was evaluated

All challengers were scored against incumbent cbb-game-model-1.3.0, with estimation on 2016–23 and gates on 2024, 2025 and 2027 live.
Every gate is pre-registered:

- **P1:** 95% upper bound below 0 for the target component's margin/total MSE in both 2024 and 2025, and the other component's upper bound ≤ +0.5.
- **P2:** ML log loss upper bound ≤ +0.001.
- **P3:** CRPS ≤ 0, and 90% coverage within 0.87–0.93.
- **P4:** protected subsets ≤ +1.0.
- **P5:** 2027 live ≤ 0.
- **P6:** Holm-adjusted p below 0.05.

| ID | Specification | Result vs incumbent (Δ MSE, <0 better) | Disposition |
|---|---|---|---|
| DSS1 | Three independent Kalman random walks on margin strength m, scoring level l and pace p. Each has an innovation q, an observation variance r per 70 possessions, preseason variance v0 and carryover ρ. The predictive variance is propagated into the joint PMF. Calibration k_m, k_t, c_ml is fitted on 2016–23. Fitted values: q_m 0.105, q_l 0.012, q_p 0.0006 per day; ρ_m 0.82, ρ_l 0.58. | seM +0.57 / +0.06; seT +0.45 / +2.05 | Rejected: P1–P4 |
| DSS1R | DSS1 with a Student-t observation likelihood (ν_m 19.7, ν_l 40.8). | seT −1.80 [−3.69, −0.02] in 2024, −0.13 in 2025; seM +0.40 / +0.08 | Rejected: P1 (2025, and margin upper bound +1.67). The mechanism is real: total MSE improves on DSS1 by −2.2 in 3 seasons. |
| DSS1E | Point-in-time rest, min(rest, 4) and back-to-back terms, regressed on the DSS1 residual. Travel is excluded because venues have no coordinates. | |Δ| ≤ 0.19 vs DSS1 | Rejected: not material |
| DSS1D | Four-factor matchup products (eFG×eFG and TOV×TOV kept). | not material | Rejected |
| DSS1AV | Availability deviations from the reference rotation, using oracle box presence in history and the live INITIAL p_play in 2027. | Oracle: −0.53 / −0.71 / −0.68 margin MSE vs DSS1. Live 2027: +0.44 [−0.23, +1.52] | SHADOW candidate. Untestable live, because RotoWire is about 99.9% NO_REPORT at INITIAL. |
| DSS1ALL | E + D + AV. | seM +0.04 / −0.82 | Rejected: P1 |
| DSS1G | Pace–efficiency covariance shift. This is post-registration amendment A1. | worsens totals (+0.11 to +0.14) | Rejected |
| Market | | The close beats every model: +6 to +9 margin MSE (2024/25) and +14 (2027); the 07:00 ET line beats every model by +7 to +8. Encompassing b_model ≈ 0. | Market superiority not established |

Disclosure D1: all fits stopped at maxfev 120 (`converged: false`).

## 2. Earlier tested player and team enhancements (not "never tested")

**Promoted (live):**
- A2 rates (AST, FG3M, STL, REB)
- P2 PTS compound
- T1 TOV trend
- DV1 returning development
- OT1 + OC2 opponent/own-team stat context
- PI2, PS2
- TP1P team prior
- B1 minutes law and M1_RAW
- D5 dispersion

**Rejected:**
- P1, M1, R1 (Phase 4)
- OC1
- RD1, and RD2 (retrospective, on live power)
- Stage 09 B3 and B4_shock
- S10 Gate 4
- GSP set (section 1)

**GTD −0.86:** SHADOW only.

## 3. Required enhancements that were NEVER tested

None of these may be classified as rejected.

| ID | Enhancement | CBBD data | Status |
|---|---|---|---|
| T1 | Robust (Student-t) level update inside the incumbent rating | team games | Hypothesis declared by GSP, never executed |
| T2 | Bottom-up in-season team strength from player on-court impact (regularized plus-minus over on-floor play-by-play) | plays.on_floor 2024 (85% complete) and 2025 (97%) | Never tested |
| T3 | Shot-location-adjusted efficiency (expected points per shot) | shots, 13.6M rows with location | Never tested |
| T4 | Team-specific home-court advantage (hierarchical shrinkage) | team games | Never tested (league HCA only) |
| T5 | Live availability-adjusted team strength from later-window RotoWire | live windows only | Tested only at INITIAL and with oracle history; needs data, not rejected |
| P1 | Starting-role conditioning: minutes and stats given that the player starts tonight, relative to the reference rotation | player_games.starter, every season 2005–2025, stable from 2014 | Never tested |
| P2 | On-court usage redistribution: usage share with or without specific teammates on the floor | plays.on_floor 2024–25 | Never tested (RD1/RD2 used box-level multipliers) |
| P3 | Prospective RD2 (declared 2026-11-26: SHADOW, at least 100 absent-regular team-games) | live | **Declared but never implemented in production: no evidence is accumulating** |
| P4 | Game-script minutes (starter minutes conditional on expected margin) | player_games, spreads | Never tested |
| P5 | Shot-location-based FG3M and PTS rates | shots | Never tested |

## 4. Can CBBD history support point-in-time starting-role, replacement-minute and usage effects?

Coverage (rows per season):

| Data | Coverage |
|---|---|
| `player_games.starter` | Every season 2005–2025; start rate ≈ 0.49 from 2014 on, lower before |
| `substitutions` | 2024: 415k; 2025: 441k (2013: 2k only) |
| `lineup_stats` | 2024–25 only |
| `plays.on_floor` (10 players present) | 2024: 85%; 2025: 97%; 0% before 2024 |
| `lineup_stints` | Empty |
| 2025-26 season | In the lockbox: opening it requires human approval |

**Starting-role effect: yes.**
1. Estimate the incremental effect of a realized start, relative to the player's own pre-game start rate and B1 role, on 11 seasons of point-in-time box scores (2014–2025). This is the effect under a perfect lineup signal.
2. The live RotoWire projected lineup enters through a reliability layer. Define reliability as P(starts | RotoWire PROJECTED_DEPTH_CHART, coverage, promotion). Measure it prospectively by joining each pre-tip lineup observation to the CBBD box `starter` flag after the game. This needs no RotoWire archive; the data accrues from 2026-11-30.
3. The live effect is β × (posterior start probability − baseline start probability).

**Replacement minutes: yes, at box level.**
- Absences (a regular player with no row or 0 minutes) are identifiable for 2005–2025. The r6 box truth already measured them: one regular out gives teammates ×1.12 minutes and about 74% of the lost minutes are absorbed.
- Estimation must be centred on the reference rotation and fitted out of sample by season. RD1 failed because a mean multiplier on low-minute PTS PMFs over-scaled; a redesign has to act on minutes and P(meaningful minutes), not on stat means.

**Usage effects: partially.**
- On-court with/without usage needs `plays.on_floor`, which exists only for 2024–25. That is one training season and one test season (plus 2025-26 if the lockbox is opened).
- Box-level usage proxies (FGA + 0.44·FTA + TOV share) exist for every season, but they confound minutes and usage.

**Limits:**
- The current season's pre-tip starters are unknown in CBBD. Only RotoWire supplies them, so every live effect is scaled by the measured RotoWire reliability.
- The substitution and on-floor tables are too short for a confirmation season beyond 2025 unless the lockbox is opened.
