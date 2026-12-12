# CBB closeout candidate (2026-12-12)

**Status: NOT DEPLOYED.** Deploying it requires the owner's explicit go on the exact SHA. Production stays `0ac4618`
(rollback `5864d2e`).

This candidate is a child of `51b3782` (public pages V2, undeployed), which is a child of `12862f4` (reporting
recovery plus the dormant publisher, undeployed). Deploying it therefore also ships those two commits. Publication
stays disabled: the publisher is dormant and its unit is not installed.

## What it changes

**No predictive mathematics changes.** No price, PMF, Board, Grade or public field changes; there is no refit, no new
provider call and no new timer.

| Change | Where | Production effect |
|---|---|---|
| `GTD_SHADOW_GATE_V1` pre-declared (2026-12-12T05:30:00Z) | `docs/governance/GTD_SHADOW_GATE_V1.json` | none (protocol) |
| Prospective GTD evaluator. It scores the frozen GTD shift (−0.86, already persisted as `p_play_shadow_s10`) against the priced `p_play`, with game-clustered SEs, and writes a single-look decision once. It uses only snapshots executed strictly before the game's own cutoff, so no post-cutoff or reconstructed snapshot counts. | `cbb_platform/prod/gtd_shadow.py` | read-only |
| The daily selection audit also runs the GTD evaluator and the S12 P1 lineup-reliability monitor. That monitor had no caller before, so it never ran. Each monitor is failure-isolated. | `selection_audit.monitors` → `audit/selection/{gtd_shadow/, lineup_reliability.json, monitors.json}` | read-only, within the existing unit's sandbox (writes only under `audit/`) |
| Game-clustered (CR1) SEs are added beside the iid SEs in every selection-audit metric. They are reporting only. The pinned `PROPOSED_VALIDATION_GATE_V1` definition and hash are unchanged and still use the iid SEs. | `selection_replay._paired`, `cluster_se` | report fields only |
| MCAL-1 frozen, dormant module, bit-identical to the running shadow evaluator. `ENABLED = False` and no module imports it. | `cbb_platform/prod/mcal1.py` | none |

## Not included, and why

- **`ce62581` (refresh forecasts newly eligible games):** superseded by live `5864d2e`, which says so explicitly in
  its commit message. It has been in production since 12-07, and nothing is missing since 11-30.
- **MCAL-1 wiring:** the protocol was fitted and is evaluated on each evaluation's own best-offer book de-vig, while
  the Board prices every book. The market reference for multi-book pricing is an open design decision; see the
  `mcal1.py` docstring.
- **RB1 roster bridge:** shadow, and its gate is INSUFFICIENT. It stays in the local WIP commit `237d862`.
- **Operations documents that name hosts, accounts or web paths** (the Miro handoff, decisions, release matrix): they
  stay outside this public repository.

## Evaluation schedules

All are preserved unchanged. The candidate adds no timer and edits no QA unit.
