# CBB public pages V2: sportsbook / link coverage and remaining blockers (2026-12-11)

**Status:** built and tested, NOT deployed, publication DISABLED. Live production is `0ac4618` (rollback `5864d2e`).
The previously proposed `12862f4` is not deployed; this candidate is a child of it.

## What was built

| Piece | File |
|---|---|
| Shared affiliate-first selector (one implementation for games and props) | `cbb_platform/prod/offer_select.py` |
| Reviewed sportsbook identities, priorities and redirect keys (no URLs or ids) | `cbb_platform/prod/sportsbooks.json` |
| Game page, player-prop page, shared compact data, row QA, pregame transform | `cbb_platform/prod/public_pages.py` |
| Board builders expose already-priced candidates (`offers_out`, presentation only) | `game_exports.board_rows`, `market_exports.board` |
| V1 + V2 activated as ONE QA-gated set | `exports.public_contract` |
| Five-file allow-list, V2 validation and subset proof, kill switch covers pages | `web_publish.py` |

Files published per version: `index.html`, `cbb_public_v1.json` (unchanged V1), `games.html`, `props.html`,
`cbb_public_v2.json`. Each page embeds its own data, makes no external requests and works standalone or in an iframe
(`?embed=1` hides the title; it posts `cbb-embed-height` to its parent).

**Math separation.** `market_best` is the Board's official best offer: max EV over books × lines × sides. It is the
row the frozen evaluations, Grades and Performance use, and affiliate preference never touches it. `featured` is the
best-priced affiliate offer of the identical bet (same game, participant, market, full game, side and line), else the
best non-affiliate one, else none. Its de-vig, edge and EV are that book's own at that book's price. QA rebuilds every
row and independently recomputes every featured EV from the book's priced candidate.

## Sportsbook coverage (persisted CBB quotes, 2026-11-27 to 2026-12-10, 14 days, read-only audit)

The feed requests exactly `config.ODDS_BOOKMAKERS` (10 books, one region).

| Provider key | Games with game quotes | Core game markets | Games with player props | Valid prop quotes | Prop stats |
|---|---|---|---|---|---|
| `bovada` (affiliate 1) | 572 | spread, ML, total | 9 | 1,912 | AST, PTS, REB |
| `betonlineag` (affiliate 2) | 572 | spread, ML, total | 120 | 78,851 | AST, FG3M, PRA, PTS, REB |
| `betanysports` (BetAnything, affiliate 3) | 0 | — | 0 | 0 | — |
| `betus` (affiliate 4) | 0 | — | 0 | 0 | — |
| `draftkings` | 572 | spread, ML, total, team totals | 0 | 0 | — |
| `fanduel` | 572 | spread, ML, total, team totals | 51 | 13,891 | AST, PR, PTS, REB |
| `betmgm` | 568 | spread, ML, total, team totals | 25 | 4,880 | AST, PTS, REB |
| `williamhill_us` (Caesars) | 537 | spread, ML, total, team totals | 84 | 28,208 | AST, FG3M, PTS, REB |
| `betrivers` | 570 | spread, ML, total, team totals | 3 | 435 | AST, FG3M, PTS, REB |
| `hardrockbet` | 564 | spread, ML, total, team totals | 10 | 3,092 | AST, FG3M, PTS, REB |
| `espnbet` (theScore Bet) | 572 | spread, ML, total | 0 | 0 | — |
| `fliff` | 143 | spread, ML, total | 57 | 60,318 | 12 stats incl. PA, PR, RA, STOCKS, BLK, STL, TOV |

What follows from this:
- BetUS and BetAnything never appear: they are not requested. The selector therefore never features them, and no
  quote is ever invented for them.
- No affiliate posts team totals, so team totals always fall back to a non-affiliate book.
- Bovada player props are thin (9 games in 14 days); BetOnline is the main prop affiliate.

**Real-slate replay** (2026-12-10 as of 17:00 ET, read-only on the Droplet with this candidate): 15 games,
74 game markets, 95 quoted props, 446 model-only players. Featured offers: 74 affiliate, 90 non-affiliate, 5 none
(already past cutoff). 14 featured offers were priced worse than market best and are shown with both prices.
All 164 EVs were rechecked independently and QA passed. Size: 160 KB JSON, 58 KB games page, 121 KB props page.
The build took 503 MB and 15 s.

## Link verification (2026-12-11)

| Check | Result |
|---|---|
| Reviewed registry | `wizardofodds_affiliates.json`, the WoO registry reviewed for the NBA pages (sha256 `157ad762…`): Bovada, BetOnline (`betonlineag` → redirect `betonline`), BetAnything (`betanysports`), BetUS; redirect `/tools/odds-scanner/predictions/api/go.php?book=` |
| `go.php` on the Droplet docroot | **absent**; `https://sportsodds.wizardofodds.com/tools/odds-scanner/predictions/api/go.php` returns **404** |
| `wizardofodds.com` | timed out from the operator workstation; the host could not be checked |
| Registry warning | an unknown key on `go.php` silently redirects to Bovada |
| Result | every link is **disabled** (`link_status = REDIRECT_UNVERIFIED`). Rows keep their data. Non-affiliate books never get a link. |

## Remaining blockers (all require owner or Miro action; none is engineering)

1. **Redirect verification (Miro).** Confirm the live host and path of `go.php`, then set `redirect.base_url`,
   `redirect.status = VERIFIED` and each book's `link_status` in `sportsbooks.json`, and release. Until then nothing
   is clickable.
2. **BetUS / BetAnything feed coverage (owner).** To feature them, add `betus` and `betanysports` to
   `ODDS_BOOKMAKERS`. That makes 12 books, which the provider bills as 2 regions, roughly doubling odds credits. This
   is a pipeline/cost decision and was deliberately not changed.
3. **Licensing (manifest §7).** Written confirmation of public redistribution of Odds API prices and book names, and
   WoO's list of allowed books. `sportsbooks.json` records this as `redistribution_status = PENDING_WRITTEN_CONFIRMATION`.
4. **Disclosure wording.** The affiliate and jurisdiction text in `sportsbooks.json` is a placeholder for WoO's
   approved wording.
5. **Model validation status (unchanged).** `ACTIONABILITY_VALIDATED = False`, and game markets are research only.
   Pages label the pick "Model side" under the disclaimer and never say "bet" or "validated". Showing edge/EV was
   requested here; it is still listed as an owner decision in the Miro manifest.
6. **Activation path (unchanged).** Deploy (exact-SHA go), Miro URL/alias + cache headers (the `cbb/` directory
   already exists, `cbb-originator` 0755), install the inactive publish unit, flip `WIZARDOFODDS_PUBLICATION` in a
   separate activation release, then run the HTTP drills (manifest §6) and the roster gate (§8).

## Behaviour on failure

- Any V2 QA failure rejects the whole public set (V1 included). The last good set stays, and the reason is written to
  `public_rejected_qa.json`.
- The publisher refuses a set that is incomplete, from another build, or has failed pages QA. Past-cutoff games keep
  their projections but lose every price. The kill switch replaces all five files.
- In the browser, a link and its price are disabled at `valid_until`, which is min(cutoff, quote time + max quote age:
  75/135 min for game markets, 60 min for props). After 30 min a staleness banner appears; after 3 h every price is
  hidden.
