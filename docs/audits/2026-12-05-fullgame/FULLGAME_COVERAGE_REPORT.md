# CBB Originator: full-game team strength, starter reports and player coverage (FT-0)

**Date:** 2026-12-05.
**Branch:** `research/s14-20261202`, starting from 96ba727.
**Protocol:** `PROTOCOL_FT0.json`, committed 69f75a1 at 09:2xZ. It was frozen before any outcome slice by turnover, prior strength, transfer change or games played was opened.
**Write scope:** production, immutable forecasts, lockboxes, other models, website files and permissions were read only. Nothing was deployed or published.

## Decisions

| Component | Disposition | Evidence | Denominator |
|---|---|---|---|
| **Full-game margins (team strength, turnover)** | **Retain incumbent.** The registered result is inconclusive, so no challenger was fitted, and the shot-conversion alternative did not open. | Primary slope of residual on turnover × prior strength: F2024 −0.62 [−1.98, +0.41] (−0.53 points per SD); F2025 −0.04 [−0.31, +0.58]; signs disagree across 2027 populations | 1,539 + 1,537 games in the primary population (out of 5,690 + 5,695 eligible); 2027: 981 replay and 602 production |
| **Player starters** | **Insufficient evidence; stop.** Production makes no starter prediction (missing field `p_start`). Lineup-card coverage is 48 team-games. | RotoWire projected slots 201 / 220 correct (0.914; one-sided 95% Wilson lower bound 0.877) | 1,966 team-games with five box-score starters; 48 with a lineup card |
| **Missing-player coverage** | **Accounted for. No deterministic QA fix: the dominant cause is deliberate policy.** | 512 / 568 rows: pre-tip suppression `NO_FROZEN_MEMBERSHIP_EVIDENCE`; 417 of them on the season-opening days (≤ 11-11). Audit join error: 11 rows | 568 rows, 8,899 minutes (2.18%), 176 games, 551 players |

**Next owner action: none is due now.**
- The four frozen collectors decide automatically under their registered protocols (deadline 2027-02-15).
- The newcomer-membership policy (§3.3) is a pre-season architect decision for 2027-28, not an action for this season.
- Any production deployment still needs separate exact-SHA authorization.

## 1. Baseline verified on the Droplet (2026-12-05 08:43Z)

**Release, prior and resources**

| Item | Verified value |
|---|---|
| Live release | `f6f0937397f3eeaeaa3f59bdcb71d91c10eb3a58`; rollback `0f82c512b682568e71f6d63411d1c81bd3501ec8`; only these two trees present |
| Game model | `cbb-game-model-1.3.0`; `game_model.json` sha256 eb3ef04aeb30… is identical locally and live; params_sha256 ba8cc783eb33 |
| Rating parameters | tau_days 150, lam_off / lam_def 5, lam_pace 2, rho_carry 1.0, lam_league 10, carry_level / carry_pace 0.6 |
| 2027 prior | `ratings_prior_2027_tp1p.parquet`, sha256 e2c7494ad879…, state TR-e2c7494ad87941ff; 368 teams: 364 TP1P, 4 carryover fallback |
| Resources | 37.2 GiB free (heavy-job floor 38.5); MemAvailable 6.4 GiB. All units ran at 1 core, MemoryMax 1400M, no swap, outside production windows |

**Margin RMSE, current specification reported separately.** The earlier 12.22 vs 11.78 pooled several releases. Real production forecasts, one canonical pre-tip forecast per game:

| Production population | Games | Model RMSE | Same-time market RMSE (matched) | Close RMSE (matched) |
|---|---:|---:|---:|---:|
| `1.0.0`: pre-TP1P prior, 11-19 to 11-26 | 318 | 12.87 | 12.22 (model 12.76 on the 194 matched) | 12.32 (254) |
| `1.2.0`: TP1P prior, 11-26 to 11-30 | 154 | 12.28 | 11.72 | 11.68 |
| `1.3.0`: from 11-30 21:03Z | 165 | 11.19 | 11.21 | 11.10 |
| **Current specification** (forecasts after 0f82c51 went live, 12-02 01:07Z; 0f82c51 / f6f0937), 12-02 to 12-04 | **103** | **11.06** | **11.15** | **11.12** |
| All production, 11-19 to 12-04 | 637 settled (634 scored) | 12.32 | 11.76 (model 12.13 on the 510 matched) | — |

