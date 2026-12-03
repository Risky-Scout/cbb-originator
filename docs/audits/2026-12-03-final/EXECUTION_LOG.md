# Final Completion Mandate — execution log, deviations and incidents (2026-12-03)

Times UTC. Facts only; every item is also reflected in docs/operations/CBB_ORIGINATOR_FINAL_PRODUCTION_READINESS.md.

## Deviations (research discipline)

| # | When | What | Effect | Handling |
|---|---|---|---|---|
| D1 | 07:28:11–07:28:31 | The WU5-C waiter captured an empty PID (the T1C chain had `exec`'d into final_run.sh), so `wu5c_fit` (~20 s, protocol-frozen, F2025-only) overlapped the T1C production-PMF step. | Two research units ran concurrently for ~20 s (one-workload rule). No production unit active; the WU5-C fit itself is unaffected (deterministic, frozen protocol, written before any F2026 metric). | The P5C sim unit that had just started was stopped (run-u43346) before writing any part file; the simulation was re-queued behind the correct PID. |
| D2 | 09:01–09:35 | The P4R fit exceeded its declared 15 CPU-min budget and was killed by RuntimeMaxSec (2040 s) after 4 of 5 lam_gamma grid fits; cause: `allocate()` called `np.unique` on string team-game ids per objective evaluation and the fit carried statically protected rows. | No result used from the killed run (log kept: results/final_p4r_run1.log). | Computational fix only (integer team-game codes; statically protected rows dropped from the fit, which is exact because they have zero weight and are excluded from every team sum); the synthetic allocation test was re-run (max residual 5.8e-15), the full fit was re-run from scratch (2.7 min, 0.051 s per objective evaluation) and the self-test was re-run before simulation. Specification unchanged. |
| D3 | 05:55–06:30 | Acquisition run 2 hit its 600-call cap with 1,807 games missing (the /plays/date endpoint omits ~39% of games). | No data retained beyond compact part files. | Amendment A2 (116ed67) declared before any WU5-C metric: /plays/team greedy cover (258 calls). |

## Incident (P0 model isolation)

**I-1, 2026-12-03 ~09:38Z.** While clearing my own failed research unit (the killed P4R fit), a bare `systemctl reset-failed`
(no unit names) was run as root. It cleared the *failed* state markers of every failed unit on the host, including units
of other models: massey-cycle@daily-local, massey-health, massey-shadow (Massey), nba-performance,
nba-prop-forecast-preflight, nba-prop-forecast-verify, nba-prop-t20, nba-weekly-report (NBA), and CBB
cbb-originator-availability@10:00 / @16:00. No unit was started, stopped, restarted, reconfigured or deleted; no file,
timer, credential or process of another model was touched; the journals retain every failure. Consequence: any
monitoring that reads `systemctl --failed` for those models under-reports until their next failure. The markers cannot be
restored. Prevention: never run host-wide systemctl state commands; name exact `run-uNNNN.service` units only.

## Production observations (not caused by research)

* Defect D-1 (availability Phase B watchdog): 2026-12-02 15:00Z and 21:00Z refreshes aborted at the 1,800 s watchdog
  (PHASE_B_WATCHDOG_ABORT; each consumed a full core for 30 min, i.e. not CPU-starved). Phase B time ≈ forecast fixed
  overhead ~300 s + ~13 s per affected game + exports 210–360 s (growing with the season). Stack dumps: forecast still in
  `pmf_evidence.from_run` at 1,500 s; exports in `game_quotes.closing` (per-row lambda over ~1.04 M quote rows, ~10 s).

## Later events (2026-12-03 afternoon)

* Wait-loop defect: a local wait loop used `pgrep -f chain_d1c.sh`, which matched its own command line and never exited. It was
  stopped locally; no remote process remained. Rule: no `pgrep -f`/`pkill -f`; use PIDs and `kill -0`.
* The research start guard deferred work behind NBA jobs (nba-prop-daily, weekly_performance), the walk-forward run, the morning
  forecast and the production windows, as designed.
* 16:39–16:41Z: the D-1 Grades identity runs (one core, 1,400M) overlapped the P4R shadow collector's first timer run (~3 s,
  read-only). Both are light. The guard checks only production units, not the research shadow timers.
* P4R shadow service: `RuntimeMaxSec` has no effect on Type=oneshot, so it was replaced by `TimeoutStartSec=900` before T0. The
  frozen hash manifest was updated. (The T1C service has the same no-op line; its 600 s bound is not enforced. Its runs take
  about 30 s. It is left unchanged because it is frozen after T0.)
* Cleanup: see the readiness report §D.2.

## Deployment and P4R5C setup (2026-12-03 evening, owner authorization)

* 21:29–21:47Z: f6f0937 deployed (receipt results/final_d1_deploy_receipt_and_script.txt). Rollback 0f82c51; ab4017e pruned.
  My own failed research transient units (run-u43529/43530/43626/43651/43687/43692) were cleared by exact name only.
* 23:00Z: first natural refresh on f6f0937 PUBLISHED (Phase B 695 s). The morning verifier is scheduled (scripts/cbb-final-d1-verify.sh).
* P4R5C:
  * The first backfill attempt made 8 calls. The increment `core.teams` holds only 12 new teams, so D-I teams had no name; the
    script was fixed to use the frozen history core.teams.
  * The second backfill made 260 calls (two 502s) and covers 1,694 of 1,781 finals.
  * Freeze, selftest, replay, timer enabled.
  * During the first attempt an output filter on "key" hid a traceback line, so stdout filters now match only secret-bearing patterns.
* 23:27Z: the market-relative deficit directive was received TRUNCATED (it ends at §15, "Report: - Number"; no termination marker).
  It was saved verbatim as received. New research is held until the full text arrives.
