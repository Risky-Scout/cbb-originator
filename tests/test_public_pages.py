"""P0 2026-12-11: CBB public pages V2 (prod.public_pages): payload, QA, pregame, compactness. Synthetic fixtures only."""
from __future__ import annotations

import json
import re
import time
import tracemalloc

import pandas as pd
import pytest

from cbb_platform.prod import game_exports as GXP, market_exports as MXP, offer_select as OS, public_pages as PG

AT = pd.Timestamp("2026-12-11T20:00Z")                       # 15:00 ET
DAY = "2026-12-11"
STATS = ("PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV", "PRA", "PR", "PA", "RA", "STOCKS")


def _dec(a):
    return 1 + (a / 100 if a > 0 else 100 / -a)


def _gc(book, mt, side, point, american, p_win, p_lose, push=0.0, fair=None, age_min=10):
    d = _dec(american)
    return {"book": book, "market_type": mt, "side": side, "point": point, "decimal": d, "american": american,
            "p_win": p_win, "p_lose": p_lose, "p_push": push, "model_p": p_win / (1 - push), "fair_p": fair,
            "edge": None if fair is None else p_win / (1 - push) - fair, "ev": OS.ev(p_win, p_lose, d),
            "collector_received_at": AT - pd.Timedelta(minutes=age_min)}


def _game(gid, tip_utc, n=0):
    """One game: LINE_COLS rows (Board best per core market) + its offers_out entry."""
    tip = pd.Timestamp(tip_utc)
    cands = [_gc("draftkings", "SPREAD", "HOME", -3.5, -105, 0.52, 0.48, fair=0.5),       # market best (non-affiliate)
             _gc("bovada", "SPREAD", "HOME", -3.5, -115, 0.52, 0.48, fair=0.51),         # affiliate, same bet, worse
             _gc("betonlineag", "SPREAD", "HOME", -3.0, -110, 0.545, 0.43, push=0.025),  # different line: not the bet
             _gc("fanduel", "GAME_TOTAL", "UNDER", 145.5, -110, 0.51, 0.49, fair=0.5),  # no affiliate at this bet
             _gc("bovada", "MONEYLINE", "HOME", None, -160, 0.64, 0.36, fair=0.6)]
    h, a = f"Home{n}", f"Away{n}"
    base = {"GAME": f"{a} @ {h}", "GAME_ID": gid, "TIP_ET": tip.tz_convert("America/New_York").strftime("%Y-%m-%d %H:%M"),
            "HOME_TEAM": h, "AWAY_TEAM": a, "MODEL_HOME_SCORE": 74.2, "MODEL_AWAY_SCORE": 70.4, "MODEL_MARGIN": 3.8,
            "MODEL_TOTAL": 144.6, "FORECAST_ID": "F", "PMF_SHA256": "x", "QUOTE_ID": "q", "POLICY": "p"}
    rows = []
    for c in (cands[0], cands[3], cands[4]):
        pick = GXP.pick_label(c, h, a) if c["ev"] > 0 else "NO_POSITIVE_EV"
        rows.append([{**base, "MARKET_TYPE": c["market_type"], "LINE": c["point"], "SIDE": c["side"], "PICK": pick,
                      "BOOK": c["book"], "ODDS": c["american"], "MODEL%": c["model_p"], "MARKET%": c["fair_p"],
                      "PUSH%": c["p_push"], "PROBABILITY_EDGE": c["edge"], "EV_GROSS": c["ev"], "EV_NET": c["ev"],
                      "BOOKS_QUOTED": 3}.get(k) for k in GXP.LINE_COLS])
    meta = {"p_home_win": 0.64, "p_away_win": 0.36, "tip_utc": tip.isoformat(),
            "cutoff_utc": (tip - pd.Timedelta(hours=1)).isoformat(), "cands": cands}
    return rows, meta


def _pc(book, side, line, american, p_win, p_lose, push=0.0, fair=None, age_min=10):
    d = _dec(american)
    row = {"book": book, "line": line, "side": side, "american": american, "decimal": d, "p_win": p_win,
           "p_lose": p_lose, "p_push": push, "model_p": p_win / (1 - push), "fair_p": fair,
           "edge": None if fair is None else p_win / (1 - push) - fair, "ev_gross": OS.ev(p_win, p_lose, d),
           "ev_net": OS.ev(p_win, p_lose, d), "paired": fair is not None, "market_last_update": None,
           "collector_received_at": (AT - pd.Timedelta(minutes=age_min)).isoformat(), "quote_id": "q", "status": "ELIGIBLE"}
    return row