- **Current specification, squared-error difference vs the same-time market:** −1.83 [−4.23, +3.67].
  - That interval uses day blocks. With week blocks it is degenerate, because the 3 dates fall in one ISO week.
  - Three slates is not evidence either way.
- **Coverage gap:** 45 settled D-I-vs-D-I games with tips from 11-21 to 11-29 have no production game forecast (51 including unsettled). The game model only began serving at 11-19 15:01Z, so the 1,032 games settled before that have no production forecast.
- They are scored only through the replay (R2027).

## 2. Full-game margins

### 2.1 Serving-path trace

**How the prior is built**
- `r9_team_prior.py` → `r12_tp1p.py` (CBBD API value term) → `r14_seal_tp1p.py`.
- The sealed file sets each team's margin strength `off − def` to the TP1P prediction and keeps the scoring level and pace from GC3.
- `GR.fit` shrinks team terms toward that prior with ridge weight lam = 5 on exponentially decayed games (tau 150 d). That weight is the strength precision, i.e. the update rate.
- TP1P inputs: returning, lost and transferred-in value; transfer competition change; recruit class; GC3 strength; and the interaction x0 × (RET − 0.5).

**Which teams received TP1P**
- 364 of 368 prior teams.
- The 4 carryover fallbacks are St. Francis (PA), Hartford, St. Francis Brooklyn and one team with no display name.
  - None is in the 2026-27 CBBD roster feed, so TP1P has no feature row for them.
  - None appears in any missing or forecast game.
- **Reproduction:** the TP1P feature intermediate had been pruned, so I rebuilt the panel with `scripts/ft_features.py`. It uses the lockbox, Starter Pack and the 2026-11-08 CBBD roster pull; the 11-12 pull used by the seal no longer exists.
  - Rebuilt tp1 vs sealed TP1P strength: r = 0.999 over 364 teams.
  - Rebuilt x0 equals the GC3 carry exactly.
- **2026-27 inputs are outside the training range.** Mean RET is 0.26 vs 0.46 (2024) and 0.40 (2025) for D-I teams. Recorded as a limitation; it is not by itself an error with a direction.

**Folds and versions**

| Fold | What it is | Label |
|---|---|---|
| F2024, F2025 | `g1_TP1P_walk.parquet`: replays of the intended specification. TP1P injected into the canonical prior chain, production rating parameters, refit at the daily cutoff | Previously examined in aggregate, so development / evaluation folds |
| R2027 | Same file, 2026-27 through 11-24 (replay) | Development |
| P2027 | Real production forecasts, split by version | Development |

- Historical rosters come from lockbox `core.rosters`. They may include mid-season additions and are not independently verified as known before the season.
- Season-end strength is used only as the prior season's input (x0) and as a training label.

### 2.2 Primary contrast (registered)

**Definition:** z = (x0 − season mean) / 10 × (1 − RET). Per game, dz = z_home − z_away.
- Estimand: slope b of (actual − predicted margin) on dz.
- One game = one observation; games with at most 7 games completed before tip.
- Expected sign: negative (excess carryover).
- Practical threshold: |b| × SD(dz) ≥ 1.0 point.
- Interval: B = 2000, ISO-week date blocks.

| Population | Games (teams, dates, blocks) | b [95% CI] | Points per SD [CI] | Leave-one-team / leave-one-week max change | Bias / MAE / RMSE |
|---|---|---|---|---|---|
| **F2024 (development)** | 1,539 (361, 47, 7) | −0.619 [−1.975, +0.414] | −0.53 [−1.68, +0.35] | 0.14 / 0.52 | −0.10 / 9.20 / 11.75 |
| **F2025 (evaluation)** | 1,537 (362, 51, 9) | −0.040 [−0.306, +0.577] | −0.04 [−0.30, +0.56] | 0.14 / 0.13 | +0.19 / 9.62 / 12.19 |
| R2027 replay | 981 (364, 24, 5) | +0.402 [−0.292, +1.090] | +0.49 | 0.14 / 0.49 | −0.23 / 10.00 / 12.54 |
| P2027 production, all | 602 (363, 16, 3) | −0.462 [−1.184, +0.724] | −0.51 | 0.27 / 0.44 | −0.19 / 9.91 / 12.32 |
| P2027, TP1P served (1.2.0 / 1.3.0) | 285 (351, 9, 2) | +0.291 [−0.307, +0.724] | +0.32 | 0.36 / 0.60 | −0.60 / 9.33 / 11.67 |

