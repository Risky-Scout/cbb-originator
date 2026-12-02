> **Receipt note (2026-12-02 20:02Z):** the directive text below was received truncated, ending mid-sentence in Phase D1 ("Verify prior"). It is saved verbatim as received; the remainder will be appended verbatim when supplied.

# S14-R — MATHEMATICAL ROOT-CAUSE AUDIT, ESTIMATOR CORRECTION AND PRODUCTION OPTIMIZATION

## 1. MISSION

The objective is to materially improve the predictive accuracy, statistical calibration and market-relative performance of the existing CBB Originator.

The repeated rejection of WU1–WU5 warrants a rigorous investigation of the mathematical specifications, estimation procedures, data utilization, implementation correctness and validation architecture.

A failed implementation of a mathematical hypothesis does not establish that the underlying hypothesis lacks predictive value.

Equally, the theoretical validity of a mathematical technique does not establish that it adds incremental predictive information.

Your responsibility is to distinguish these cases through authenticated numerical evidence.

Do not proceed to S15 until this investigation is complete.

Save this directive permanently as:

`docs/audits/2026-12-02-s14/S14_R_EXECUTION_DIRECTIVE.md`

## 2. NONNEGOTIABLE PRODUCTION PROTECTIONS

Repository: `Risky-Scout/cbb-originator`

Target: CBB Originator on the Droplet.

Last verified production: `0f82c512b682568e71f6d63411d1c81bd3501ec8`.

Last verified rollback: `ab4017e7bbdbf432d289ad2df5004831a9932673`.

Authenticate the current production state before proceeding. Do not assume these identities remain current.

Allow WU6 to complete normally before admitting another substantial research workload.

Preserve:

- All previously validated mathematical enhancements.
- The frozen Stage 3 player engine.
- B1, M1_RAW, R_RD and D5.
- RotoWire injury and lineup integration.
- Joint player-statistical dependence.
- Game-level joint score distributions.
- Overtime, settlement and pricing mechanics.
- Daily walk-forward forecasting.
- Boards, Distributions, Grades and Performance deliverables.
- Existing WizardOfOdds export contracts.
- The WU0 registered prospective experiment.

Do not interfere with NBA Prop Quant, Massey or any other model.

This is an optimization and correction program, NOT a rebuild.

## 3. PHASE A — AUTHENTICATE THE FIVE REJECTIONS

Retrieve the original protocols, executable scripts, fitted parameters, evaluation results, logs and acceptance-gate calculations for WU1–WU5.

Read the actual mathematical implementation line by line.

Do not merely summarize prior reports.

For each work unit, establish:

1. Exactly which data fields were consumed.
2. Exactly which provider supplied each field.
3. The complete training and evaluation populations.
4. Actual game and player-game counts.
5. Missing-data rates and exclusions.
6. The estimator implemented versus the estimator specified.
7. The mathematical objective minimized during estimation.
8. The fitted parameter values.
9. Parameter identifiability and optimizer convergence.
10. The actual incumbent-relative performance differences.
11. Confidence intervals and effective sample sizes.
12. Which specific acceptance gates failed.
13. Whether the failures arose from statistically significant deterioration, insufficient evidence, protected-category deterioration or implementation defects.

Authenticate every numerical claim against the actual artifacts.

A work unit rejected because its confidence interval includes zero must not be described as statistically significantly worse.

Produce a consolidated rejection ledger.

Classify every work unit using one or more of:

- IMPLEMENTATION_DEFECT
- ESTIMATION_TARGET_MISMATCH
- DATA_UTILIZATION_DEFICIENCY
- PARAMETER_IDENTIFIABILITY_FAILURE
- INADEQUATE_VALIDATION_DESIGN
- REDUNDANT_PREDICTIVE_INFORMATION
- INSUFFICIENT_STATISTICAL_EVIDENCE
- AUTHENTICATED_PREDICTIVE_DETERIORATION
- NO_DEFECT_ESTABLISHED

No classification without supporting evidence.