def _board_row(gid, game, tip_et, cut_et, pid, player, stat, proj, best=None):
    r = {"Canonical Game ID": gid, "Game": game, "Tip Time ET": tip_et, "Legal Cutoff ET": cut_et, "Player": player,
         "Canonical Player ID": pid, "Team": "Home", "Opponent": "Away", "Stat": stat, "Model Projection": proj,
         "Market Status": "NO_VALID_MARKET_FOR_PLAYER_STAT"}
    if best is not None:
        r.update({"Market Status": "VALID_MARKET", "Best Market Line": best["line"], "Best Offer Side": best["side"],
                  "Preferred Side": best["side"] if best["ev_net"] > 0 else "NO_POSITIVE_EV",
                  "Model Probability": best["model_p"], "Push Probability": best["p_push"],
                  "Fair Market Probability": best["fair_p"], "Probability Edge": best["edge"], "Model Fair Odds": -125,
                  "Best Book": best["book"], "Best American Odds": best["american"], "Preferred EV": best["ev_net"],
                  "Books At Line": 2})
    return [r.get(k) for k in MXP.BOARD_COLS]


def _slate(n_games=2, players=3, stats=STATS[:4], quoted_stats=("PTS",)):
    lines, goffers, brows, boffers = [], {}, [], {}
    for i in range(n_games):
        gid = f"G-{i}"
        tip = AT + pd.Timedelta(hours=2 + (i % 5))
        rows, meta = _game(gid, tip, i)
        lines += rows
        goffers[gid] = meta
        tip_et = tip.tz_convert("America/New_York").strftime("%Y-%m-%d %H:%M")
        cut_et = (tip - pd.Timedelta(hours=1)).tz_convert("America/New_York").strftime("%Y-%m-%d %H:%M")
        for j in range(players):
            pid = f"P-{i}-{j}"
            for s in stats:
                best = None
                if s in quoted_stats:
                    cands = [_pc("fliff", "OVER", 12.5, +105, 0.53, 0.47, fair=0.49),
                             _pc("betonlineag", "OVER", 12.5, -110, 0.53, 0.47, fair=0.5),
                             _pc("betonlineag", "UNDER", 12.5, -110, 0.47, 0.53, fair=0.5),
                             _pc("williamhill_us", "OVER", 13.5, +120, 0.46, 0.54)]
                    boffers[(gid, pid, s)] = cands
                    best = cands[0]
                brows.append(_board_row(gid, f"Away{i} @ Home{i}", tip_et, cut_et, pid, f"Player {i}-{j}", s,
                                        10.0 + j, best))
    return lines, goffers, brows, boffers


def _build(sl=None, at=AT, reg=None):
    lines, goffers, brows, boffers = sl or _slate()
    p = PG.payload(lines, GXP.LINE_COLS, goffers, brows, MXP.BOARD_COLS, boffers, at, DAY, reg)
    return p, PG.qa(p, lines, GXP.LINE_COLS, goffers, brows, MXP.BOARD_COLS, boffers, at, reg)


def test_game_page_fields_market_best_and_featured_kept_separate():
    p, qa = _build()
    assert qa["PAGES_ROW_QA"] == "PASS", qa
    g = p["games"][0]
    assert (g["proj_away"], g["proj_home"], g["model_spread_home"], g["model_total"]) == (70.4, 74.2, -3.8, 144.6)
    assert (g["p_home_win"], g["fair_ml_home"], g["fair_ml_away"]) == (0.64, -178, 178)
    sp, tot, ml = g["markets"]
    # spread: market best DraftKings -105; featured = Bovada (affiliate) at the IDENTICAL bet HOME -3.5, its own EV
    assert {k: sp["market_best"][k] for k in ("book", "odds")} == {"book": "DraftKings", "odds": -105}
    assert sp["featured_status"] == OS.AFFILIATE
    assert pd.Timestamp(sp["market_best"]["exp"], unit="s", tz="UTC") <= pd.Timestamp(g["cutoff_utc"])   # by cutoff
    f = sp["featured"]
    assert (f["book"], f["line"], f["odds"], f["affiliate"]) == ("Bovada", -3.5, -115, True)
    assert f["ev"] == round(OS.ev(0.52, 0.48, _dec(-115)), 4) != sp["ev"] and sp["featured_is_market_best"] is False
    assert f["devigged_probability"] == 0.51 and sp["devigged_probability"] == 0.5             # each book's own de-vig
    # total: no affiliate quotes UNDER 145.5 -> best non-affiliate, flagged as such; BetOnline -3.0 never mixed in
    assert tot["featured_status"] == OS.NON_AFFILIATE and tot["featured"]["book"] == "FanDuel"
    assert ml["featured"]["book"] == "Bovada" and ml["featured_is_market_best"] is True
    assert all(m["featured"]["link"] is None for m in g["markets"])                           # links unverified


