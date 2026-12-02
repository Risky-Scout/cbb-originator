# S14-FINAL — CORRECT, VALIDATE, INTEGRATE AND FINISH

## MISSION

Complete the mathematical optimization of the existing CBB Originator on the Droplet.

This supersedes the incomplete S14-R directive. Phase A and the completed portions of Phases B and C are accepted as completed investigative work. Do not repeat them.

Save this directive as `docs/audits/2026-12-02-s14/S14_FINAL_EXECUTION.md` before executing it.

Use the authenticated findings in `S14R_PHASE_A_REJECTION_LEDGER.md`, commit e276f5f.

The objective is a completed, optimized, production-ready predictive model, not another research report identifying possible future improvements.

No S15. No model rebuild. No indefinite experimentation.

## 1. PRODUCTION PROTECTION

Authenticate current production and rollback identities.

Last verified production: 0f82c512b682568e71f6d63411d1c81bd3501ec8.

Last verified rollback: ab4017e7bbdbf432d289ad2df5004831a9932673.

Preserve all previously validated player-model enhancements, R_RD, B1, M1_RAW, D5, RotoWire integration, frozen Stage 3, joint dependence, game PMFs, overtime, settlement, pricing, daily lifecycle and all existing exports.

Do not touch NBA Prop Quant, Massey or unrelated projects.

Do not interrupt active production or duplicate completed computations.

Finalize WU6 if still running before starting another substantial workload.

## 2. WU2 — ISOLATE AND VALIDATE SCORING-LEVEL REGULARIZATION

This is the highest-priority correction.

The authenticated investigation identifies λ_l = 6.1 as improving totals across every evaluated season, while λ_s = 2.18 caused current-season margin deterioration.

Construct the corrected candidate:

- Margin-strength penalty λ_s = 2.5, preserving incumbent margin regularization.
- Scoring-level penalty λ_l = 6.1, subject to independent validation.

Verify the strength/level transformation, induced precision matrix, prior transformation, intercept identification and penalty scaling.

Authenticate the reported separability of margin and total projections across the complete implementation, including the prior chain and pace scaling.

Require incumbent margin means to remain unchanged within numerical tolerance.

Evaluate total means, joint-distribution CRPS, total-market probability calibration, moneyline and spread protection, team totals and market-relative accuracy.

Treat this candidate as selected using previously observed results. Historical improvement is development evidence, not independent confirmation.

Preserve the original acceptance gate and rejection record.

Do not retroactively remove multiplicity controls. Register any new confirmation test separately.

If independent confirmation is unavailable, implement a frozen SHADOW candidate and collect genuinely pre-tip forecasts.

Do not modify the existing registered ν = 8 prospective experiment.

## 3. WU1 — CORRECT THE FOUR-FACTOR ESTIMATOR

The original regression fitted an intercept, incumbent-efficiency control and four-factor terms, but applied only the factor terms.

Correct this inconsistency.

Separate incumbent efficiency recalibration from incremental four-factor information.

Use chronological training data to estimate:

- Incumbent efficiency calibration.
- Orthogonalized four-factor innovations conditional on the incumbent.
- Incremental matchup-specific expected-efficiency effects.

Apply exactly the same fitted transformations at inference.

Estimate factor-specific shrinkage and persistence where supported by the available observations. Use bounded, low-dimensional estimation rather than an exhaustive search.

Do not assume all four factors have identical statistical reliability.

Quantify the marginal contribution of the four-factor information beyond incumbent recalibration.

Evaluate one coherent corrected specification.

If the factor information adds no defensible predictive improvement, retain only independently validated calibration effects, if any.

Do not deploy unsupported corrections.

## 4. WU3 — CORRECT DYNAMIC LEAGUE-LEVEL ESTIMATION

Preserve the existing component-specific dynamic team-rating architecture.

Correct the specification that treats league scoring level, league pace and home advantage as static.

Zero process variance does not literally prevent state updates, but it can cause accumulated precision to make the estimator excessively slow to respond to changes. Quantify this effect.

