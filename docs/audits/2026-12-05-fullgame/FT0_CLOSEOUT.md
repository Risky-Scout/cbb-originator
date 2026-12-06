# FT-0 closeout: TR reconciliation, 45-game coverage, prospective handoff

**Status: FT-0 CLOSED.**

| | |
|---|---|
| Written | 2026-12-06 ~01:40Z |
| Starting commits | research/s14-20261202 at 9adb94e (report) / 69f75a1 (protocol) |
| Live release (verified on the Droplet 12-06 01:11Z) | `f6f0937397f3eeaeaa3f59bdcb71d91c10eb3a58` |
| Rollback release | `0f82c512b682568e71f6d63411d1c81bd3501ec8` |
| Production state at the recount | S20261206T010227Z-f9a75e71225d |

**Scope of this pass.**
- Read-only checks, documentation corrections, and one isolated QA branch (not deployed).
- No challenger fit, rescoring, heavy replay, interim performance look, data acquisition, permission change, service activation, or edit to frozen artifacts or retained evidence.
- No performance value of any frozen test was opened. Only counts, statuses, schedules and hashes were read.

**No new accuracy or market-superiority claim is made.**

---

## 1. TR accounting (S13-TR-nu8-p2@e921801, WU0 collector)

### 1A. The missing games

The 21 settled missing games, and the 22nd that is not yet final, all come from the startup window. Script: `closeout/scripts/ft0c_reconcile.py`; output: `closeout/results/ft0c_reconcile.json`.

**Startup window:** from T0 (2026-12-02 00:55:54Z) to collector install (06:58:56Z).

| Group | Count | Detail |
|---|---:|---|
| Eligible games tipping in the startup window, at the install-time state | 23 | — |
| Left eligibility before the first run (schedule change) | 1 | G-3e1ee0ac92600cc7: the tip moved 01:00Z → 00:00Z, before T0. This is RESULTS_S14's "eligible schedule 4,138 → 4,137" |
| Missing now | 22 | All are startup misses |
| — of which final, and in the first-600 population | 21 | — |
| — of which not final | 1 | G-aefa2f61803e83b3 |
| Misses after install | 0 | 189 of 189 eligible games tipping between the first prediction run (12-02 12:30:03Z) and the 12-05 23:30Z audit were predicted pre-tip |
| Predictions made at or after tip | 0 | — |
| Later failures | 0 | — |
| Retrospective predictions | none | None were made |

### 1B. Denominator

The registered population is `pop = fin.head(600)`: the first 600 eligible finals after T0, ordered by tip and then game_id. Missing games stay in it.

| As of | Eligible finals in the population | Settled pairs | Predicted, not yet settled in the ledger | Missing pre-tip | Remaining to 600 |
|---|---:|---:|---:|---:|---:|
| Report snapshot, 12-04 23:30Z | 108 | 87 | — | 21 | **492** (the report said 513) |
| Collector audit, 12-05 23:30Z | 159 | 138 | — | 21 | 441 |
| Recount, 12-06 ~01:13Z | 192 | 138 | 33 | 21 | 408 |

- Eligible scheduled games (12-06): 4,140.
- From scheduled tips, the 600th eligible game is expected to tip around **2026-12-17 01:00Z**. This is an estimate: postponements and late additions move it.

### 1C. Registered terminal treatment of missing games: PROTOCOL_GAP

**The two registered rules point in different directions.**
- **S13** (`PROTOCOL_S13.json`, TR `confirmatory_test`): "first 600 such games with final scores ... Computed later by the identical point-in-time walk (... a later reconstruction is equivalent to live shadow)". Under S13 alone, reconstruction covers every game.
- **S14 WU0** (`S14_EXECUTION_DIRECTIVE.md`, RESULTS_S14):
  - "Preserve the original 600-game population and acceptance rule ... Record any eligible game missing a genuine pre-tip challenger prediction. Do not silently substitute retrospective predictions."
  - Startup misses stay in the first-600 population.
  - The directive does not accept reconstruction as prospective evidence.
- **Neither document says how the gate is computed when population members lack a live pair.**

**There is no terminal evaluator.**
- `s14_tr_shadow.py` only collects and audits.
- No code computes the gate (dseT 95% UB < 0 AND P5-style point dseT ≤ 0) or writes a decision.
- Nothing will adjudicate TR automatically when the 600th final settles.

**What this closeout does not do:** declare an automatic failure, claim a complete-case result, extend the sample past 600, or change T0.

