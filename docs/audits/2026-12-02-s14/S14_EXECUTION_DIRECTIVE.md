# S14 — COMPLETE REMAINING CBB ORIGINATOR MATHEMATICAL OPTIMIZATION

## 0. EXECUTION CONTEXT

This is the complete S14 execution specification. Save it to docs/audits/2026-12-02-s14/S14_EXECUTION_DIRECTIVE.md so future compaction cannot cause another loss of context.

Repository: Risky-Scout/cbb-originator.

Delivery target: CBB Originator on Droplet 143.198.43.248.

Production: 0f82c512b682568e71f6d63411d1c81bd3501ec8.

Rollback: ab4017e7bbdbf432d289ad2df5004831a9932673.

Preserve the existing validated player engine, R_RD, B1, M1_RAW, D5, RotoWire integration, frozen Stage 3, existing team-rating architecture, joint score PMF, pricing, settlement and automated lifecycle.

WU5/P5 is CLOSED AND REJECTED. Do not repeat it or open the lockbox.

Execute WU0, WU1, WU2, WU3, WU4 and WU6 below.

THIS IS NOT A MODEL REBUILD.

## WU0 — TOTALS-ONLY PROSPECTIVE VALIDATION

Preserve the registered Student-t totals-only challenger with ν = 8, registered at e921801, 2026-12-02 00:55:54Z.

Preserve the original 600-game population and acceptance rule.

IMPORTANT: Collection of final scores alone does not establish prospective validation.

Authenticate whether the challenger actually generates predictions before each eligible game's tip.

If not, implement a lightweight isolated SHADOW prediction collector using the frozen specification and authenticated pregame information.

Retain:
- Canonical game identity.
- Incumbent and challenger predicted totals.
- Prediction timestamp and information cutoff.
- Model and parameter identities.
- Available market quotes.
- Final outcome, appended only after settlement.

Record any eligible game missing a genuine pre-tip challenger prediction. Do not silently substitute retrospective predictions.

Do not modify the challenger, inspect interim results for tuning, or change the registered population or stopping rule.

Preserve the 19 MB GSP cache until validation finishes.

Proceed with independent work immediately. Do not wait for all 600 games.

## WU1 — OPPONENT-ADJUSTED FOUR-FACTOR RATINGS

Use existing CBBD team and opponent box scores.

Construct offensive and defensive versions of:

- eFG% = (FGM + 0.5 × 3PM) / FGA.
- TOV% = TOV / estimated possessions.
- ORB% = ORB / (ORB + opponent DRB).
- FTr = FTA / FGA.

Use consistent definitions, exposure weighting and denominator safeguards.

Estimate point-in-time, recency-weighted, opponent-adjusted team effects for these four factors.

Retain existing offensive, defensive and pace ratings as the baseline.

Fit a regularized incremental expected-efficiency correction using the four-factor matchup estimates.

Use chronological out-of-sample incumbent residuals when estimating the correction.

Do not double-count information already embedded in the existing ratings.

Do not use realized statistics from the game being predicted.

Evaluate incumbent versus incumbent plus four-factor correction on identical historical games and cutoffs.

Report fitted coefficients, margin/total/team-score accuracy, CRPS and available market-relative probability results.

Integrate only if the preregistered acceptance gate passes.

## WU2 — SEPARATE MARGIN-STRENGTH AND SCORING-LEVEL REGULARIZATION

Preserve the existing opponent-adjusted ridge rating estimator.

Define:

s = offense − defense.

l = offense + defense.

Replace the existing independent offense/defense penalties with an explicitly derived strength/level precision structure:

Penalty = λ_s Σ(s − s_prior)² + λ_l Σ(l − l_prior)².

Preserve league-level regularization, pace regularization and identifiability constraints.

Verify that λ_s = λ_l = λ_original / 2 reproduces the incumbent when its offensive and defensive penalties are both λ_original.

Do not apply the original penalties a second time.

Estimate distinct shrinkage parameters using bounded chronological optimization.

Do not repeat the previous 75-configuration grid.

Evaluate margin, total and team-score accuracy and protected-category performance.

Integrate only if the registered gate passes.

## WU3 — COMPONENT-SPECIFIC TEMPORAL DYNAMICS

Preserve the existing offense, defense and pace rating representation.

Evaluate a parsimonious dynamic ridge or state-update extension allowing these components to evolve at different empirically estimated rates.

Estimate component-specific temporal process variances or equivalent regularization parameters.

Do not average different offensive and defensive decay weights into a single observation weight and claim independent dynamics.

Preserve the incumbent's preseason prior and coherent estimation objective.

Evaluate early-season and later-season performance, rating stability, margin accuracy, total accuracy and market-relative performance.

Do not replace the existing model architecture.

Integrate only if the registered gate passes.

## WU4 — EXPECTED GAME MARGIN AND PLAYER MINUTES (P4)

