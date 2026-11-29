# Stage 09 — Rotation, starters, minutes

**Status (owner correction 2026-11-28): S9_CORE accepted as a promising RESEARCH candidate; not predictively certified, not engineering-complete for live use. S9_FINAL / B4_shock rejected for promotion.**

Protocol `CBB-S09-ROTATION-PROTOCOL-1` (`PROTOCOL.json`, addenda 1–4, every addendum timestamped before the scoring it
governs). Delivery is **SHADOW only**: `cbb_platform/prod/rotation_s9.py` (`ENABLED = False`, no production importer),
sealed parameters `cbb_platform/prod/rotation_s9_params.json` (sha256 pinned in the module, `ParamsIntegrityError` on
mismatch). Production (`9f65e7f`), the staged `7d160b1` deploy and the Droplet were not touched by Stage 09.

## Sealed candidate: `S9_CORE` + status adapter

| Component | What it is | Fitted on | Status |
|---|---|---|---|
| Hook A (clean) | participation recalibration on logit p_base (frozen states with the hash-free rank) + causal history + hash-free tier | F2025, λ 0.3 (Stage 09 selection), n 257,828 | sealed |
| Hook B (clean) | exact-5 conditional logit starters (log-domain ESP), q fill preserves p | F2025, l2 10, 11,303 team-games, L-BFGS-B 56 it, \|g\| 7.7e-4, cond 554, 0 nonfinite | sealed |
| B1 | empirical positive-support minutes law: 31 F2024 residual tables (floor bin + 30 μ bins × 400 quantiles), location solved so E = target exactly (≤1.4e-14), D shared per game | F2024 | sealed |
| B2 | hash-free role rank (average rank of ties) + unknown-role prior for rank-key-0 rows | F2024 Nov–Dec, λ = 1 (CV over 1…300; **grid lower edge**, slope 3.23 ± 0.25) | sealed |
| Status adapter | empirical-Bayes graded shifts with monotone PAVA (DOUBTFUL ≤ GTD ≤ Q ≤ 0 ≤ ACTIVE); OUT/SUSPENDED/INELIGIBLE → p = 0; WILL_START / CONFIRMED_RESERVE exact starter clamps | **0 pre-cutoff non-PROTECTED graded observations** → all graded shifts 0 | sealed (inert until prospective data) |
| 64-draw twin pass | conditional teammate-mask twin for draw-dependent laws | — | implemented + tested; S9 laws are activity-independent so 0 undefined laws by construction |
| B4_shock | pregame shock-delta reallocation + return ramp | F2024 (κ TOP5 1.12 ± 0.14, ROT 0.05 ± 0.10, BENCH 0.00) | **REJECTED by the frozen rule**; not sealed |
| B3, JM2 grid (18), Gaussian A1, C/D projection arms | — | — | REJECTED |

## Selection pass — classification REVERSE_TEMPORAL_DIAGNOSTIC (F2025 pilot Nov–Dec 2024: 2,155 games, 94,172 rows)

Hook A/B were fitted on Jan–Apr 2025 and scored on Nov–Dec 2024: **not a chronological out-of-sample forecast**. Results are
preserved; the intervals below are paired game-cluster bootstrap (B = 1000) on this diagnostic population and are **not**
independent confirmation of future improvement. They governed only the CORE vs FINAL choice.

| Metric | A0 | S9_CORE | S9_FINAL | CORE − A0 | FINAL − CORE |
|---|---|---|---|---|---|
| Participation log loss | 0.2293 | 0.2269 | 0.2269 | −0.0024 [−0.0038, −0.0010] | 0 |
| Participation Brier | 0.0696 | 0.0687 | 0.0687 | −0.0008 [−0.0012, −0.0004] | 0 |
| Starters top-5 exact / overlap | 16.3% / 3.72 (rank) | 65.3% / 4.54 | = CORE | | |
| Minutes CRPS unconditional | 2.1825 | 2.1612 | 2.1609 | −0.0213 [−0.0272, −0.0148] | −0.0003 [−0.0010, +0.0002] |
| Minutes CRPS conditional | 3.5803 | 3.5471 | 3.5489 | −0.0332 [−0.0387, −0.0279] | **+0.0018 [+0.0003, +0.0031]** |
| Conditional bias | +0.168 | +0.084 | +0.095 | | |
| Variance ratio | 0.949 | 0.942 | 0.942 | | |
| P(0 \| play) forecast (realized 0.0053) | 0.0229 | 0.0084 | 0.0090 | | |
| Undefined conditional laws | 0 | 0 | 0 | | |
| PTS CRPS | 2.7144 | 2.7037 | 2.7037 | −0.0107 [−0.0124, −0.0089] | +0.0001 |
| PRA CRPS | | | | −0.0194 [−0.0224, −0.0162] | +0.0006 |
| All 12 stat CRPS (PTS REB AST 3PM STL BLK TOV PRA PR PA RA STOCKS) | | | | **all 12 improve, all CIs < 0** | all within ±0.001 |
| Shock subset: teammate cond. minutes CRPS (665 team-games) | 3.5660 | 3.5535 | 3.5627 | −0.0126 [−0.0228, −0.0037] | **+0.0092 [+0.0019, +0.0161]** |
| Shock subset: teammate bias | −0.087 | −0.155 | −0.000 | | |
| Shock subset: teammate PTS CRPS | 2.6316 | 2.6274 | 2.6260 | −0.0042 | −0.0014 [−0.0041, +0.0013] |
| Shock players' own cond. bias | +1.03 | +0.86 | −0.89 | | |