def test_props_quoted_rows_featured_and_compact_model_only_table():
    p, qa = _build()
    pr = p["props"]
    assert qa["PAGES_ROW_QA"] == "PASS" and len(pr["quoted"]) == 6
    m = pr["quoted"][0]["market"]
    assert {k: m["market_best"][k] for k in ("book", "odds")} == {"book": "Fliff", "odds": 105}
    assert m["featured"]["book"] == "BetOnline"
    assert m["featured"]["ev"] == round(OS.ev(0.53, 0.47, _dec(-110)), 4) and m["featured_is_market_best"] is False
    assert pr["model_only"]["stats"] == ["REB", "AST", "FG3M"] and len(pr["model_only"]["rows"]) == 6
    assert pr["model_only"]["rows"][0][3] == [10.0, 10.0, 10.0]                                # one row per player


def test_no_matching_quote_is_model_only_and_unsupported_props_are_not_invented():
    lines, goffers, brows, boffers = _slate(n_games=1, players=1, stats=("PTS", "REB"), quoted_stats=("PTS",))
    boffers = {k: [c for c in v if c["book"] == "williamhill_us"] for k, v in boffers.items()}   # only 13.5 offered
    p, qa = _build((lines, goffers, brows, boffers))
    m = p["props"]["quoted"][0]["market"]
    assert m["featured"] is None and m["featured_status"] == OS.NONE                          # no book at 12.5 OVER
    assert {q["stat"] for q in p["props"]["quoted"]} == {"PTS"} and p["props"]["model_only"]["stats"] == ["REB"]


def test_qa_detects_a_tampered_featured_ev_and_a_mislabelled_market_best():
    sl = _slate()
    p, _ = _build(sl)
    p["games"][0]["markets"][0]["featured"]["ev"] = p["games"][0]["markets"][0]["ev"]          # carried-over EV
    assert PG.qa(p, sl[0], GXP.LINE_COLS, sl[1], sl[2], MXP.BOARD_COLS, sl[3], AT)["PAGES_ROW_QA"] == "FAIL"
    p, _ = _build(sl)
    p["games"][0]["markets"][0]["featured_is_market_best"] = True
    with pytest.raises(PG.PagesQAError, match="market-best"):
        PG.validate(p)
    p, _ = _build(sl)
    p["games"][0]["markets"][0]["featured"]["line"] = -3.0                                    # another line's offer
    with pytest.raises(PG.PagesQAError, match="identical bet"):
        PG.validate(p)
    p, _ = _build(sl)
    p["games"][0]["markets"][0]["featured"]["link"] = "https://example.test/x"
    with pytest.raises(PG.PagesQAError, match="unverified"):
        PG.validate(p)


def test_forbidden_keys_are_refused():
    p, _ = _build()
    p["games"][0]["pmf_sha256"] = "x"
    with pytest.raises(PG.PagesQAError, match="forbidden"):
        PG.validate(p)


def test_pregame_strips_prices_of_closed_games_but_keeps_projections():
    p, _ = _build()
    later = AT + pd.Timedelta(hours=1, minutes=30)                                           # game 0 cutoff = AT + 1 h
    q = PG.pregame(p, later)
    g0, g1 = q["games"]
    assert g0["status"] == PG.CLOSED and g0["markets"] == [] and g0["proj_home"] == 74.2
    assert g1["status"] == PG.OPEN and len(g1["markets"]) == 3
    assert all(r["market"] is None for r in q["props"]["quoted"] if r["g"] == 0)
    assert all(r["projection"] is not None for r in q["props"]["quoted"])
    PG.verify_published(p, q)
    PG.validate(q)
    bad = json.loads(json.dumps(q))
    bad["games"][1]["markets"][0]["featured"]["odds"] = 999
    with pytest.raises(PG.PagesQAError):
        PG.verify_published(p, bad)


