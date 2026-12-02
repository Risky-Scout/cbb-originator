# S14 results: P5 shot-location-based PTS and FG3M rates (2026-12-02)

**Protocol.** `PROTOCOL_S14_P5.json`, frozen at 1828548 (2026-12-02 04:32:55Z) before any P5 extraction, fit or metric. Scripts at dc570da.

**Verdict: REJECTED_BY_PREREGISTERED_GATE on F2025 for both PTS and FG3M.** P5 makes both target stats significantly worse than the incumbent R_RD (production 0f82c51).

## Feed determination (precondition)

The existing CBBD subscription serves 2026-27 shot data. One probe of `/plays/game/375503` returned 170 shot rows with range, x/y, shooter and made, on 22 KB. The only production gap is that `plays/game` is missing from the `cbbd_acquire` allowlist. That gap is a code change, not a data limitation.

## Implementation

**Data.** One compact Mac extract: 472,848 player-games for 2022–2025, with attempts and makes in five zones (RIM, SHORT2, MID2, CORNER3, ABOVE3), 6 MB. It ran in 1.1 s with 730 MB peak, single-threaded.

**Fit** (2023–2024 only; no fit on F2025):

| Zone | RIM | SHORT2 | MID2 | CORNER3 | ABOVE3 |
|---|---|---|---|---|---|
| shrinkage k (attempts) | 55.5 | 126.5 | 169.6 | 489.8 | 508.7 |

- **PTS exponent:** ω_PTS = 0.825 (n 200,432), estimated against the raw-rate proxy.
- **FG3M exponent:** ω_FG3M = 0.817 (n 162,619), estimated against the same proxy.

**F2025 factors** (257,828 harness rows):
- **PTS factor:** mean 1.010, sd 0.063, 5–95% range 0.92–1.14; 60% of rows adjusted.
- **FG3M factor:** mean 1.021, sd 0.097, 5–95% range 0.88–1.25; 49% of rows adjusted.

**Harness.** The S12 harness was used unchanged, with common random numbers.
- **CRN pre-check:** 25 re-simulated R_RD games reproduce `eval_F2025_R_RD` exactly (max abs diff 0).
- **Merge check:** every unchanged stat is identical (diff 0).

## Results

The table shows P5 minus R_RD, ΔCRPS on played rows (positive = worse), with the game-bootstrap 95% CI.

| Subset (played rows) | PTS | FG3M | PRA | PA |
|---|---|---|---|---|
| **overall (112,897)** | **+0.00542 [+0.00389, +0.00703]** | **+0.00089 [+0.00050, +0.00126]** | +0.00384 [+0.00227, +0.00548] | +0.00507 [+0.00354, +0.00663] |
| top-5 minutes | +0.00736 [+0.00443, +0.01046] | +0.00159 [+0.00076, +0.00232] | +0.00433 | +0.00651 |
| rotation 6–8 | +0.00188 [−0.00128, +0.00520] | +0.00020 [−0.00049, +0.00090] | +0.00106 | +0.00166 |
| bench 9+ | +0.00551 [+0.00388, +0.00725] | +0.00047 [+0.00013, +0.00082] | +0.00528 | +0.00572 |
| cold, no history | 0 | 0 | 0 | 0 |

Levels: PTS 2.683, FG3M 0.422. Both primary upper bounds are > 0, so both target stats fail.

## Diagnostic (post hoc, not a gate, not usable for adoption)

Among adjusted F2025 rows, realized / native (minutes-scaled) by factor quintile:
- **PTS:** 0.948, 1.000, 1.003, 1.008, 1.035.
- **FG3M:** 0.953, 1.015, 1.049, 1.074, 1.133.

The zone shot-quality signal is real and points the right way. The best exponent against the native mean is about 0.5, not 0.82. The proxy-calibrated exponent over-corrects a native engine that already partly regresses shooting.

**Possible next protocol** (not run, needs an owner decision): calibrate ω against native out-of-sample predictions on a season other than the evaluation season. Only F2026 has native predictions besides F2025, and it has no shot rows. That would need 2025-26 play-by-play through the lockbox opening protocol (about 300 CBBD calls), then a cross-fit (ω on F2026, evaluated on F2025, and the reverse). Exponent 0.5 above was read on F2025 and must not be used.

## Resources and cleanup

- **Droplet:** bounded transient units (1200M, Nice 15, idle I/O, production paths read-only), started 04:36Z, outside production windows. Fit, factors and CRN check took 71 s; three simulation chunks took about 7 min each.
- **Removed after the evaluation:** research venv (455 MB), P5 evaluation, factor and extract files. Kept: S12 GSP cache and R_RD evaluations.