## 4. PHASE B — DATA-SOURCE UTILIZATION AUDIT

The existing CBBD subscription has been demonstrated to provide:

- Team and player box scores.
- Play-by-play events.
- Shot coordinates.
- Shot attempts and outcomes.
- Shooter identities.
- Assisted-shot information.
- On-court player identities.
- Substitution information.

RotoWire additionally provides authenticated injury, availability, depth-chart and advanced lineup information.

The presence of these fields in the provider response does not establish complete coverage or correct consumption.

Authenticate their coverage across the eligible population.

Determine which fields are actually incorporated into each model component and which are available but unused.

For WU1–WU5, investigate whether the rejected estimator omitted material available information.

Specifically audit:

- Team and player identity mappings.
- Possession definitions.
- Opponent attribution.
- Neutral-site handling.
- Overtime treatment.
- Duplicate plays.
- Missing shot coordinates.
- On-court lineup consistency.
- Player transfers and roster changes.
- Timestamp and information-cutoff integrity.
- Historical availability reconstruction.
- Differences in historical and production feature definitions.

Separate genuine observed historical availability information from retrospectively inferred availability.

Do not pretend current API responses reconstruct historical pregame information that was never archived.

Use existing local and Droplet data before considering additional acquisition.

Do not download entire historical databases.

Any additional acquisition must be compact, incremental, authenticated and necessary to a specific mathematical question.

## 5. PHASE C — WU1: FOUR-FACTOR ESTIMATOR AUDIT AND CORRECTION

The original WU1 inherited a common 150-day decay and ridge penalty of 5 across all four factors.

These values were taken from the incumbent efficiency-rating architecture.

There is no demonstrated reason they are optimal for:

- Shooting efficiency.
- Turnover propensity.
- Offensive rebounding.
- Free-throw frequency.

### C1. Authenticate the existing implementation

Verify every numerator, denominator, exposure weight, opponent adjustment and home-court term.

Verify that factor estimates are genuinely point-in-time.

Verify that the offensive and defensive effects are correctly identified.

Investigate whether using both the current and previous season adequately handles roster turnover.

### C2. Investigate the incremental-regression specification

The original correction fitted factor coefficients while controlling for incumbent efficiency, but applied the factor term without the fitted control adjustment.

Determine whether this creates a level shift, confounding or an inconsistent incremental prediction rule.

Derive the exact relationship between the fitted residual model and the correction applied at inference.

Evaluate collinearity between the incumbent efficiency estimate and the factor estimates.

Report the incremental explanatory information after conditioning on the incumbent.

### C3. Correct demonstrated deficiencies

If supported by the audit, construct a parsimonious hierarchical estimator allowing factor-specific shrinkage and temporal persistence.

Estimate these parameters using exposure-aware likelihoods, partial pooling or chronological predictive objectives.

Account for the different statistical properties of bounded proportions and free-throw attempt rates.

Do not impose arbitrary identical regularization parameters.

Where appropriate, orthogonalize factor innovations against the incumbent prediction and preserve that transformation at inference.

Estimate the correction against actual incumbent out-of-sample efficiency residuals.

The corrected estimator must improve the existing architecture, not duplicate its predictive information.

Use one coherent corrected challenger if justified.

Do not conduct an exhaustive hyperparameter grid.

## 6. PHASE D — WU2: STRENGTH AND SCORING-LEVEL REGULARIZATION

The original WU2 reportedly failed P5 and P6.

Determine the exact numerical reasons.

### D1. Mathematical verification

Authenticate the transformation:

s = O − D

l = O + D

and its induced precision matrix:

Q = [[λ_s + λ_l, λ_l − λ_s],
     [λ_l − λ_s, λ_s + λ_l]]

Verify the signs against the actual production convention for offensive and defensive ratings.

Verify that λ_s = λ_l = 2.5 exactly reproduces the incumbent's independent O/D penalties of 5.

Verify that original penalties are not simultaneously applied.

Verify prior