- **Rule outcome: INCONCLUSIVE.**
  - Neither fold's interval excludes zero, and neither point effect reaches 1 point per SD.
  - "Adequately negative" also fails: the F2024 interval reaches −1.68 points per SD, outside ±1.0.
  - The TP1P-served production point estimate has the opposite sign to the expectation.
  - So no challenger qualifies, and the shot-conversion alternative stays closed (§3 of the directive).
- **Unregistered sensitivity, day blocks** (`results/ft_diag_dayblock_sensitivity.json`): F2024 −0.53 [−1.46, +0.34] points per SD; F2025 −0.04 [−0.54, +0.52]. The outcome is unchanged.

### 2.3 Update rate (slope by games completed before tip)

| Games completed | F2024 b (points per SD) | F2025 | R2027 | P2027 |
|---|---|---|---|---|
| 0–3 | −0.10 (−0.08), n 783 | −0.09 (−0.08), n 799 | +0.51 (+0.61), n 787 | **−3.95 (−3.70), n 74; all pre-TP1P `1.0.0`** |
| 4–7 | −1.20 (−0.99), n 756 | +0.10 (+0.09), n 738 | +0.11, n 194 | −0.15, n 528 |
| 8–14 | −0.37 (−0.29), n 1,250 | −0.10, n 1,236 | — | n 32 |
| 15+ | +0.13 (+0.09), n 2,901 | −0.48 (−0.37) [−0.85, −0.01], n 2,922 | — | — |

- The slopes show no monotone decay and no persistent same-sign effect, so neither a prior-value error nor a strength-precision (lam / tau) error is exposed.
- The one large effect is production's first 74 games under the pre-TP1P prior (`1.0.0`, carryover with no roster information). That is the over-carry TP1P was introduced to remove; the TP1P replay of those weeks shows no such slope (+0.51).
- **Supporting breakdowns** are in `results/ft_diag.json`: conference / nonconference, venue, terciles of turnover difference, of dz and of transfer competition change, absolute-turnover RMSE.

### 2.4 Model vs market, separated from realized loss

| Population | Matched games | Model RMSE / market RMSE | ΔSE vs market [CI] | (market − model) slope on dz [CI] |
|---|---|---|---|---|
| F2024 (stored close) | 5,271 | 11.34 / 11.18 | +3.59 [+2.03, +5.29] | −0.39 [−0.60, −0.19] |
| F2025 (stored close) | 5,373 | 11.36 / 11.14 | +4.94 [+3.19, +6.55] | +0.13 [−0.02, +0.28] |
| R2027 (stored close) | 976 | 12.55 / 11.95 | +14.8 [+11.3, +19.1] | +0.58 [+0.23, +0.83] |
| P2027 (same-time no-vig, primary) | 510 | 12.13 / 11.76 | +8.86 [−0.46, +13.29] | −0.16 [−0.52, +0.36] |
| P2027, TP1P served | 317 | 11.73 / 11.46 | +6.23 [−0.46, +13.39] | +0.09 [−0.17, +0.28] |

- **The market's disagreement along dz is not repeatable.** It goes the over-carry way in 2024, is null in 2025, goes the opposite way in the 2027 replay, and is null in production.
- The market remains superior in RMSE, but not in a turnover direction the model can correct.
- Historical folds have no same-time quote, so their benchmark is the stored close (secondary, as registered).

## 3. Player questions

### 3.1 Starter reports (`results/ft_player.json` §B)

**What the incumbent predicts**
- Production does not forecast starting, either unconditionally or conditional on playing.
- The JM1 engine outputs p_play and minutes. `role_l5_minutes_rank` is a deterministic rank, not a probability.
- A starter probability exists only in research code: `prod/rotation_s9.py` `p_start`, and S12 P1's `pi0`. Neither is computed or logged in production.
- **Missing field:** an incumbent starter probability at each forecast opportunity. It is missing on every 2026-27 date, and existing logging will not supply it.

**Sources** (last pre-tip forecast snapshot per settled game; the label is the CBBD box-score starter flag, joined after the game; team-games with exactly five box-score starters)