**Selection rule (frozen, addendum_4):** seal S9_FINAL iff teammate conditional CRPS FINAL − CORE ≤ 0 and overall
conditional and unconditional FINAL − CORE ≤ +0.001. Observed +0.0092 and +0.0018 → **seal S9_CORE + status adapter**;
joint shock elasticity deferred to Stage 11. No third run.

Known residual weaknesses of S9_CORE (reported, not hidden): TOP5 conditional CRPS +0.0056 [+0.0023, +0.0089]; bench
participation log loss +0.0032 and COLD_NO_HISTORY log loss +0.019 (overall still improves); COLD_NO_HISTORY pooled
opener pool (F2024 OOF 337 + pilot 354 played) conditional CRPS −0.036 [−0.103, +0.031]; variance ratio 0.942 just above
the 0.94 floor; the B2 prior selects the grid's lower edge in both grids.

## Evidence index
- Root cause of the original Hook B failure (linear-domain ESP underflow under an excessive custom-L-BFGS step) and
  the log-domain correction: `results/s9_hookB.json`, `scripts/s9_hookB.py`, `scripts/_defective_linear_esp.py`.
- INNER (F2026) / PROTECTED corrected and original evaluations: `results/corrected_v2/`, `results/original_v1/`
  (SHA256SUMS each); 19 undefined conditional laws documented in PROTOCOL addendum_2. **PROTECTED is EXPOSED**.
- Phase 1 distortion budget: `results/phase1_summary.json`, `results/phase1_audit.json`.
- Step 2A (B1/B2/B3, §2 accounting, conservation certification): `results/phase2a_audit.json`, `results/ladder_table.csv`.
- Closure validation and fits: `results/final_audit.json`, `results/final_run.log`, `scripts/s9_final.py`.
- Research environment (SciPy only here, never in production inference): `results/research_env_freeze.txt`.

## Bounded chronological check (PROTOCOL addendum_5) — CHRONOLOGICAL_OUT_OF_SAMPLE_DIAGNOSTIC on a previously viewed population

Frozen sealed S9_CORE (params sha256 `98825f2d…`) scored through `rotation_s9.shadow_score`, no refit, on F2026 (2025-26;
5,751 games, 250,245 rows, 112,504 played). Every input was fitted on seasons ≤ 2025. F2026 is the Stage 09 INNER
population, already viewed diagnostically (Hook A/B arms, C/D rejection), so this is **chronologically valid but not
independent certification**. Hyperparameters (Hook A λ, Hook B l2) were selected on an F2025 inner split. Pre-declared
"supports" rule (CI upper bound < 0 for conditional and unconditional minutes CRPS and participation log loss): **SUPPORTS**.

| F2026 | A0 | S9_CORE | CORE − A0 (95% CI) |
|---|---|---|---|
| Participation log loss | 0.1824 | 0.1749 | −0.0075 [−0.0082, −0.0069] |
| Participation Brier | 0.0541 | 0.0518 | −0.0024 [−0.0026, −0.0022] |
| Starters top-5 exact / overlap (11,224 team-games) | 19.6% / 3.77 | 68.8% / 4.61 | |
| Minutes CRPS unconditional | 1.9468 | 1.9009 | −0.0459 [−0.0499, −0.0421] |
| Minutes CRPS conditional | 3.4697 | 3.4552 | −0.0144 [−0.0168, −0.0120] |
| Conditional bias / variance ratio | +0.052 / 0.977 | −0.004 / 0.952 | |
| PTS / PRA CRPS | 2.7436 / — | 2.7394 / — | −0.0042 [−0.0052, −0.0034] / −0.0067 [−0.0082, −0.0052] |
| 12 stat CRPS | | | 11 improve (CI < 0), BLK +0.0000 [−0.0000, +0.0001] |
| Openers (tgi ≤ 2) cond. CRPS | 4.2211 | 4.1433 | −0.0778 [−0.0967, −0.0589] |
| TOP5 (hash-free tier) cond. CRPS | 3.3132 | 3.3089 | −0.0043 [−0.0063, −0.0021] |
| BENCH cond. CRPS / log loss | | | −0.0327 / −0.0047 |
| **COLD_NO_HISTORY cond. CRPS** | 4.9228 | 5.1807 | **+0.2579 [+0.1122, +0.4249]** |
| **COLD_NO_HISTORY bias / log loss / PTS** | +0.135 | −0.779 | log loss +0.0060, PTS +0.063, PRA +0.130 (all CI > 0) |

