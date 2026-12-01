# S12 results: P2 and team-rating T1-T4 (2026-12-01)

Protocols: PROTOCOL_S12.json (A2: R_P2), PROTOCOL_S12_T.json (frozen ed4b974 before any T computation).

## GSP incumbent cache recovery
The pruned `gsp_20261130` cache was rebuilt with the unchanged GSP frame/incumbent scripts (`gsp/`). It took 37 s on the Droplet, with no model or historical rebuild: 18,515 point-in-time incumbent 1.3.0 predictions (2024-2027) and 15,119 for 2021-2023.
Check against the published GSP incumbent-minus-close gaps (`results/gsp/reconstruction_check.json`):

| | margin, rebuilt | margin, GSP | total, rebuilt | total, GSP |
|---|---|---|---|---|
| 2024 | +5.88 | +5.92 | +8.81 | +8.17 |
| 2025 | +9.09 | +9.12 | +9.57 | +9.53 |
| 2027 (n 1,075; now 3 fewer lines) | +14.42 | +14.47 | — | — |

Line counts are identical: 5,302 / 5,429 / 1,078.

## R_P2, on-court shot usage (F2025, vs R_RD)
REJECTED_BY_PREREGISTERED_STATISTICAL_GATE. The PTS CRPS delta is +0.01407 [+0.01078, +0.01742] and PRA is +0.01092 [+0.00743, +0.01441] (worse).

## T challengers: P1 screen on point predictions, Δ squared error vs the incumbent (date-block bootstrap 95% CI)

| | 2024 ΔseM | 2024 ΔseT | 2025 ΔseM | 2025 ΔseT | 2026 ΔseM / ΔseT | 2027 ΔseM | P1 |
|---|---|---|---|---|---|---|---|
| T1 Student-t ν=16 (target total) | +0.01 [−0.21, +0.23] | **−0.50 [−0.82, −0.21]** | +0.36 [+0.14, **+0.58**] | **−0.31 [−0.64, −0.002]** | +0.32 / −0.53 | −0.25 | FAIL: margin UB 0.58 > 0.5 |
| T4 team HCA k=400 (target margin) | **−0.06 [−0.09, −0.03]** | 0 | +0.002 [−0.03, +0.04] | 0 | −0.01 | −0.02 | FAIL: 2025 UB > 0 |
| T2 persistent absences β=3.25 (se 1.42) | +0.03 [−0.11, +0.19] | 0 | −0.06 [−0.20, +0.06] | 0 | −0.02 | 0 | FAIL |

- **T1 estimation (2022-23 SSE):** ν=16 was best. Total SSE improves by 2,714 (−0.24/game), but margin SSE worsens by 2,059.
- **T4 estimation:** every k is worse than k=∞ (the incumbent); k=400 is +14.6 SSE.
- **T2:** only about 1.4% of games carry a nonzero absence signal.
- **T3 shot-location luck:** not executed. Production ingests no shot events, so a pass could not be integrated (integration-blocked).

Mechanism retained: T1 robust weighting improves totals in 2024, 2025 and 2026 (all three CIs < 0), consistent with the GSP DSS1R finding. A total-only robust update would be a new hypothesis informed by 2024-25 data. It needs fresh prospective evaluation and was not run.

## Game calibration, 2027 live (incumbent PMF via the production joint, n 1,292)
- Interval coverage: margin 0.805 at 80% and 0.894 at 90%; total 0.814 and 0.905.
- CRPS: margin 7.02, total 9.72.
- At market lines:
  - ATS: mean p 0.496, hit 0.484, calibration slope −0.40.
  - O/U: mean p 0.484, hit 0.491, slope 0.29.
- No discrimination against the market and no recalibration warranted. Market superiority is not established.