| Source | Coverage | Result |
|---|---|---|
| RotoWire lineup card | 48 of 1,966 team-games (2.4%), only 11-30 to 12-04 (since S11); 44 with a complete five | Projected slots correct: 201 / 220 (r̂ 0.914, one-sided 95% Wilson lower bound 0.877); exact five in 64% of team-games. On the same 1,021 rows, precision / recall 0.912 / 0.867 vs 0.777 / 0.771 for the top-5-rank proxy. Where they disagree, the card was right in 85 of 114 cases. Injury list: 46 rows, 0 started. Silent (not on the card) but started: 32 |
| Lead time (tip minus card time) | — | 1–3 h: 164 / 178 correct; 3–6 h: 44 / 50 |
| No-report baseline (top-5-rank proxy, uncovered team-games) | 44,438 rows | Precision / recall 0.718 / 0.730 |
| RotoWire news | Statuses only (OUT 240, GTD 251, LONG_TERM_OUT 118, …) | No starter field |
| Advanced lineups | Not entitled (DFS tier) | The 226 non-null `rw_adv_*` rows are season stats, not starter reports |

**Decision:** a starter-calibration fit is not authorized.
- There is no exact or reproducible incumbent starter prediction.
- Point-in-time source coverage is 48 team-games, far below the S12 P1 monitor's registered minimum of 200 team-games.
- At r = 0.90 the registered P1 already failed in S12, so even the current r̂ of 0.914 is near its rejection point.
- The registered `lineup_reliability_s12` monitor keeps accumulating. **The starter branch stops here.**

### 3.2 Unmatched played player-games

**Reproduction.** I re-ran `acc_player.py`'s population logic on the same state version (S20261205T052119Z, the one the ACC-0 cohort used).
- Result: 568 rows, 8,899 minutes, 2.18% of covered minutes, 176 games, 551 players. That matches ACC-0 exactly.
- No later games were settled in that state, so there is no separate later-game set.

**Eligibility.**
- Every row is a D-I team in a game the production daily fit covered (DI_VS_DI).
- No row is an out-of-scope team or a non-D-I opponent.

**First missing link** (the pre-tip `player_universe.csv` of the last pre-cutoff run; `results/ft_unmatched_trace.json`)

| First missing link | Rows | Minutes | Games | Classification |
|---|---:|---:|---:|---|
| `NO_FROZEN_MEMBERSHIP_EVIDENCE`: on the pre-tip CBBD roster as a newcomer with no frozen pool evidence before first appearance | **512** | **7,870** | 151 | Eligible but deliberately suppressed by policy (`prod/universe.py:94`, `docs/ROSTER_PIT_POLICY.md`) |
| … of which on season-opening days, tip ≤ 11-11 | 417 | 7,174 | 71 | |
| … of which in steady state, ≥ 11-12 | 95 | 696 | 80 | |
| `AMBIGUOUS_PLAYER`: portal / recruit record with unresolved identity | 13 | 276 | 12 | Identity, unresolved evidence |
| `IDENTITY_CONFLICT_SUPPRESSED`: registered conflict (`identity_conflicts.json`) | 4 | 65 | 4 | Known limitation |
| Box-score identity unresolved (no canonical id in the box) | 13 | 118 | 11 | **Evaluation join failure for 11** (a same-name player is in the pre-tip universe); 2 unresolved |
| `TRANSFERRED_OUT`: a stale 2026 portal record names him as departed | 12 | 303 | 12 | The source information was wrong at cutoff |
| `NOT_ON_CURRENT_ROSTER` | 1 | 19 | 1 | Not on the pre-tip roster |
| Not in the pre-tip universe, although projected for his team in other games | 11 | 205 | — | Unresolved evidence |
| Not on the pre-tip roster or pool (first appearance) | 1 | 23 | 1 | Information first available after cutoff |
| Projected only for another team | 1 | 20 | 1 | Team change |
| **Total** | **568** | **8,899** | 176 | Reconciles exactly to the original population |

**Is the suppression right?** (`results/ft_suppression_rate.json`: all 49,235 universe rows of the last pre-tip daily run in 1,013 settled games)

| Period | Candidates suppressed `NO_FROZEN_MEMBERSHIP_EVIDENCE` | Played | Minutes | Minutes per appearance |
|---|---:|---:|---:|---:|
| ≤ 11-11 | 775 | 417 (53.8%) | 7,174 | 17.2 |
| ≥ 11-12 | 1,245 | 95 (7.6%) | 696 | 7.3 |