Preserve B1 and R_RD.

Use existing point-in-time pregame margin forecasts, player role categories, baseline conditional minutes, roster information and authenticated availability.

Estimate incremental conditional-minutes effects using:

- Expected signed margin for the player's team.
- Absolute expected margin.
- Interactions with top-five, rotation and bench roles.

Evaluate low-dimensional regularized location and dispersion corrections to the existing minutes distribution.

Center effects relative to the incumbent B1/R_RD baseline.

Do not use realized final margin as a pregame feature.

Do not apply arbitrary minutes reductions or unsupported monotonic constraints.

Preserve participation semantics and feasible minutes support.

Reuse the existing R_RD evaluation files and common-random-number harness.

Evaluate conditional and unconditional minutes CRPS, role-specific bias and all 12 player-stat categories.

Do not resimulate unaffected incumbent observations.

Integrate only if the registered gate passes.

## WU6 — EXISTING GAME PMF OPTIMIZATION

After WU1–WU3, use the accepted mean specification. If none passes, retain incumbent means.

Evaluate chronological residuals for home score, away score, margin and total.

Separate mean errors from dispersion errors.

Reproduce current probability calibration using matched market contracts.

Do not assume the earlier calibration slope of 0.42 still describes the current model.

Evaluate incremental variance and covariance improvements using supported predictors:

- Expected scoring environment.
- Expected pace.
- Expected strength mismatch.
- Season games played.
- Authenticated pregame uncertainty measures.

Estimate coefficients from chronological data.

Require positive-semidefinite covariance and coherent discrete joint score distributions.

Preserve overtime treatment, push probabilities, market pricing, alternate-line monotonicity and team-total consistency.

Do not independently recalibrate separate markets in ways that violate joint-PMF coherence.

Do not repeat the rejected S10 variance experiment unless accepted mean changes create a materially different residual basis.

Integrate only statistically supported corrections.

## VALIDATION RULES

All new estimation is restricted to 2021–22 onward.

Do not open the frozen lockbox.

Before fitting each challenger, register:
- Mathematical hypothesis and estimator.
- Input fields.
- Training and evaluation populations.
- Primary and protected metrics.
- Numerical acceptance thresholds.
- Paired confidence-interval procedure.
- Maximum computational budget.
- Terminal stopping rule.

Use existing S12/S13 acceptance rules where applicable.

Previously examined seasons are not untouched holdouts.

Compare against the authenticated incumbent using identical games and information cutoffs.

Report same-time devigged market comparisons and closing-market comparisons separately.

Use paired game/date-block inference and appropriate multiplicity controls.

A failed gate closes that hypothesis. Do not repeatedly tune failed mechanisms.

Do not claim market superiority without supporting evidence.

## RESOURCE AND STORAGE REQUIREMENTS

All substantial estimation and simulation must run on the Droplet in resource-bounded isolated research units.

No intensive MacBook computation.

Use one substantial challenger workload at a time, one CPU core and the established 1,400 MB research memory cap.

Reserve at least 4 GiB available memory after workload admission.

Maintain at least 38.5 GiB available disk.

Protect scheduled production windows with enforced workload runtime limits.

Reuse existing canonical data, GSP cache, R_RD evaluations and validated fitted artifacts.

Do not rebuild historical databases or duplicate incumbent simulations.

Reuse research environments where compatible.

Physically remove verified unnecessary CBB files on both machines after dependent work finishes.

Never delete artifacts required by unfinished evaluations, prospective validation, production or rollback.

Do not touch unrelated models or directories.

## PRODUCTION COMPLETION

Verify the December 2 natural morning lifecycle on 0f82c51 using existing receipts. Do not duplicate its refit.

Integrate every accepted enhancement into the actual executable Droplet-compatible forecasting pathway.

Update parameter loading, persistence, model identities, cache invalidation and forecast receipts as required.

Preserve all existing daily workbooks, Grades breakdowns and website export contracts.

Pass production CI, SHADOW CI and a resource-bounded production-compatible sandbox replay.

Present the exact validated successor SHA for owner authorization.

Do not deploy without exact-SHA authorization.

After authorized activation, retain one active release and one verified rollback.

## FINAL REPORT

For each work unit, report:
- Exact estimator and data consumed.
- Fitted parameters.
- Incumbent-relative and market-relative results.
- Confidence intervals.
- Acceptance disposition.
- Production integration status.
- Actual computational cost.

Report WU0 prospective collection integrity separately.

Report storage reclaimed, remaining footprint, production health and genuine blockers.

Do not classify untested work as rejected.

Do not stop at research recommendations when supported enhancements can be integrated.

NO REBUILD. NO HISTORICAL SCOPE EXPANSION. NO REPEATED FAILED EXPERIMENTS. NO UNNECESSARY FILE RETENTION.

EXECUTE THE REMAINING S14 WORK UNITS NOW.