def test_no_featured_offer_once_the_build_is_past_cutoff():
    p, qa = _build(at=AT + pd.Timedelta(hours=1, minutes=1))                                 # game 0 past its cutoff
    assert qa["PAGES_ROW_QA"] == "PASS"
    assert all(m["featured"] is None for m in p["games"][0]["markets"])
    assert all(m["featured"] is not None for m in p["games"][1]["markets"])


def test_pages_render_self_contained_with_embedded_data_and_freshness_guards():
    p, _ = _build()
    f = PG.files(p)
    assert sorted(f) == sorted(PG.FILES)
    for name in (PG.GAMES_FILE, PG.PROPS_FILE):
        h = f[name]
        assert "<script src" not in h and "http://" not in h and "https://" not in h        # no external requests
        assert "valid_until" in h and "page_expire_sec" in h and 'rel="sponsored nofollow noopener"' in h
        assert "</script><script>" in h and h.count("</script>") == 2                         # data blob cannot break out
    assert '"games"' in f[PG.GAMES_FILE] and '"quoted"' not in f[PG.GAMES_FILE]               # each page: its own data
    for name in (PG.GAMES_FILE, PG.PROPS_FILE):                                               # one clock, replay-able
        js = f[name].split("<script>")[-1]
        assert js.count("Date.now()") == 1 and "RP?window.CBB_REPLAY_NOW:Date.now()" in js and not re.search(r"CBB_REPLAY_NOW\s*=[^=]", js)
    assert '"quoted"' in f[PG.PROPS_FILE] and '"markets"' not in f[PG.PROPS_FILE]


def test_html_escaping_of_hostile_names():
    sl = _slate(n_games=1, players=1, stats=("PTS",))
    sl[2][0][MXP.BOARD_COLS.index("Player")] = "</script><img src=x onerror=alert(1)>"
    p, qa = _build(sl)
    h = PG.render_props(p)
    assert "</script><img" not in h and "\\u003c/script\\u003e" in h


def test_9_large_slate_stays_compact_and_memory_bounded():
    sl = _slate(n_games=80, players=13, stats=STATS, quoted_stats=("PTS", "REB", "AST", "PRA"))
    tracemalloc.start()
    t0 = time.perf_counter()
    p, qa = _build(sl)
    f = PG.files(p)
    secs = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert qa["PAGES_ROW_QA"] == "PASS" and qa["prop_rows_quoted"] == 80 * 13 * 4
    assert qa["model_only_players"] == 80 * 13
    sizes = {k: len(v.encode()) for k, v in f.items()}
    per_row = sizes[PG.DATA_FILE] / qa["prop_rows_quoted"]
    assert max(sizes.values()) < 4_000_000 and per_row < 700, (sizes, per_row)                # publisher cap is 5 MB
    assert peak < 200 * 1024 * 1024 and secs < 60, (peak, secs)