- **Steady state:** the policy excludes mostly players who do not play, so admitting roster-only newcomers would create about 12 false inclusions per real one.
- **Season-opening window:** before newcomers have a first box-score appearance, more than half played.
  - The 11-08 and 11-11 spikes (321 and 379 candidates) coincide with the Droplet state import (roster_as_of 2026-11-08T06:44) and the 11-11 stale-morning incident.
- **Why there is no QA fix**
  - Production deliberately does not treat the current-season roster as membership evidence (`universe.py` docstring: "a dated-roster evidence class would be a feature-semantic change for the architect"). The fix is therefore a policy and feature change, not a deterministic bug fix.
  - The affected window is closed for this season and recurs only at the 2027-28 opening.
  - A replay of affected and control games needs production run memory (about 2.8 GB) above the 1,400 MB QA limit, and the disk is below the heavy-job floor.
- **Recorded specification for the architect, before the 2027-28 opener:** add a dated-roster evidence class for `OTHER_NEWCOMER` roster players until each team's first box score. Then measure false inclusions and teammate minutes on the opening week.

**Audit denominator correction.**
- 11 of the 568 are evaluation join failures: the box-score identity is unresolved, while a same-name player is present pre-tip.
- Those 11 rows carry 91 minutes. The pipeline-omission count is therefore 557 rows / 8,808 minutes (2.16%).
- The other 2 unresolved box rows (27 minutes) stay unresolved.

**Stored pre-tip sportsbook offers:** none.
- There were 0 of 12,506 pre-tip prop quote rows in the 176 games, matched by canonical id or normalized name.
- No priceable contract was lost to the omissions.

## 4. Frozen collectors (health and counts only; performance blinded)

All four collector units' last runs on 12-04 (23:30–23:43Z) exited successfully.

| Collector | T0 | Registered population | Progress (12-04 23:4xZ) | Missing eligible pre-tip | Remaining | Deadline |
|---|---|---|---|---|---|---|
| T1C (`FINAL-T1C@0ff51cb`) | 12-03 12:00Z | 1,500 finals | 24 finals after T0, all predicted pre-tip; 4,054 eligible scheduled (42 predicted, 4,012 pending) | 0 | 1,476 finals | 2027-02-15 |
| TR (`S13-TR-nu8-p2@e921801`) | 12-02 00:56Z | 600 games | 108 finals after T0: 87 settled in the ledger | **21 (19% of finals) MISSING_NO_PRETIP_PREDICTION** (22 game ids) | 513 games | 2027-02-15 |
| P4R (`FINAL-P4R@1849ed3`) | 12-04 00:00Z | 25,000 played player-games | 388 player-games in 18 settled games (36 predicted) | — | 24,612 | 2027-02-15 |
| P4R5C (`…/omega3:0.268590`) | 12-05 00:00Z | As P4R plus the FG3M rule | 4 games captured, 0 settled; 388 CBBD acquisition calls | — | 25,000 | 2027-02-15 |

- **Settled vs registered:** a settled game counts toward a registered population only if it is eligible and its pre-tip prediction exists. TR's 21 missing pre-tip games are settled but cannot count.
- **TR health flag:** 19% of finals lack a pre-tip prediction. This is recorded for the owner. The collector is frozen, so it was not touched.

## 5. Reproducibility and resources

**Scripts** (`scripts/`)

| Script | Where it ran | What it does |
|---|---|---|
| `ft_features.py` | Mac | Continuity table rebuild, outcome-free, 4 s |
| `ft_prod.py` | Droplet, `run-u-ft-prod` | Production canonical forecasts, markets, schedule |
| `ft_diag.py` | Mac, 14 s | Registered diagnostic; `FT_BLOCK=day` gives the sensitivity |
| `ft_player.py` | Droplet, `run-u-ft-player` | Starters and the unmatched reproduction |
| `ft_unmatched_trace.py` | Droplet, `run-u-ft-trace` | First-missing-link trace |
| `ft_suppression_rate.py` | Droplet, `run-u-ft-supp` | Suppression played-rate |
| `ft_unmatched_quotes.py` | Droplet, `run-u-ft-uq` | Stored-quote check |

- Every Droplet unit ran for under 2 minutes, at 1 core, MemoryMax 1400M and no swap, starting 08:49–08:59Z, outside production windows. There were no failed units.

**Results** (`results/`, sha256 prefixes)

