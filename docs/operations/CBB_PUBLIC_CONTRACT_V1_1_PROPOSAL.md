# CBB public contract V1.1 — proposal for owner approval (not built, not live)

**Finding (2026-12-09):** `CBB_PUBLIC_DATA_CONTRACT_V1` (frozen 2026-11-25) publishes player rows ONLY when a sportsbook
line is quoted. `public_contract.prop_records` skips every Board row without `Best Market Line` ("model-only rows:
nothing to display"). Game rows already show the projected scores for a game with no market, with every market field null.
So V1 cannot show model-only player projections.

**Smallest additive change (V1.1), if approved:**
- `prop_records` keeps model-only Board rows with the same 15 fields. `projection` is filled; `market_line`, `model_side`,
  `best_odds`, `sportsbook`, `model_probability`, `devigged_probability`, `edge` and `ev` are null. This is the same rule V1
  already applies to games with no market.
- `CONTRACT_ID` becomes `CBB_PUBLIC_DATA_CONTRACT_V1_1`. Field names, order, labels and QA are unchanged, and
  `qa_rows` covers the extra rows automatically, because it rebuilds from the same Board rows.
- No sportsbook offer is fabricated: a null market field renders as "—".
- Size: about 15k Board rows on a 43-game day, against about 100 quoted prop rows. That likely needs an optional
  `stat` subset (for example PTS/REB/AST) or a per-game cap, to keep `cbb_public_v1.json` under the publisher's 5 MB
  file limit. The owner chooses the subset.

**Not changed without approval:** the approved live V1 fields, `actionability_validated = false`, the disclaimer, and
whether `edge` / `ev` are displayed (an open owner decision in the Miro manifest).

## Website publisher (built, dormant)

- `cbb_platform/prod/web_publish.py` holds the publisher; it is tested by `tests/test_web_publish.py`.
- Unit templates: `deploy/droplet/inactive/cbb-originator-publish.{service,timer}`. These are NOT installed.
- It writes nothing unless `WIZARDOFODDS_PUBLICATION=enabled`. `cbb-originator-run` refuses that value today, so
  activation needs a separate, owner-approved activation release.
- Activation also needs:
  - Miro to create the target directory (`cbb-originator`-owned, 0755) and the nginx mapping;
  - licensing confirmations;
  - the model-validation approvals listed in `PUBLICATION_MANIFEST_FOR_MIRO.md` section 8.
