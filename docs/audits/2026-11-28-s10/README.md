# S10 — Checkpoint A (Gates 1–3): production reconciliation, native hash-free player refit, RotoWire effects

Protocol `CBB-S10-CHECKPOINT-A-PROTOCOL-1` (`PROTOCOL.json`, frozen 18:55Z before any scoring; addendum_1 = post-hoc M1H).
Research only: no production, Droplet or Git-remote change. Scripts in `scripts/`, results in `results/`, large rows in
`data/qa/large/s10_work/` (gitignored).

## Gate 1 — production (read-only, 2026-11-28 18:34Z)
- Live `9f65e7f`, rollback `cae2a02`, `CBB_EXPECTED_COMMIT=9f65e7f`. Stage 07 `7d160b1` **NOT deployed**
  (`/root/cbb-s7-deploy.state` = NOT_DEPLOYED_WINDOWS_EXHAUSTED; blockers: free disk 40.4 GB < 41.34 GB gate, then
  `cbb-originator-quotes.service activating` ~12 min CPU per tick). Free disk now 38.7 GB (< gate).
- 11-28 morning chain all PASS (WF PROMOTED cbb-jm1-2026-27-20261128, peak 2.57 GB); exports, grades (11-26: 406W/346L/6 VOID), public QA PASS;
  RotoWire WEB enabled, last acquisition 18:00Z; WIZARDOFODDS_PUBLICATION=disabled.
- **Finding (information delivery):** before 11-26 most scoring runs carried NO RotoWire availability (`run_summary.availability = null`;
  e.g. 11-25: 27 runs without, 4 with). Point-in-time reconstruction finds 177 OUT / 211 GTD player-games knowable at the
  scoring instant; production rows carried 28 / 24. Ticks fixed by the 11-26 root-cause repair (shadow_tick.availability_inputs);
  morning INITIAL runs still lack availability on 9f65e7f (fixed in staged 7d160b1, Stage 5 C3).
- Harness: `scripts/s10_harness.py` (build / sim / report; common random numbers per game, cached per arm; game + date cluster bootstrap).

## Gate 2 — players (F2025 = development, F2026 = chronological but previously viewed; neither certifies)
Native refit (`s10_native_refit.py`, 34 s, 7.2 GB RSS): incumbent reproduction exact (coef diff 0.0 for F2024/25/26);
average-rank role feature changes 1.39 M of 3.23 M rows; rank coef minutes −0.48 → −0.68, participation −0.28 → −0.46.

| F2026, Δ vs A0 (95% game CI) | M1_RAW (native + B1) | M1 (+ chrono hooks) | S9C (frozen S9_CORE) |
|---|---|---|---|
| participation log loss | −0.0001 [−0.0002, −0.0000] | −0.0076 [−0.0083, −0.0070] | −0.0075 |
| cond. minutes CRPS | −0.0111 [−0.0124, −0.0096] | same law | −0.0144 |
| uncond. minutes CRPS | −0.0043 | −0.0471 | −0.0459 |
| COLD_NO_HISTORY cond CRPS / ll | −0.040 [−0.080, +0.001] / −0.0009 | −0.040 / **+0.0056 [+0.0034, +0.0079] FAIL** | **+0.258 / +0.0060 FAIL** |
| starters top-5 exact | (rank 19.6%) | 68.9% | 68.8% |
| 12 stats | 11 better, STL 0 | 11 better, STL 0 | 11 better, BLK 0 |
| ACCEPT (protocol) | **YES** (F2025 YES) | NO (F2025 YES) | NO |

Decision: **M1_RAW accepted** as the player minutes/means development champion (resolves the Stage 09 cold-start blocker:
the B2 unknown-role prior is dropped). M1 hooks rejected as specified (cold-start participation); post-hoc M1H (hooks off for
COLD_NO_HISTORY) passes on both seasons (F2026 ll −0.0078 overall, cold −0.0009 [−0.0015, −0.0004]) → shadow candidate only.
M2 joint allocator not attempted (REJECTED_CHALLENGER lineage; MARGINAL_PLAYER_FORECASTS_SUPPORTED; no team conservation claimed).
Remaining: return-from-absence conditional bias +0.82 → +0.59 min (still positive); bench cond bias +0.24; TOP5 variance ratio 1.04 → 0.96.

Roster coverage detector (`s10_roster_coverage.py`, fit F2024): AUC F2025 0.933 / F2026 0.839 (Nov 0.948 / 0.922);
at 5% FPR sensitivity 0.76 / 0.65; Brier 0.0133 vs climatology 0.0294 (F2025). Stage 09 rule flagged 1,469 for 255 hits.

## Gate 3 — RotoWire (2026-11-08 .. 11-27, 831 games, 38,572 candidate rows; PROTECTED → DEVELOPMENT)
936 events (713 snapshot / 223 news, 285 players, 89 UNMATCHED identity); no silent-healthy mappings. Status per row =
production `rotowire_feed.player_state` at the scoring instant (indexed as-of lookup verified exact on 38,572/38,572 rows,
22 s vs ~15 min). Newton MLE = scipy L-BFGS-B to 1.5e-8 on 168 interior fits (55 separation fits at the ±12 bound).

| status (H_RUN) | player-games | players | play rate | mean p_base | δ MLE (SE) | chrono Δ log loss (95% CI) | disposition |
|---|---|---|---|---|---|---|---|
| OUT | 177 | 68 | 0.017 (3) | 0.174 | — | — | deterministic 0 kept |
| LONG_TERM_OUT | 90 | 22 | 0.000 | 0.099 | — | — | deterministic 0 kept |
| GTD | 211 | 96 | 0.175 | 0.230 | −0.86 (0.28) | −0.030 [−0.084, +0.034] | estimated, INCONCLUSIVE chrono |
| UNKNOWN (conflict) | 170 | 61 | 0.641 | 0.642 | −0.01 (0.21) | +0.019 [−0.013, +0.054] | 0 (no effect) |
| NOT_LISTED (dropped off list) | 103 | 42 | 0.748 | 0.707 | +0.35 (0.30) | **+0.055 [+0.018, +0.099]** | reject shift; NO_REPORT semantics |
| QUESTIONABLE / DOUBTFUL / ACTIVE / RETURN | 11 / 6 / 9 / 5 | — | .73/.67/.67/.60 | — | SE ≥ 0.9 | n.s. | INSUFFICIENT_IDENTIFICATION |
NO_REPORT baseline by miss streak: calibrated (0: .880 vs .889; 1: .380 vs .388; 2–3: .055 vs .090 over-forecast; 4+: .012 vs .015).