| File | sha256 prefix |
|---|---|
| `ft_diag.json` | fd64f5b343716270 |
| `ft_diag_dayblock_sensitivity.json` | 98ba66914408e111 |
| `ft_player.json` | 75c5098b5fe87a22 |
| `ft_unmatched_trace.json` | 6f75d957481c843d |
| `ft_suppression_rate.json` | 6cc75e0da3267960 |
| `ft_unmatched_quotes.json` | f897fd0602fdbe5f |

**Private tables** (not committed: Starter Pack-derived values and player names)
- Location: Droplet `qa/s14-20261202/ft/`, 840 KB.
- `ft_features.parquet` 462edf03f051ad62
- `ft_team_finals.parquet` 1b6625bad63fe6c1
- `ft_prod_2027.parquet` 95da792da69204c2
- `ft_schedule_2027.parquet` c49d449278b96afe
- `ft_unmatched_rows.parquet` b1400107c3019db5
- `ft_unmatched_trace.parquet` 3bed7a9540cc522b

**Not done because of resources:** none needed. No fit qualified, and the coverage fix is a policy decision.

**Scratch:** the Mac scratch copies (roster pull, recruit pull, parquet duplicates) were removed after the private tables were placed on the Droplet.

**This pass is closed. No further hypothesis was started.**

---

## Correction, 2026-12-06 01:3xZ (FT-0 closeout; details in `FT0_CLOSEOUT.md`)

The original text above is left unchanged. Where it conflicts with this section, this section governs.

1. **§2.2, primary population.** "Games with at most 7 games completed before tip" means: the team with fewer games had completed at most 7 D-I-vs-D-I games before the game day. The count is the minimum over the two teams, so **at least one team** (not both) had played at most seven. The protocol (`games_before_tip`: "bins by the game's minimum over the two teams") and the implementation agree:
   - 2027 frame: `ft_diag.py:42` uses `ngp = min(ngp_h, ngp_a)`;
   - historical folds: the walk file's `ngp`, from `g1_backtest.ngp`, is the minimum over the two teams of games knowable before the refit cutoff.
   - Nothing was rerun.
2. **§4, TR row.** The snapshot counts were correct: 108 eligible finals, 87 settled pairs, 21 missing pre-tip. "Remaining 513" was wrong. Missing games stay in the first-600 population, which is `fin.head(600)` in `s14_tr_shadow.py`, so **492** finals remained at that snapshot.
   - Recomputed 2026-12-06 ~01:13Z (state S20261206T010227Z): 192 eligible finals in the population, 138 settled pairs, 33 predicted but not yet settled in the ledger, 21 missing pre-tip, **408 remaining**.
3. **§4, "Settled vs registered."** The statement that only predicted games count is wrong for TR and T1C. Their registered populations are the first N eligible finals after T0, and a missing pre-tip prediction stays in the population and is reported. The statement holds only for P4R and P4R5C, whose registered population is captured games.
4. **§4, TR health flag.** The 21 missing finals are all startup misses: eligible games that tipped between T0 (12-02 00:55:54Z) and the collector install (06:58:56Z).
   - There has been no miss since the first prediction run (12-02 12:30Z); 189 of 189 later eligible tips were predicted.
   - The 22nd missing id has not reached final status.
5. **§4 deadline column and the summary bullet "The four frozen collectors decide automatically ... (deadline 2027-02-15)."** This is wrong for TR.
   - TR has no registered deadline. S13 says "first 600 such games with final scores (expected ~late December)".
   - TR has no automatic terminal evaluator. The collector only records data.
   - Its terminal treatment of missing games is unspecified or contradictory: see PROTOCOL_GAP in `FT0_CLOSEOUT.md` §2.
   - T1C, P4R and P4R5C do decide automatically. Each writes decision.json once.
6. **§1, coverage gap: the 45 settled games of 11-21..11-29 without a production game forecast.** These are now reconciled into four mutually exclusive causes:
   - 31: tip was TBD until after the production cutoff;
   - 8: tip became EXACT after INITIAL, and the refresh windows re-forecast only games whose availability changed;
   - 4: not DI_VS_DI (or not yet scheduled) before tip;
   - 2: tip after midnight ET, which no slate reaches before the cutoff.
   - None of the 45 is a TR missing id.
   - All 233 settled D-I games with tips from 11-30 05:00Z to 12-06 01:02Z have a production game forecast.
7. The 568 / 11 / 557 player-row distinction and the newcomer-membership policy limitation (§3.3) are unchanged.
