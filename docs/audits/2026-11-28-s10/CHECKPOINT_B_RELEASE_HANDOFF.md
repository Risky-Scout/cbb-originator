# S10 Checkpoint B — release handoff

Candidate: **`3821e34cbacb446853d621cd4cf78049f5e50418`** on `release/s10-checkpoint-b-20261129`, production CI 46302515075 green; local full suite 1,868 passed / 1 environmental failure (owner file outside the project). Tree sums: `candidate_3821e34cbacb446853d621cd4cf78049f5e50418.sha256sums` (1,088 files). Deploy 3821e34 itself (later docs-only commits change the tree).
Base: `5732b2a` (2 h / hourly run-scratch retention), which contains live `7d160b1`. Droplet untouched during Checkpoint B
(live `7d160b1`, rollback `9f65e7f`).

## What ships

| Component | Status | Evidence |
|---|---|---|
| Hash-free role rank (average rank of tied blocks, no id tiebreak), train = serve | ON (`role_rank.ENABLED`) | Checkpoint A Gate 2 (M1_RAW accepted F2025 + F2026); `tests/test_role_rank_hash_free_sql.py` |
| B1 positive-support minutes law (supersedes PS2) | ON (`minutes_b1.ENABLED`) | Checkpoint A; bit-identical to the harness law |
| D5 NB dispersion multiplier REB 2.0, AST / FG3M / STL / BLK 1.5 | ON (`dispersion_d5.ENABLED`) | Gate 5, `results/ckb_gate5_report_prodvec.json` |
| INELIGIBLE → unavailable (P(play) 0) | ON | Gate 3 |
| GTD logit −0.86 | **SHADOW only** (`p_play_shadow_s10`; official P(play) unchanged) | owner decision 2026-11-29 |
| ROSTER_COVERAGE_RISK game disposition | ON, priced, never actionable | AUC 0.93 / 0.84 |
| Indexed as-of RotoWire state (`rotowire_feed.StateCache`) | ON | exact equality with per-query lookup |
| Hourly run-scratch retention (2 h verified, 8 h incomplete) | ON (from `5732b2a`) | storage directive |
| One reviewed RotoWire alias (20446 Will Berg → William Berg) | ON | evidence in the alias file |

Engine `JM1_FINAL+RA2V1[AST,FG3M,STL,REB]+D5+PTSC1[0]+TOVT1+DEV1+CTX1+PI2+B1#866789e4cfa9`; pre-context tag
`f37981890ea0` → the CTX1 ledger rebuilds once on the first run after activation (expected, consistent incumbent).
`cbb_platform/stage3` is unchanged (lockbox freeze); the Stage 3 closure digest is unchanged, so the walk-forward
feature cache is not invalidated.

## What does not ship (and why)

| Item | Decision |
|---|---|
| Gate 4 RFA1 return-from-absence | REJECTED: returner bias +0.59 → +0.28 min but conditional CRPS unchanged (pre-registered rule) — shadow comparator only |
| Gate 4 RPL1 replacement minutes / OPP1 STL | REJECTED (target cell inconclusive, COLD_NO_HISTORY protection fails) |
| Gate 6 game variance refit | not adopted (margin slightly better, totals worse, total tau at bound) |
| Gate 6 market-independent mean calibration | REJECTED (margin / total CRPS inconclusive on 2026-27) |
| Game availability bridge gamma 0.3 | UNSUPPORTED (no historical availability exposure) → SHADOW only |
| Raw-cache gzip, skip-unchanged PMF / export | deferred: ≥ 6 direct readers of `prod/cache/raw` do not read `.gz`; the export skip touches the quote-tick write path |
| Historical state-version dedup (5.85 GB) | not attempted (no proven lossless migration) |

## Scoreboard (development evidence; nothing here is certification)