The cold-start deterioration is a confirmed acceptance blocker: the B2 unknown-role prior (λ at the lower grid edge,
slope 3.23) over-corrects cold-start minutes chronologically.

## Structural invariants — evidence by source

| Invariant | Evaluation-population evidence (F2026 draws, 400 × 5,751 games) | Test-fixture evidence | Verdict |
|---|---|---|---|
| Joint regulation minutes conservation | regulation-equivalent team sum mean 196.3, within-draw sd 22.9; 3.3% of draws within 1 min of 200, 32.2% within 10 | — | **NOT IMPLEMENTED** (independent per-player draws) |
| Shared OT count / team-minute conservation | one D = 40 + 5K draw per game feeds both teams (construction); team totals not conserved (row above) | — | OT shared: yes; conservation: **no** |
| Individual minutes bounds | min M 0.0; max M / D = 1.0 (cap 40 · D / 40) | `test_b1_location_exact_moment_and_cap` | satisfied |
| Positive minutes given participation | P(0 \| play) forecast 0.0069 vs realized 0.0074 (PLAYED label includes recorded-0 rows) | — | satisfied under the label semantics; strict positivity is not the data's semantics |
| Exactly 5 starters, starters participate | 11,452 / 11,452 FIT team-games have exactly 5 starters in every draw; start ⇒ active in every row; 49 team-games (153 rows) INFEASIBLE_STARTER_STATE | enumeration, clamp tests | satisfied on valid states |
| Unmodeled-player minutes | not represented (no reservoir); measured Step 2A: walk-ons 0.06, coverage gaps 52 min in 2.8% | — | **NOT IMPLEMENTED** |
| Identity-permutation invariance | 300 real games / 13,134 rows, rows shuffled + ids re-hashed: max diff p_play 2.1e-14, p_start 3.4e-14, minutes 0.0 | 5 permutation tests | satisfied (to float rounding) |
| Conditional / unconditional mixture consistency | activity independent of M by construction; per-row MC: mean \|E[A·M] − p·E[M]\| 0.098 min (400 draws); activity-frequency z > 3.5 in 0.22% of rows (small-p discreteness inflates the Gaussian z) | — | consistent within MC error, not certified to tolerance; **q-fill distortion**: 11,091 rows with π > pA so P(play) ≠ pA (mean \|Δ\| 0.0019) |
| Twin-pass correctness | 96,443 rows with 0 < p < 0.025; twin not invoked: S9_CORE conditional laws are activity-independent, 0 undefined conditional laws | `test_twin_masks_clamp_and_preserve_teammates` | correct by construction for S9_CORE; twin itself fixture-tested only |

**S9_CORE does not implement a coherent joint team allocation.** Team totals are unconstrained.

## Scorer input contract (implemented)
`shadow_score(rows, prm=None, roster_manifest=None)`: requires either `role_rank_hf` computed upstream on the full
candidate population, or a `roster_manifest` ("game|team" → full candidate count). Neither raises
`IncompleteCandidatePopulation`. A team whose rows do not match the manifest gets `DEGRADED_INCOMPLETE_CANDIDATE_POPULATION`
and NaN predictive outputs; nothing is silently re-ranked. Cold-start rows keep their own law. Test:
`test_scorer_requires_full_population_evidence_and_degrades_incomplete_teams`.

## Uncertain-status parameters
DOUBTFUL, GTD, QUESTIONABLE, ACTIVE: **UNESTIMATED_BASELINE_PENDING_DATA** (0 eligible observations; shift fixed at 0; not
validated fitted parameters). Deterministic OUT / SUSPENDED / INELIGIBLE / LONG_TERM_OUT → p = 0 and WILL_START /
CONFIRMED_RESERVE clamps are preserved. The prospective estimation dataset is defined in `S9_CORE_SPEC.json`
(`prospective_status_dataset`).