**Blinded resolution proposal.** It was written without opening any TR performance value.
- **Primary.** Evaluate the registered gate on the live settled pairs inside the registered first-600 population: at most 579, since 21 are startup misses.
  - Machinery as registered in S13: per-game dseT = (tr_total − y_total)² − (inc_total − y_total)², from `predictions.jsonl` × `outcomes.jsonl`.
  - Bootstrap: s12_t.py `boot`, date blocks, 2,000 replicates, seed 20261130.
  - Gate: UB < 0 AND point ≤ 0.
  - Justification: the 21 misses were caused only by the tip time relative to the install time, before any challenger output existed. That makes them independent of challenger performance.
  - The claim is restated as "first 600 eligible finals after T0, excluding the 21 pre-install startup games (listed)".
- **Sensitivity.** Add the 21 startup games using S13's registered point-in-time reconstruction, which S13 states is equivalent to the live shadow. Report this result alongside the primary.
- **If primary and sensitivity disagree:** report DISCORDANT, with no automatic pass, and the owner decides.
- **Implementation:** a one-shot evaluator script, prepared in QA after the owner chooses and tested on synthetic data only. It is not a service. It runs once, after the 600th final settles.
- **Retrieval:** the decision goes to `qa/s14-20261202/wu0/decision.json` and is copied to the research branch.

---

## 2. The 45 settled D-I-vs-D-I games of 11-21..11-29 without a production game forecast

**Cohort:** frozen at state S20261205T052119Z: settled DI_VS_DI games in that window with no `game_pmfs` row in any production snapshot.

**Method**
- For every production forecast snapshot before tip (own ET slate and the day before), the game's tip, `tip_time_quality` and universe were read from that snapshot's own `state_version`. That is 35 state versions, including packed .xz versions decompressed to scratch and then deleted.
- The `lifecycle.slate()` rules were applied to those states:
  - ET game date = slate date;
  - DI_VS_DI;
  - production cutoff = tip − 1 h if EXACT, otherwise the start of the ET game date;
  - cutoff later than the snapshot time.
- Scripts: `ft0c_snapstate.py`, `ft0c_refresh_replay.py`, `ft0c_causes.py`.
- Results: `ft0c_45_snapstate.json`, `ft0c_refresh_replay.json`, `ft0c_45_causes.json`.

**No production record names any of the 45.** None appears in snapshot `games`, `games_not_scored`, or `game_forecast.failed`. They were never selected, rather than selected and then failed.

| Cause (mutually exclusive) | Games | By ET date | Mechanism | Resolved or recurring |
|---|---:|---|---|---|
| **A. Tip TBD until after the production cutoff** | 31 | 11-21: 6, 11-22: 3, 11-24: 3, 11-25: 11, 11-26: 1, 11-27: 1, 11-29: 6 | A TBD tip has cutoff = start of the ET game date, which has already passed when INITIAL runs (07:00 ET). Each game was TBD (or EXACT only after tip − 1 h) at every own-slate snapshot. This is the validated cutoff rule working as designed: no knowable tip means no forecast. | No recurrence observed: 0 of 233 settled games 11-30..12-06. **It can recur**: upcoming D-I games currently TBD number 3 (week of 12-07), 11, 64, 139 and 155 (weeks to 01-04). This is a policy limitation, not a defect, so no remedy is proposed under this directive. |
| **B. Tip became EXACT after INITIAL, before the cutoff, but no refresh forecast it** | 8 | 11-28: 8 | `lifecycle.forecast()` refresh windows re-forecast only games whose availability changed. A game never forecast, with no RotoWire events, is never selected. Each game had an EXACT tip with cutoff still in the future at the 13:00 ET refresh (and later ones). | **Verified operational defect; can recur.** QA correction `ce62581` (below). Replay: the change would have added exactly these 8 at the 11-28 13:00 ET refresh. |
| **C. Tip after midnight ET** | 2 | 11-25: G-930f4adac5775ac8 (00:49 ET); 11-26: G-5daa6edb55b31509 (00:30 ET) | `game_date_et` is the tip's own ET date. The previous day's slate excludes the game, and its own day's INITIAL (07:00 ET) runs after tip. No slate ever has it before its cutoff. | Structural. Season to date there are 6 EXACT D-I tips between 00:00 and 08:59 ET, and none upcoming in the current schedule. Rare; recorded as a limitation; no remedy proposed. |
| **D. Not DI_VS_DI, or not in the schedule, at every pre-tip snapshot** | 4 | 11-23: 2, 11-27: 2 | The game was DI_VS_NON_DI or absent at every snapshot before tip and was reclassified DI_VS_DI only after tip, so the game was not eligible when forecasts ran. | No recurrence observed: 0 of 233 settled games 11-30..12-06 lack a forecast. |
| **Total** | **45** | | | |

