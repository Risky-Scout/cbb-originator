# S13 results: T3, T5, T2R and TR (2026-12-02)

**Protocol.** `PROTOCOL_S13.json`, frozen at e921801 (2026-12-02 00:55:54Z) before any extraction or metric. Amendment A1 was frozen at 679323b (01:10:40Z) before any amended metric.

**Baseline.** The incumbent 1.3.0 point-in-time walk from the S12 GSP cache, read-only.

**Screen.** The S12 point-prediction screen: challenger minus incumbent squared error, with a 95% date-block bootstrap. Values below are given as point [lower bound, upper bound].

**Gate.** GSP P1 needs both evaluation seasons' upper bounds below 0 for the target component, and the other component at most +0.5.

## Production

**Deploy.** 0f82c51 (S12 R_RD) went live at 2026-12-02 01:07:04Z under the owner's exact-SHA authorization, via `/root/cbb-s12-deploy.sh`.
- Receipt: `audit/s12-20261201/deploy_receipt.jsonl`. Preflight was OK.
- Rollback ab4017e: checksum tree verified OK.
- 486dc34 pruned.

**First natural run: R20261202T011010Z.**
- `code_commit` = 0f82c51.
- R_RD enabled. It adjusted 1 team: 19 players, 19.0 lost minutes, 10.06 added expected minutes.
- Model source OK; 256 valid quotes; unit exit 0.
- The first daily model built on 0f82c51 is the 12-02 11:10Z morning chain.

## T2 determination

S12 T2 estimated one scalar on a box-score game score for players absent from the previous game. It estimated no player's on-court offensive or defensive contribution. The untested mechanism is completed here as T2R (RAPM).

## Results

| Challenger | Target | Evaluation season(s) | dseM | dseT | Verdict |
|---|---|---|---|---|---|
| **T3**: shot luck, β = −0.0742 (se 0.0113) | margin | 2024 | −0.199 [−0.586, +0.188] | 0 | **FAIL P1** (upper bound > 0 in both seasons) |
| | | 2025 | −0.160 [−0.589, +0.241] | 0 | |
| **T2R** declared: share ≥ 0.15, a_o −0.45 (0.72), a_d −0.42 (0.80) | margin | 2025 | −0.012 [−0.088, +0.059] | −0.049 [−0.157, +0.059] | **FAIL** |
| **T2R A1**: share ≥ 0.075, a_o 0.09 (0.22), a_d 0.52 (0.23) | margin | 2025 | +0.020 [−0.185, +0.260] | −0.083 [−0.345, +0.205] | **FAIL** (AMENDED_POST_HOC) |
| **T5** declared: later-window RotoWire OUT | margin | 2027 (729 games with a snapshot) | 0 | 0 | **NO_ADJUSTMENTS** |
| **T5L A1**: latest pre-tip snapshot | margin | 2027 (9 games affected) | +0.009 [−0.002, +0.023] | +0.027 [−0.036, +0.097] | **FAIL** (AMENDED_POST_HOC) |
| **T5I A1**: INITIAL snapshot | margin | 2027 (2 games affected) | +0.001 [−0.000, +0.005] | +0.005 [0.000, +0.013] | **FAIL** (AMENDED_POST_HOC) |
| **TR**: totals-only robust, ν = 8 | total | 2024 | 0 | **−0.705 [−1.212, −0.227]** | **FAIL P1** (2025 upper bound > 0) |
| | | 2025 | 0 | −0.324 [−0.878, +0.201] | historical = EXPLORATORY |
| | | 2026 | 0 | −0.727 [−1.255, −0.220] | |
| | | 2027 | 0 | −0.732 [−2.02, +0.518] | |

No challenger passed the P1 screen. Nothing was PMF-scored, nothing was integrated, and no successor SHA is proposed. The Holm correction is moot.

## Findings

**T3.** Season-to-date shot-luck regresses as expected (β < 0, about 6.5 standard errors from zero). The margin gain is small (about −0.2 MSE) and not distinguishable from zero in 2024 or 2025. It also cannot be evaluated after 2025: the lockbox has no 2026 shots, and production ingests none.

**T2R.**
- Valid on-court data exists only for 2024–2025. The fits used 6,852 players and 684,696 stint rows; λ = 1000 sits at the grid's lower edge.
- Under the declared rule only 0.7% of team-games carry a valued absence.
- Under A1 the defensive-absence coefficient is positive (0.52, se 0.23) and improves totals in-sample in 2024 (−0.33). It does not carry over to 2025.
- It cannot be integrated: production ingests no on-court data.

**T5.**
- **Coverage.** The production snapshots hold 721 pre-tip OUT-class rows on 202 games. Most OUT players are long-term absentees with no recent minutes, which the team ratings already reflect.
- **Declared rule.** The share rule was copied from S12 T2 (about 30 minutes a game) and admits none of them. Under A1 (about 15 minutes a game), 9 games are affected at the latest pre-tip snapshot and 2 at INITIAL.
- **Effect.** Both A1 effects are slightly harmful.
- **Market.** Later-window news is not a measurable game-level edge on this sample. That is consistent with the GSP finding that the market prices it.

**TR.**
- **History.** Totals improve in all four seasons (point estimates −0.32 to −0.73), but P1 fails because the 2025 upper bound is +0.201. The ν = 16 run (S12 T1) had a 2025 upper bound of −0.002.
- **Status: PENDING_PROSPECTIVE.** TR's protocol defines the decisive test on the first 600 2027 games tipping after 00:55:54Z. A fresh incumbent and ν = 8 walk over the extended frame will produce it, around late December.

## Notes

- The first T5 run (in `run.log`) read snapshots from before the declared 11-11 window. It was discarded and rerun with the declared filter (`run2.log`); both runs produced zero adjustments.
- Resources:
  - **Mac:** DuckDB single-threaded, at most 1.5 GB resident. Extracts took 0.4 s, 0.1 s and 11 s; the RAPM steps 14 s and 23 s.
  - **Droplet:** transient units with 1,200 MB memory, 50% CPU, nice 15, idle I/O, and read-only production paths. The longest step was 1 minute.