## Prospective SHADOW readiness
**No execution path exists.** `rotation_s9` is an inactive module with no importer. Minimal integration for paired receipts:
1. Upstream: compute `role_rank_hf` on the full live candidate population and evaluate the frozen marginal states with it
   (p_base, mu_hf, sigma_hf, stat means). The production engine's states differ from the V1REF states S9 was fitted on:
   the input lineage must be pinned and recorded.
2. A SHADOW job (beside `shadow_tick`) that, before each game's official cutoff, runs incumbent and `shadow_score` on the
   same frozen snapshot and writes an immutable receipt: candidate id `CBB_STAGE09_S9_CORE_V1` + module sha256 + params
   sha256; incumbent id + engine commit/artifact hashes; information cutoff; forecast timestamp; availability state
   (statuses with observed_at); roster completeness (manifest counts, dispositions); forecast distributions (p_play,
   p_start, B1 location/scale/bin, stat PMF parameters) for both.
3. Receipts are hashed and append-only; only receipts written before their cutoff by the frozen candidate qualify.
Running it on the Droplet requires **separate operational authorization** (systemd/service change, remote operations);
none is authorized by this directive. Games tipped after a timestamp are not evidence by themselves.

## Environment notes
Local regression (44 min, not repeated): 1,540 passed, 8 skipped, 3 failed. Two scan failures were the numpy fixture
`astype_copy.pkl` inside the gitignored research venv; the scans in `tests/test_stage2.py` and `tests/test_stage2_2.py`
now skip any directory containing `pyvenv.cfg` (both pass). The third failure (`test_no_unrelated_project_was_modified`:
`SSH root.docx` outside the project changed size 13,571 → 13,827 bytes) is workspace drift not written by Stage 09 and
remains open.

## Integration notes for the live flip (not authorized here)
1. `shadow_score` must receive the **full** candidate set of each team (the population of `feat.player_features`):
   ranking only eligible rows changed the hash-free rank for 136 of 13,156 rows in the reproduction check.
2. `p_base`, `mu_hf`, `sigma_hf` and the hash-free stat means must come from the frozen marginal states evaluated with
   `role_rank_hash_free` (Stage 10 replaces the SQL rank). Legacy SQL (`player_state.py:199-200`) is unchanged.
3. Status adapter refits only from prospective post-cutoff SHADOW observations (games tipped after 2026-11-28T03:05Z).
4. Flip requires a prospective SHADOW confirmation population; PROTECTED cannot serve.

## Handoff (mandatory carry-forward)
- **Stage 10** — upstream SQL / marginal refit on hash-free cold-start features (replace the id tiebreak in
  `player_state.py:199-200`, refit minutes/participation/stat states with the average-rank feature); pregame
  roster-completeness detector for the November coverage gaps (2.8% of F2024 regulation team-games, mean 52 min, 12.7%
  of November team-games; only 16 pilot team-games are flaggable from Σ 40p < 200 − r today); revisit the B2 prior
  (lower-edge λ, steep slope) once returning-minute share / transfer tier features exist.
- **Stage 10 (assigned items)** — cold-start participation deterioration (pilot log loss +0.019; F2026 +0.0060) and the
  F2026 cold-start minutes deterioration (+0.258); bench participation deterioration (pilot +0.0032; F2026 improved −0.0047,
  re-verify); cold-start prior slope 3.23 (definition: unstandardized coefficient on mu_hf, minutes per minute, in the
  key-0 ridge — verify) and λ at the lower grid boundary; unsupported DEV1 and PI2 K = 31; PI2 clipping and
  standardization; hash-free role features with compatible marginal refits; roster-completeness detection;
  development / transfer / newcomer priors. Not started.
- **Stage 11** — teammate per-minute usage / shot / assist / rebound rate redistribution on OUT / GTD shocks, jointly
  with minutes elasticity. Evidence to start from: B4_shock removed teammate bias (−0.155 → 0.000) but worsened CRPS
  (+0.009) and over-corrected shock players (bias −0.89 from the return ramp −1.2 / −2.3 / −4.2 min); κ concentrates in
  TOP5 (1.12) with ROT/BENCH ≈ 0. Assigned: the rejected allocator and its measured deterioration (teammate cond. CRPS
  +0.0092 [+0.0019, +0.0161], overall +0.0018); return-ramp bias and excessive returning-player reductions; teammate
  replacement elasticity; minutes-allocation × conditional stat-opportunity interaction; no double counting of
  availability effects already in p / mu.
- **Stage 16** — replace the unfitted 0.3 × PTS game bridge with offensive/defensive replacement net impact anchored to
  Game Originator historical attendance weights; until then the "unsupported rotation shock" wager gate stays locked.
