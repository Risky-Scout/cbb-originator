# TR terminal evaluator: arming record (2026-12-06)

**Scope:** the owner's 2026-12-06 approval covers the evaluator only.

**Rule:** `AMENDMENT_TR_TERMINAL_20261206.json`, committed in **9255aba** before any evaluator code was written and before any TR performance value was computed.

**Evaluator:** `scripts/s14_tr_evaluate.py` (sha256 `db963447c13ba157…`), committed in **fdb2ab4**.
- Synthetic tests: `scripts/test_s14_tr_evaluate.py`, **29 passed**, synthetic data only.
- Coverage:
  - production windows;
  - cohort ordering and tie-break;
  - the 600-final, earlier-non-final, cancelled and 72 h-stale rules;
  - the decision mapping;
  - the frozen `s12_t.boot` gate (pass, fail, point ≤ 0 with UB ≥ 0);
  - integrity blockers I1–I6;
  - end-to-end NOT_READY (no metric, reconstruction not called), DEFERRED, PASS once-only (second run ALREADY_DECIDED, file unchanged), live fail, reconstruction raising / not reproduced / failing gate (all INCONCLUSIVE), and a post-startup miss (BLOCKED).
- A bug found by the synthetic tests was fixed before arming: mixed ISO-8601 timestamp formats in the ledgers.

## Droplet

| Item | Value |
|---|---|
| Script | `qa/s14-20261202/scripts/s14_tr_evaluate.py` |
| Output directory | `qa/s14-20261202/tr_eval/` (`FROZEN_SHA256SUMS`: evaluator, collector, s12_t.py, service and timer; all OK) |
| Service | `cbb-s14-tr-eval.service`: oneshot, user cbb-originator, PYTHONPATH release 0f82c51 (same as the TR collector) |
| Sandbox | ReadOnlyPaths=/var/lib/sports-models; ReadWritePaths=tr_eval only; MemoryMax 1000M, no swap, CPUQuota 100%, Nice 15, idle IO, TimeoutStartSec 1800 |
| Timer | `cbb-s14-tr-eval.timer`: OnCalendar 00:05 and 14:05 UTC, Persistent=false. Enabled and active; next run 2026-12-07 00:05 UTC |
| Preflight, 18:36Z | 21 of 21 startup finals reconstructed from F20261201T114307Z (pre-tip). State S20261201T075109Z verified by its manifest sha256. Incumbent reproduced for all 21; `verified: true`. No values, outcomes or metrics recorded. |
| First trigger run, 18:36:50Z (manual start of the unit) | `Result=success`, NOT_READY / FEWER_THAN_600_FINALS: 239 finals, 217 with a live prediction, 0 unsettled, 22 without a live prediction |

## Finding on arming: post-startup misses

The collector audit at 12-06 18:30Z lists **8 missing ids outside the documented startup window**:

| Game | Tip | Status |
|---|---|---|
| G-4c048b1c48c8e8f9 | 12-06 00:30Z | Final, in the population |
| G-4d56e3181e30599e | 12-06 18:00Z | Not yet final |
| G-0def0ca33a7dabf1 | 12-06 18:00Z | Not yet final |
| G-5027e1e3d4bf9d26 | 12-06 18:00Z | Not yet final |
| G-9eb779041e7d6e3f | 12-06 18:00Z | Not yet final |
| G-1f7eb772b86c89e0 | 12-06 18:00Z | Not yet final |
| G-7002cb9d84ab3e45 | 12-06 18:00Z | Not yet final |
| G-858098aeb6d90924 | 12-06 18:00Z | Not yet final |

- None has a production `game_pmfs` row. The collector predicts only games in production snapshots.
- The 12-06 production morning had no INITIAL snapshot:
  - PREP was OOM-killed (2 attempts);
  - WALK_FORWARD passed under recovery;
  - INITIAL_FORECAST exited 75 and is NOT_STARTED;
  - HEALTH timed out;
  - the 10:00 ET refresh failed (exit 1) and the 13:00 ET refresh was OOM-killed.
- The refreshes forecast only games whose availability changed: 20 and 12 games.

Under the approved rule, any of these games that reaches the first 600 is blocker **I1**. TR therefore can no longer be confirmed automatically: the best possible outcome is BLOCKED_RETAIN_INCUMBENT, pending owner review. A live failure still gives REJECTED_RETAIN_INCUMBENT.

Nothing in production was changed under this approval.