# ============================================================================ end to end through the real Board builders
def test_end_to_end_real_board_pricing_offers_out_pages_and_qa():
    """Real joint game PMF + real player PMF priced by the production Board builders; offers_out feeds the pages; the
    featured Bovada spread is the identical bet at Bovada's own price; a Bovada offer at another line is ignored."""
    from cbb_platform.game import forecast as GF, markets as GM, model as GMod, params as GP
    from cbb_platform.prod import game_quotes as GQ
    from tests import test_game_markets_prod as TG, test_market_contract as TM

    eot = GP.endgame_ot()
    v = GMod.VarianceParams(**GP.game_model()["variance"])
    g = GF.canonical(GMod.build(GMod.targets(76.0, 70.0, 8, v), eot))
    row = {"game_id": "G1", "home_team_id": "TH", "away_team_id": "TA", "scheduled_tip_utc": TG.TIP.isoformat(),
           "cutoff_utc": (TG.TIP - pd.Timedelta(hours=1)).isoformat(), "forecast_id": "F1", "model_version": "m",
           "ratings_state_id": "TR-x", "player_model_version": "p", "pmf_sha256": g.sha256(), "h_min": g.h_min,
           "a_min": g.a_min, "rows": g.p.shape[0], "cols": g.p.shape[1], "pmf_zlib": GF.encode(g),
           **{k.lower(): v for k, v in GM.summary(g).items()}}
    ev = TG._event()
    dk = ev["bookmakers"][0]
    bov = {"key": "bovada", "markets": [
        {"key": "spreads", "outcomes": [{"name": "Home U", "price": -120, "point": -5.5},
                                        {"name": "Away U", "price": 100, "point": 5.5}]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": -110, "point": 140.5},       # another line
                                       {"name": "Under", "price": -110, "point": 140.5}]}]}
    ev["bookmakers"] = [dk, bov]
    q = GQ.parse([ev], {"e1": ("G1", "TH", "TA")}, TG.TIDX, TG.NOW, "GQ1")
    q["collector_received_at"] = pd.to_datetime(q["collector_received_at"], utc=True)
    goffers: dict = {}
    lines, _ = GXP.board_rows(pd.DataFrame([row]), q, {"TH": "Home U", "TA": "Away U"}, TG.NOW, offers_out=goffers)
    at = TM.CUT - pd.Timedelta(minutes=5)
    boffers: dict = {}
    prows = TM.q([("draftkings", 10.5, "OVER", -110), ("draftkings", 10.5, "UNDER", -110),
                  ("bovada", 10.5, "OVER", -125), ("bovada", 10.5, "UNDER", -105)])
    brows, _, _, _ = MXP.board(TM._pmfs(), TM._obs(prows), {"T-A": "Alpha", "T-B": "Beta"}, {}, at, offers_out=boffers)
    # the pages are built at each board's own instant (two fixture slates with different clocks): games, then props
    pg = PG.payload(lines, GXP.LINE_COLS, goffers, [], MXP.BOARD_COLS, {}, TG.NOW, DAY)
    assert PG.qa(pg, lines, GXP.LINE_COLS, goffers, [], MXP.BOARD_COLS, {}, TG.NOW)["PAGES_ROW_QA"] == "PASS"
    sp = next(m for m in pg["games"][0]["markets"] if m["market"] == "Spread")
    best = dict(zip(GXP.LINE_COLS, next(r for r in lines if r[GXP.LINE_COLS.index("MARKET_TYPE")] == "SPREAD")))
    assert (sp["side"], sp["line"]) == (best["SIDE"], best["LINE"])                # market best = the Board's row
    assert sp["market_best"]["book"] == OS.book(OS.registry(), best["BOOK"])["name"] and sp["ev"] == round(best["EV_NET"], 4)
    f = sp["featured"]
    assert f["book"] == "Bovada" and (f["side"], f["line"]) == (sp["side"], sp["line"])
    c = next(c for c in goffers["G1"]["cands"] if c["book"] == "bovada" and c["market_type"] == "SPREAD"
             and c["side"] == sp["side"])
    assert f["ev"] == round(c["ev"], 4) and f["odds"] == (-120 if sp["side"] == "HOME" else 100)
    tot = next(m for m in pg["games"][0]["markets"] if m["market"] == "Game Total")
    assert (tot["featured"]["side"], tot["featured"]["line"]) == (tot["side"], tot["line"])
    want = ("Bovada", OS.AFFILIATE) if tot["line"] == 140.5 else ("DraftKings", OS.NON_AFFILIATE)   # only that line's books
    assert (tot["featured"]["book"], tot["featured_status"]) == want
    pp = PG.payload([], GXP.LINE_COLS, {}, brows, MXP.BOARD_COLS, boffers, at, DAY)
    assert PG.qa(pp, [], GXP.LINE_COLS, {}, brows, MXP.BOARD_COLS, boffers, at)["PAGES_ROW_QA"] == "PASS"
    m = pp["props"]["quoted"][0]["market"]
    assert m["featured"]["book"] == "Bovada" and m["featured"]["line"] == m["line"] == 10.5
    bc = next(c for c in boffers[("G-1", "P-1", "PTS")] if c["book"] == "bovada" and c["side"] == m["side"])
    assert m["featured"]["ev"] == round(bc["ev_net"], 4) and m["featured"]["devigged_probability"] == round(bc["fair_p"], 4)
    assert len(pp["props"]["model_only"]["rows"]) == 2                              # P-2 and P-9: no quote