| Comparison | Population | Result |
|---|---|---|
| M1_RAW vs corrected incumbent A0 (minutes, participation) | F2026 (2025-26, chronological) | SUPERIOR: cond. minutes CRPS −0.0111 [−0.0124, −0.0096], uncond. −0.0043, ll −0.0001; COLD cond. −0.040 |
| D5 vs M1_RAW, per stat | F2026 | SUPERIOR REB, AST, FG3M, STL, BLK; NONINFERIOR (unchanged) PTS, TOV; combos PRA / PR / PA / RA / STOCKS SUPERIOR |
| Candidate player stats vs matched sportsbook market | 2026-27 listed lines | NOT_EVALUABLE for the candidate (no candidate forecasts at listed lines yet; the incumbent was INFERIOR / overconfident in Stage 08, slope 0.38). Requires prospective SHADOW at quoted lines |
| Game model vs market | 2026-27 (986 games) | INFERIOR at listed spreads (Stage 08 ΔBrier +0.0191; model-vs-close disagreement anti-predictive, slope −0.33 in the Gaussian proxy). Unchanged by this release |

**Wagering / publication:** actionability is not validated (`ACTIONABILITY_VALIDATED = False`); WizardOfOdds publication
stays disabled (preflight refuses any other value). The public contract `CBB_PUBLIC_DATA_CONTRACT_V1` is unchanged and
tested; turning publication on is a separate owner sign-off.

## Guarded Droplet activation (when the owner releases it)

Preconditions: production CI green on the candidate head; `7d160b1` has completed a natural morning INITIAL; free disk
≥ 41,339,060,224 B; no other `releases/*.tmp`.

1. Stage the tree (local): `git archive <sha> | gzip -1 | ssh root@143.198.43.248 'mkdir -p /opt/sports-models/cbb-originator/releases/<sha>.tmp && tar -xz -C /opt/sports-models/cbb-originator/releases/<sha>.tmp'`,
   then on the Droplet write `audit/<stage>/candidate_<sha>.sha256sums` (`find . -type f -print0 | sort -z | xargs -0 sha256sum`) and compare it with the same listing built locally from `git archive`.
2. Pre-validate without swapping (root):
   `T=/opt/sports-models/cbb-originator/releases/<sha>.tmp; (cd $T && find . -type f ! -name '*.pyc' -print0 | sort -z | xargs -0 sha256sum) > $T.sha256sums`
   `systemd-run --pipe --wait --collect -p EnvironmentFile=/etc/sports-models/cbb-originator.env $(cat /root/cbb-unit-env.args) /usr/bin/env CBB_APP_ROOT=$T CBB_EXPECTED_COMMIT=<sha> $T/deploy/droplet/bin/cbb-originator-run preflight`
   → must print `PREFLIGHT OK: commit <sha>`; then `rm $T.sha256sums` (cbb-deploy-release writes the final manifest) and confirm `find $T -name '*.pyc' | wc -l` = 0.
3. Activate with the W3c pattern (`/root/cbb-s7-deploy-w3c.sh` with `S` / `EXPECT_CUR` / `SUMS` set to the new
   candidate and the current release): one bounded window, CBB writer lock held non-blocking through swap / units /
   preflight, preflight run as a fresh transient unit (re-reads the env file after the `CBB_EXPECTED_COMMIT` edit, plus
   the unit `Environment=` from `/root/cbb-unit-env.args`), automatic rollback to the current release on any preflight
   failure, rollback-tree verification, release prune. Launch: `systemd-run --unit=cbb-deploy-<short> --collect -p RuntimeMaxSec=3900 /bin/bash /root/<script>`.
4. Verify: `current` → new sha, `ROLLBACK_RELEASE` → `7d160b1`, `CBB_EXPECTED_COMMIT` → new sha; `cbb-originator-retention.timer`
   shows hourly `:45` (units installed + daemon-reload by `cbb-install-units`); the first quote tick finishes clean; the
   first scoring run logs the CTX1 ledger rebuild and engine `…+D5+…+B1#866789e4cfa9`; `model_inputs` carries
   `p_play_shadow_s10`.
5. Retention vs writer lock: the hourly retention unit takes only the CBB writer lock (never the heavy lock); if a tick
   holds it, retention waits within its budget or exits 75 and runs at the next :45 — no contention with the morning
   deadline beyond that.

Rollback: `cd /opt/sports-models/cbb-originator && ln -sfn releases/7d160b1c7c5a02db834793954924c4ff240a0690 current.new && mv -T current.new current`, restore `CBB_EXPECTED_COMMIT`, preflight (fresh unit as above).