Implement a parsimonious dynamic specification with appropriate regularization for league scoring and pace.

Allow home-court dynamics only if estimable and supported.

Verify process covariance, observation covariance, chronological updates, elapsed-time scaling, prior covariance, identifiability and numerical stability.

Estimate the temporal parameters using an objective aligned with genuine pregame prediction.

Investigate the reported November totals underprediction of approximately 0.97 points.

Do not automatically add 0.97 points to production forecasts.

Estimate scoring-environment changes using only information available before each forecast.

Evaluate one corrected dynamic challenger.

Measure its incremental benefit relative to the strongest eligible WU1/WU2 mean specification.

Avoid double-counting scoring-level corrections.

## 5. WU4 — PRESERVE PLAYER-MINUTES GAINS WITHOUT SUBGROUP DETERIORATION

The original WU4 improved overall minutes accuracy but harmed bench and cold-start populations.

Authenticate the completed F2025 results and explain why F2026 was not evaluated.

Construct one corrected, partially pooled role-dependent and history-dependent adjustment.

Preserve the incumbent minutes distribution for unsupported populations.

Do not simply exclude groups because their original evaluation results were unfavorable; establish a statistically justified reliability mechanism using training data.

Fit location and dispersion adjustments directly against the incumbent B1/R_RD distribution and its predictive errors.

Preserve participation probabilities, replacement-minute redistribution, feasible minutes support and coherent roster-level minutes.

Use genuine pregame expected margin and uncertainty.

Investigate market-implied spreads only where archived same-time prices exist. Keep any market-conditioned challenger explicitly separate from the independent originator.

Use chronological estimation and evaluation.

Validate conditional and unconditional minutes, top-five, rotation, bench and cold-start populations, and all 12 player-statistical distributions.

No production regression in protected categories.

## 6. WU5 — CORRECT SHOT-LOCATION ESTIMATION

The original P5 exponent was estimated against the wrong baseline.

Do not reuse the proxy-calibrated exponents of approximately 0.82.

Do not adopt the post-hoc exponent of approximately 0.50.

Estimate the shot-location correction directly against actual incumbent out-of-sample projections.

Separate shot-attempt opportunity, location allocation, conversion efficiency and free-throw scoring.

Apply statistically appropriate shrinkage according to zone-level exposure and player history.

Preserve coherent PTS, FG3M and combination-stat distributions.

The currently authorized historical data may not support an independent corrected evaluation.

Prepare a compact 2025–26 shot-data acquisition specification if necessary, including exact fields, coverage, API call requirements and storage footprint.

Read-only access to the protected historical database and acquisition of protected 2025–26 data require explicit owner authorization.

If authorization is absent, close WU5 as BLOCKED_BY_AUTHENTICATED_DEPENDENCY and proceed with the remaining corrections.

Do not hold up final production delivery because of WU5.

If authorized, use only compact per-player-game shot summaries. Never modify the frozen database or transfer its full contents.

If validated, implement the incremental CBBD play-by-play acquisition under existing production acquisition safeguards.

## 7. FINAL GAME DISTRIBUTION OPTIMIZATION

Authenticate and finalize the existing WU6 results.

Preserve any independently validated variance and covariance improvement.

If game means change, verify the distribution specification against the resulting residual basis.

Do not repeat the entire WU6 experiment unnecessarily.

Maintain coherent joint home/away score distributions, positive-semidefinite covariance, overtime behavior, push probabilities, team-total consistency and alternate-line monotonicity.

Do not independently recalibrate separate markets in ways that break joint probability coherence.

## 8. FINAL VALIDATION AND EXPERIMENT BUDGET

Before evaluating each corrected candidate, freeze its specification, parameters or estimation rule, population, metrics, numerical gates and stopping rule.

All new estimation is restricted to 2021–22 onward.

Previously examined seasons are development evidence, not untouched holdouts.

No retrospective tuning of acceptance thresholds.

Maximum one corrected challenger per work unit.