**Notes**
- **Overlap with the TR missing ids: none.**
- **"Service exit successful" is not used as evidence anywhere above.** "Resolved" means that later eligible games were actually forecast: all 233 settled D-I games with tips from 11-30 05:00Z to the current state had a production `game_pmfs` row.
- **Replay side findings** (outside the cohort; recorded, not acted on):
  - The QA change would also have added 173 games on 11-09, 11-11, 11-13 and 11-14. Those are days with no INITIAL FORECAST snapshot in the index (morning deferrals), so the first refresh would have acted as INITIAL.
  - It would have added 2 games on 11-18.
  - It would have added 1 on 12-01: G-aefa2f61803e83b3, the non-final TR missing game.
  - On a failed-INITIAL day, the change therefore moves a full slate into a refresh window. The reviewer must weigh this against Phase B timing.

### QA correction (prepared for review; NOT deployed)

- **Branch and commit:** `qa/ft0c-refresh-newly-eligible` @ `ce62581`, on top of `f6f0937`. Pushed to origin. A copy is in `closeout/QA_refresh_newly_eligible.patch`.
- **Change:** in `lifecycle.forecast()` refresh windows (RotoWire ENABLED branch only), also select pre-cutoff slate games that appear in no earlier FORECAST snapshot (`never_forecast()`).
  - The snapshot records them as `newly_eligible`.
  - Earlier snapshots are never rewritten.
  - The change is 12 lines plus a 2-test file.
- **Tests:** on the Mac (BLAS 1), `test_lifecycle_newly_eligible`, `test_lifecycle_availability_changes`, `test_availability_refresh_split` and `test_training_freshness` give 57 passed.
- **Not run:** full CI, SHADOW CI, sandbox replay.
- **Limitation:** while RotoWire is not ENABLED, a refresh still forecasts nothing, so the gap remains then.
- **Deployment:** needs CI, SHADOW CI and the owner's exact-SHA authorization. Production behaviour on a failed-INITIAL day changes as noted above.
- **Effect on the tests:** none. No frozen test reads production `game_pmfs` membership for its population.
  - T1C and TR predict independently.
  - P4R and P4R5C read production `forecast_players`, so a deploy could add captured games where today there are none. That is a deploy-time consideration for the owner.

---

## 3. Prospective handoff (verified 12-06 01:1x–01:3xZ)

**Collector integrity**
- Every collector's last run (12-05 23:30–23:43Z) exited `success`.
- `FROZEN_SHA256SUMS` verify OK for final-t1c, final-p4r and final-p4r5c.
- TR (wu0) has no FROZEN_SHA256SUMS file. Its script hash is recorded below.
- No `decision.json` exists in any collector directory.

**Next opportunity:** 12-06, 12:15 / 12:20 / 12:25 / 12:28Z. Every timer uses `Persistent=false`.

### TR (TR_nu8_p2)

| Field | Value |
|---|---|
| Identity | `S13-TR-nu8-p2@e921801`. Collector `s14_tr_shadow.py`, sha256 `d8c3bbac663eb06a…`. Unit `cbb-s14-tr-shadow` |
| Frozen baseline | Incumbent reproduced from the production snapshot (game model 1.3.0 line). PYTHONPATH = **release 0f82c51** |
| T0 | 2026-12-02T00:55:54Z |
| Eligibility | Eligible DI_VS_DI 2026-27 games with tip after T0 |
| Counting unit | Game (final) |
| Target and deadline | First 600 finals. **No registered deadline** (S13: "expected ~late December"). Estimated around 12-17 |
| Stopping rule | Population closes at the 600th final |
| Latest scheduled run | 12-05 23:30Z (success) |
| Latest successful receipt | audit.json 12-05 23:30:09Z |
| Next opportunity | 12-06 12:15Z. Runs at 12:15, 12:30, 13:45, 15:30, 16:30, 18:30, 19:45, 21:30 and 23:30 UTC |
| Counts | Population 192 finals; 138 pairs; 33 predicted, not yet settled; **21 missing** |
| Evaluator, invoker, output, retrieval | **None.** BLOCKER: see §1C and the owner handoff |

