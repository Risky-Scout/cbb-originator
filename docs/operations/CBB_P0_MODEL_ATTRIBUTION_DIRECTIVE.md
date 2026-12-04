# P0 — MANDATORY MODEL ATTRIBUTION AND EVALUATION INTEGRITY

(Owner directive received 2026-12-04 ~03:30Z; saved verbatim. Governs before any market-relative optimization under
docs/operations/CBB_MARKET_RELATIVE_DEFICIT_CORRECTION.md.)

The discovery that 1,126 of 6,193 matched player-market contracts were priced by a separate shadow model requires explicit reconciliation before market-relative optimization begins.

Perform a read-only attribution investigation.

1. Identify the exact mathematical engine, model version, fitted parameter identity, release SHA and prediction source responsible for every matched contract.

2. Identify precisely which shadow model generated the 1,126 contracts, why those contracts exist in the market-performance table, and whether their inclusion was intentional.

3. Verify whether any shadow predictions entered official Boards, Grades, selection receipts, production pricing, Performance workbooks or WizardOfOdds exports.

4. Establish whether any production predictions were overwritten, replaced or incorrectly attributed.

5. Reconcile the previously reported 3,722-contract market-relative evaluation against the newly discovered model attribution split.

6. Produce separate evaluation populations for each production engine version and each shadow candidate. Do not combine them into a single model-performance statistic.

7. Recalculate production-only market-relative Brier scores, log loss, calibration and confidence intervals for all supported categories.

8. Distinguish cumulative historical production performance from performance attributable to the currently deployed mathematical specification.

9. Ensure that prospective shadow predictions remain strictly isolated from official production pricing and deliverables.

10. If attribution contamination is confirmed, correct the existing evaluation and reporting pathway without modifying immutable original prediction receipts.

Do not delete shadow evidence.

Do not rebuild the model or historical databases.

Do not modify the frozen prospective candidates.

Do not interrupt production.

Do not interfere with NBA Prop Quant, Massey or any other model.

Complete the lightweight attribution investigation now. Defer substantial computations until the existing D-1 production acceptance gate passes.

Do not begin mathematical deficit correction using an unauthenticated or mixed-model performance baseline.