def test_embed_height_message_matches_the_wizardofodds_host_listener():
    """The WoO page template resizes an iframe only from origin sportsodds.wizardofodds.com with event.data.frameHeight
    (the football pages' contract); the CBB pages send frameHeight in the same message as the cbb-embed-height type."""
    p = PG.payload([], GXP.LINE_COLS, {}, [], MXP.BOARD_COLS, {}, pd.Timestamp("2026-12-09T15:00Z"), "2026-12-09")
    for page in PG.files(p).values():
        if page.lstrip().startswith("<!doctype"):
            assert "frameHeight:h" in page and "type:'cbb-embed-height'" in page


def test_embed_height_tracks_content_so_the_frame_contracts_and_follows_width_changes():
    """2026-12-18: the height is the content's (body bottom), not documentElement.scrollHeight, which inside an iframe is
    never below the frame's own height (the frame could grow but never shrink). A ResizeObserver re-sends on any
    content size change (filters, Show more, width/orientation, fonts); identical heights are not re-sent."""
    p = PG.payload([], GXP.LINE_COLS, {}, [], MXP.BOARD_COLS, {}, pd.Timestamp("2026-12-09T15:00Z"), "2026-12-09")
    for page in PG.files(p).values():
        if page.lstrip().startswith("<!doctype"):
            assert "document.documentElement.scrollHeight" not in page
            assert "document.body.getBoundingClientRect().bottom" in page
            assert "new ResizeObserver(fit).observe(document.body)" in page
            assert "if(h===fitH)return" in page
            assert not re.search(r"\d+vh", page)                    # no viewport-height styling: no resize feedback loop


def test_pages_are_light_only_in_the_football_visual_system():
    """2026-12-17: the CBB pages use the WizardOfOdds football (Massey) light design in every browser color scheme:
    no prefers-color-scheme switch, color-scheme light, cream page, white cards, dark-green table headers."""
    p = PG.payload([], GXP.LINE_COLS, {}, [], MXP.BOARD_COLS, {}, pd.Timestamp("2026-12-09T15:00Z"), "2026-12-09")
    for page in [*PG.files(p).values(), PG.render_index(p)]:
        if page.lstrip().startswith("<!doctype"):
            assert "prefers-color-scheme" not in page and "<meta name='color-scheme' content='light'>" in page
    assert "color-scheme:light" in PG._CSS and "#faf6ec" in PG._CSS and "#0f4d2a" in PG._CSS and "--card:#fff" in PG._CSS


def test_football_identity_survives_embedding_and_closed_markets():
    """2026-12-18: the green band with its gold rule stays in the CMS iframe (only the repeated h1 is hidden, a short
    label replaces it); every matchup card and every props matchup band carries the green/gold identity and a betting
    status pill whether or not any sportsbook market is open; closed games render no price."""
    p = PG.payload([], GXP.LINE_COLS, {}, [], MXP.BOARD_COLS, {}, pd.Timestamp("2026-12-09T15:00Z"), "2026-12-09")
    f = PG.files(p)
    css = PG._CSS
    assert "body.embed header{background:none" not in css and "body.embed .kick{display:block}" in css
    assert ".gh{" in css and "border-bottom:3px solid var(--gold)}" in css and ".gh h2{" in css
    assert ".st.closed{" in css and "tr.grp>td{" in css and ".wpbar{" in css and ".kg{" in css
    assert "--gold-soft:#fbf4df" in css and "--away:#c49a32" in css            # woo-football.css tokens
    for name in (PG.GAMES_FILE, PG.PROPS_FILE):
        assert "<div class='kick'>College basketball · " in f[name] and "<h1>CBB " in f[name]
    g = f[PG.GAMES_FILE]
    assert "function card(g,closed)" in g and "const head=card(g,closed);" in g      # card for open, closed, PO
    assert "'<span class=\"st closed\">Betting closed</span>'" in g
    assert "Sportsbook prices are no longer shown for this game." in g
    pr = f[PG.PROPS_FILE]
    assert "function band(g)" in pr and "const grp=!PO&&sel.so.value==='tip'" in pr
    assert "No open player-prop prices." in pr