### T1C

| Field | Value |
|---|---|
| Identity | `FINAL-T1C@0ff51cb`. `final_t1c_shadow.py`, sha `695c3892…`. Frozen inputs `s14f_wu1c_fit.json` `d96a353b…`, `s14f_wu1c_factor_params.json` `35571faf…`. Unit `cbb-final-t1c-shadow` |
| Frozen baseline | Production game model 1.3.0 pathway, PYTHONPATH = **release 0f82c51** |
| T0 | 2026-12-03T12:00Z |
| Eligibility | Eligible DI_VS_DI finals after T0; WU0 pre-tip / MISSING discipline |
| Counting unit | Game (final) |
| Target and deadline | 1,500 finals or 2027-02-15 23:59Z, whichever first. The 1,500th scheduled tip is around 2027-01-11 |
| Stopping rule | Evaluate once at the terminal condition; no interim look |
| Latest scheduled run | 12-05 23:35Z (success) |
| Latest successful receipt | audit.json 12-05 23:35Z, `terminal_condition_reached=false` |
| Next opportunity | 12-06 12:20Z |
| Counts | Eligible scheduled 4,055; population 75 finals; 75 settled in the ledger; **0 missing**; 1,425 remaining |
| Evaluator | `decide(pop)` inside the collector's `audit()`. Scores complete cases and reports `missing_or_unsettled` |
| Invoker, output, retrieval | Invoked by the timer run. Writes `qa/final-t1c/decision.json` once. The owner reads that file (or `audit.json`) |

### P4R

| Field | Value |
|---|---|
| Identity | `FINAL-P4R@1849ed3/fit_lam_gamma:0.01`. `final_p4r_shadow.py` `02763084…`, `final_p4r.py` `ce2e87d2…`, `final_p4r_fit.json` `5cd33527…`. Unit `cbb-final-p4r-shadow`; research venv `qa/s14-20261202/rvenv` |
| Frozen baseline | Production `forecast_players` (latest snapshot before the run); S12 cbb_platform copy |
| T0 | 2026-12-04T00:00Z |
| Eligibility | Games tipping after T0 that are captured pre-tip (first prediction per game) |
| Counting unit | Settled played player-game |
| Target and deadline | 25,000 or 2027-02-15 23:59:59Z, whichever first. Around 1,240 games at the observed ~20 played per game; estimated early-to-mid January |
| Stopping rule | Evaluate once at the terminal condition |
| Latest scheduled run | 12-05 23:40Z (success) |
| Latest successful receipt | audit.json 12-05 23:40Z, `terminal_condition_reached=false` |
| Next opportunity | 12-06 12:25Z |
| Counts | 148 games predicted; 69 games / 1,392 played player-games settled in the ledger; **0 missing**: all 102 eligible D-I finals since T0 were captured, and settlement lags behind them; 23,608 remaining |
| Evaluator, invoker, output, retrieval | `audit()` inside the collector. Writes `qa/final-p4r/decision.json` once (CONFIRMED / REJECTED) |

### P4R5C

| Field | Value |
|---|---|
| Identity | `…/omega3:0.268590`. `final_p4r5c_shadow.py` `2dd7bf7d…` plus P4R's frozen files, `s14f_wu5c_fit.json` `cfc3bb0e…`. Unit `cbb-final-p4r5c-shadow` (3 minutes after P4R) |
| Frozen baseline | Same as P4R, plus `frozen_params.json` (k, ω, L) |
| T0 | 2026-12-05T00:00Z |
| Eligibility | Games after T0 that are in the P4R population and captured pre-tip |
| Counting unit | Settled played player-game |
| Target and deadline | 25,000 or 2027-02-15 |
| Stopping rule | Evaluate once, when its own terminal condition is reached **and** P4R's decision.json exists |
| Latest scheduled run | 12-05 23:43Z (success) |
| Latest successful receipt | audit.json 12-05 23:43Z, `terminal_condition_reached=false` |
| Next opportunity | 12-06 12:28Z |
| Counts | 37 games / 721 played player-games settled in the ledger; **0 missing**: all 70 eligible finals since T0 captured; 0 captures outside P4R |
| Evaluator, invoker, output, retrieval | `audit()` inside the collector. Writes `qa/final-p4r5c/decision.json` once |
| Dependence | CONFIRMED requires P4R CONFIRMED. A P4R5C terminal condition reached before P4R decides waits for the next run after P4R's decision.json appears |