If multiple compatible corrections pass, evaluate one combined candidate. If the combination fails, retain the strongest individually validated compatible subset.

No additional exploratory research programs.

Use existing incumbent predictions, GSP caches, R_RD evaluations and authenticated artifacts.

Report statistical deterioration separately from insufficient evidence.

Compare incumbent and challenger against identical market contracts, using same-time and closing benchmarks separately.

Market superiority is a goal, not an assumed or guaranteed result.

Where adequate independent evidence is unavailable, freeze the candidate for prospective SHADOW validation rather than falsely declaring it production-ready.

## 9. RESOURCE AND STORAGE LIMITS

All substantial estimation and simulation runs on the Droplet.

No intensive MacBook computation.

One substantial research workload at a time.

One CPU core maximum, research memory cap 1,400 MB, no research swap.

Maintain at least 4 GiB available memory after workload admission and 38.5 GiB free disk.

Protect every production window with enforced runtime limits.

Reuse existing data and compatible research environments.

Remove verified unnecessary files from both machines after dependent work completes.

Preserve unique data, active and rollback assets, reproducibility evidence and every unfinished prospective baseline.

No historical database duplication.

## 10. FINAL PRODUCTION INTEGRATION

Implement every independently validated enhancement in the actual executable CBB Originator production pathway.

Do not leave accepted enhancements in research scripts.

Validate feature acquisition, parameter persistence, model hashes, cache invalidation and prediction receipts.

Verify mathematical correctness with targeted synthetic and regression tests.

Run production CI, SHADOW CI and one bounded production-compatible sandbox replay.

Verify the complete daily lifecycle and required exports:

- Boards: one best-offer row per game/player/stat.
- Distributions: all 12 supported statistical categories.
- Grades: success breakdown by statistical category and player role.
- Performance and Game Performance.
- WizardOfOdds export payloads and QA.

Preserve existing external publication and wagering authorization boundaries.

Present one exact validated successor SHA for owner authorization, if a production-eligible enhancement exists.

Do not deploy without explicit exact-SHA authorization.

If no enhancement qualifies, retain the current verified production release.

## 11. TERMINAL COMPLETION

Produce one consolidated report:

`docs/audits/2026-12-02-s14/S14_FINAL_REPORT.md`

For every WU report the original defect, actual correction, fitted parameters, evaluation population, numerical performance differences, confidence intervals, market-relative results and production integration status.

Use exactly one final disposition per correction:

- VALIDATED_AND_INTEGRATED
- PROSPECTIVE_VALIDATION_RUNNING
- REJECTED_BY_REGISTERED_GATE
- BLOCKED_BY_AUTHENTICATED_DEPENDENCY
- NO_CORRECTION_JUSTIFIED

Report current production and rollback identities, resource consumption, storage reclaimed, WU0 collection integrity and successor SHA.

Finish this finite program.

Do not recommend another broad mathematical audit, S15, another 20-stage program or further speculative research.

Outstanding prospective tests may continue automatically without blocking operational completion.

The final deliverable is the strongest defensibly validated version of the existing CBB Originator, with a complete automated lifecycle and no degradation of previously validated components.

EXECUTE AND FINISH.

---

## OWNER AUTHORIZATION (received 2026-12-02 ~20:45Z, verbatim)

I authorize read-only access to the protected historical research database for the S14-FINAL coverage audit and WU5 correction.

I also authorize compact acquisition of the necessary 2025–26 CBBD play-by-play and shot-derived features, subject to the existing resource and API safeguards.

No modification of frozen canonical data, unrestricted historical acquisition, full database transfer or resource-intensive MacBook computation is authorized.

Document that the protected season has been accessed and do not represent it as an untouched holdout.

This authorization does not authorize production deployment.

---

**Execution record:** production authenticated 2026-12-02 20:48Z (current = 0f82c512b682568e71f6d63411d1c81bd3501ec8, ROLLBACK_RELEASE = ab4017e7bbdbf432d289ad2df5004831a9932673); WU6 finished 19:53Z; no research unit active.
