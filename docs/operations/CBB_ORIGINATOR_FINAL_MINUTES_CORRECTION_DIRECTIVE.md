# FINAL PLAYER-MINUTES CORRECTION — CONSTRAINED GAME-SCRIPT ALLOCATION

This instruction supplements the existing Final Completion Mandate and mandatory P0 no-rebuild and model-isolation addendum.

Do not interrupt, restart or duplicate the active T1C and WU5-C computation chains.

Queue this correction within the already authorized final integrated player-model candidate. Do not create another research stage.

## 1. AUTHENTICATED PROBLEM

WU4-C demonstrated statistically significant improvements on F2026:

- Conditional minutes CRPS: −0.00829.
- Unconditional minutes CRPS: −0.00300.
- PTS CRPS: −0.00828.
- PRA CRPS: −0.01174.

All 12 statistical-category protection thresholds passed.

Top-five and bench player protections passed.

The registered gate failed because:

- Rotation players 6–8 experienced conditional-minutes point-estimate deterioration.
- Cold-start players experienced conditional and unconditional minutes deterioration.
- Team-level renormalization inadvertently modified cold-start projections.

Preserve the original rejection record.

Do not deploy WU4-C unchanged.

The objective is to preserve its demonstrated incremental predictive information while correcting the roster-allocation deficiencies.

## 2. COLD-START PROTECTION

Replace unrestricted team-wide minutes renormalization with constrained, reliability-weighted redistribution.

Authenticate the actual participation-weighted minutes accounting in B1/R_RD.

Let incumbent expected minutes be m_i, raw game-script adjustments be d_i, and adjustment reliability be w_i.

Solve a constrained allocation minimizing the weighted discrepancy between final and raw adjustments.

Require:

- Zero adjustment for protected players.
- Zero net incremental team-minutes adjustment.
- Feasible individual minutes support.
- Preservation of confirmed-absence semantics.
- Preservation of incumbent participation probabilities.
- Preservation of R_RD replacement-minute effects.

Do not permit normalization, clipping or a downstream redistribution step to indirectly modify protected cold-start minutes.

Protect their complete incumbent minutes distributions, not merely their means.

Where zero incremental team minutes and other constraints are infeasible, shrink or suppress the proposed game-script adjustment. Do not force infeasible allocations.

Preserve existing baseline team-minute accounting; do not introduce a wholesale roster-simulation rebuild to solve this correction.

## 3. ROTATION PLAYER CORRECTION

Do not treat every rotation player ranked 6–8 as having identical game-script sensitivity.

Estimate a parsimonious partially pooled effect using existing authorized features:

- Incumbent expected minutes.
- Historical minutes variability.
- Rotation stability.
- Effective historical sample size.
- Pregame expected competitiveness.

Use empirical reliability weighting or hierarchical shrinkage toward a conservative reference effect.

Estimate the effect against the actual incumbent B1/R_RD distribution using a proper predictive scoring objective.

Regularization must be estimated using chronological training data.

Do not introduce unrestricted player-specific parameters.

Do not select an adjustment solely because the original evaluation subgroup failed.

Where incremental predictive information is unsupported, preserve the incumbent distribution.

## 4. MATHEMATICAL AND IMPLEMENTATION VERIFICATION

Before substantial simulation, verify on small synthetic rosters that:

- Protected players remain unchanged throughout the complete execution path.
- Aggregate incremental minutes are conserved.
- Individual feasible minutes bounds are respected.
- Confirmed OUT players remain OUT.
- Participation probabilities remain unchanged.
- R_RD replacement-minute effects remain intact.
- A zero game-script adjustment reproduces the incumbent exactly.
- Infeasible allocations fail safely.
- No downstream normalization defeats the constraints.

Use analytical tests or small bounded simulations.

Correct demonstrable implementation defects before expensive evaluation.

Do not repeatedly tune predictive specifications.

## 5. FINAL VALIDATION

Register the corrected specification before evaluating it.

Use the already authorized final integrated player-model candidate budget.

Retain chronological estimation.

F2026 has now been examined and must not be represented as untouched confirmation.

Preserve the existing acceptance requirements, including:

- Overall conditional minutes improvement.
- Overall unconditional minutes improvement.
- Top-five protection.
- Rotation 6–8 protection.
- Bench protection.
- Cold-start protection.
- All 12 statistical-category protection thresholds.

Use the existing R_RD evaluations and common-random-number harness.

Where possible, evaluate only genuinely affected games and reuse unaffected incumbent results without compromising paired inference.

Report actual effect sizes, confidence intervals and population counts.

If the corrected specification passes development validation but lacks independent confirmation, freeze it for lightweight prospective SHADOW validation.

Do not retrospectively weaken the failed WU4-C acceptance gate.

## 6. INTEGRATE AND FINISH

If independently validated, integrate the correction into the existing production-compatible B1/R_RD pathway.

Combine it with WU5-C only if WU5-C independently qualifies and the combined candidate preserves all required protections.

Do not rebuild the player engine.

Do not alter frozen Stage 3.

Do not interfere with other Droplet models.

Do not introduce another research program.

If the corrected final candidate cannot qualify, retain the strongest validated incumbent.

Complete production integration, lifecycle validation, cleanup and final deployment handoff under the existing Final Completion Mandate.

No deployment without exact-SHA owner authorization.

FINISH THE EXISTING MODEL. DO NOT REBUILD IT.