### Handoff status

**VERIFIED for T1C, P4R and P4R5C**: frozen, collecting, automatic once-only evaluation, and a known output location.

**BLOCKED for TR**:
- there is no terminal evaluator;
- the terminal treatment of missing games is a PROTOCOL_GAP (§1C).

---

## 4. Risks recorded (no action taken)

1. **Release dependency.**
   - T1C and TR import production code from `/opt/sports-models/cbb-originator/releases/0f82c512…` (unit `PYTHONPATH`).
   - `cbb-prune-releases` is manual, with no timer. It keeps only `current`, `ROLLBACK_RELEASE` and `$R/KEEP_RELEASES`, which does not exist.
   - After any future deploy, 0f82c51 stops being the rollback, and a prune would then break both collectors.
   - **Deploy-checklist condition:** before any deploy that retires 0f82c51 as rollback, add `0f82c512b682568e71f6d63411d1c81bd3501ec8 T1C/TR collector PYTHONPATH until their decisions` to `/opt/sports-models/cbb-originator/KEEP_RELEASES`.
2. **Droplet resources at 01:1xZ.**
   - Disk free: 28 GiB (heavy-job gate 38.5 GiB).
   - MemAvailable: 3.5–3.8 GiB (gate 4 GiB).
   - Only light, read-only guarded units were run (`run-u-ft0c-*`, MemoryMax 1400M). No threshold was lowered.
   - A future TR evaluator is light, under 1 CPU-minute.
3. **TBD tips (cause A)** can remove late-scheduled games from production forecasts, and TBD counts are large for late-December and January weeks. This is the registered cutoff policy, not a defect.

---

## 5. Next event (registered decision triggers)

| Date | Event |
|---|---|
| ~2026-12-17 | TR reaches its 600th eligible final. **Nothing adjudicates it** without the owner handoff below |
| ~2027-01-11 | T1C reaches 1,500 finals (deadline 2027-02-15 23:59Z) and writes `qa/final-t1c/decision.json` |
| Early-to-mid January | P4R reaches 25,000 played player-games (deadline 2027-02-15) and writes `qa/final-p4r/decision.json` |
| Same or later run | P4R5C writes `qa/final-p4r5c/decision.json` |

All dates are estimates from scheduled tips.

---

## 6. Owner action: one approval handoff

**Approve the TR terminal disposition in §1C, preferably before ~12-17.** Proposed answer:

- **Primary:** gate on the live pairs within the first-600 population, with the 21 pre-install startup games excluded and listed.
- **Sensitivity:** S13 point-in-time reconstruction for those 21.
- **On disagreement:** DISCORDANT, and the owner decides.
- **Implementation:** a one-shot QA evaluator, prepared and synthetic-tested after approval, run once after the 600th final settles.

Not part of the handoff:
- `ce62581` (§2) is available for review. It is not needed for any test's validity, and deploying it needs separate CI and exact-SHA authorization.
- The release-retention condition (§4.1) applies only when a future deploy happens.

---

## 7. Files

**Scripts** (`closeout/scripts/`, sha256 prefix)

| File | Hash | Role |
|---|---|---|
| ft0c_reconcile.py | f4d90ed325034bb6 | TR startup and denominator reconciliation; 45-cohort production records |
| ft0c_snapstate.py | 2e02e7dc2ea12a09 | 45-cohort schedule state in each snapshot's state_version; recurrence count |
| ft0c_refresh_replay.py | 7bafbfbb4f4c33b8 | Replay of refresh selection with `never_forecast()` |
| ft0c_causes.py | f149a6a8c45b97ca | Mutually exclusive cause per game |

**Results** (`closeout/results/`): game ids, tips, states and statuses only. No player data, names or performance values.

| File | Hash |
|---|---|
| ft0c_reconcile.json | 0c03ee34b9fee308 |
| ft0c_45_detail.json | 71b77547bc01465a |
| ft0c_45_snapstate.json | 34a13048dd323924 |
| ft0c_45_snapstate_summary.json | 244bc60cca433b0c |
| ft0c_refresh_replay.json | 9c4ffe252a58f9f6 |
| ft0c_45_causes.json | 23388a34241278bb |

**QA patch:** `closeout/QA_refresh_newly_eligible.patch` (6915abcf620ee99e) = `ce62581`.

**Droplet copies:** `qa/s14-20261202/ft/closeout/`. The scratch directory is empty.

**This investigation is stopped.**
