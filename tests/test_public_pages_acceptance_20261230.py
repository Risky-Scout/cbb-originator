"""Regression for the 2026-12-30 website acceptance defects (rendered-browser evidence in the acceptance package):
D1 the WoO CMS host ignores iframe heights over 100,000 px, so pages must stay bounded (paged, never an unbounded
"show more"); D2 game tables were clipped at content widths 761-~830 px; D3 the full-mode directory root rendered a
static V1 board with no price expiry; plus the empty-slate, malformed-data, ET-time and newer-publication behaviour."""
import copy
import json
import re

from cbb_platform.prod import public_pages as PG


def _payload():
    return {"slate_date": "2026-12-30", "generated_at": "2026-12-30T18:22:10+00:00", "page_stale_sec": 1800,
            "page_expire_sec": 10800, "mode": PG.FULL, "actionability_validated": False,
            "disclaimer": "Model output for information only.",
            "disclosures": {"affiliate": "Featured sportsbook disclosure.", "jurisdiction": "Bet only where legal."},
            "games": [], "props": {"games": [], "quoted": [], "model_only": {"stats": [], "rows": []}}}


def test_games_and_props_are_paged_with_bounded_pages():
    p = _payload()
    g, pr = PG.render_games(p), PG.render_props(p)
    for page in (g, pr):
        assert "<div id='pg' class='pager' hidden></div>" in page
        assert "lim+=150" not in page and "id='more'" not in page            # no unbounded growth
    assert "const GPAGE=12;" in g and "gs.slice(gpage*GPAGE,(gpage+1)*GPAGE)" in g
    assert "const PPAGE=100;" in pr and "r.slice(ppage*PPAGE,(ppage+1)*PPAGE)" in pr
    assert "gpage=0;render();" in g and "ppage=0;render();" in pr              # a filter change returns to page 1


def test_game_cards_never_clip_their_tables():
    css = PG._CSS
    assert "overflow:hidden;\"" not in css.split(".game{")[1].split("}")[0]
    assert ".gb{padding:12px 14px 14px;overflow-x:auto}" in css
    assert "@media (max-width:960px){" in css and "@media (max-width:760px){" not in css


def test_full_mode_root_is_a_links_only_landing_page():
    p = _payload()
    p["games"] = [{"matchup": "A @ B", "markets": [{"market_best": {"book": "Bovada", "odds": -110}}]}]
    idx = PG.render_index(p)
    assert "games.html" in idx and "props.html" in idx and "CBB Model Board" in idx
    assert "Bovada" not in idx and "-110" not in idx and "<script" not in idx   # no data, nothing that can go stale
    assert "Featured sportsbook disclosure." in idx and "Bet only where legal." in idx
    assert "noindex" in idx
    po = dict(p, mode=PG.PROJECTION_ONLY)
    assert "CBB Model Projections" in PG.render_index(po) and "Featured sportsbook" not in PG.render_index(po)


def test_web_publish_full_mode_uses_the_landing_page():
    import inspect
    from cbb_platform.prod import web_publish as WP
    src = inspect.getsource(WP)
    assert '"index.html": PG.render_index(pub2)' in src and "PUB.render_html(pub)" not in src


def test_states_empty_malformed_times_and_newer_publication():
    g = PG.render_games(_payload())
    assert "No games are scheduled for this slate." in g
    assert "This page could not be loaded." in g                                    # malformed embedded data
    assert "timeZone:'America/New_York'" in g and "document.getElementById('upd').textContent=et(gen);" in g
    assert "Reload the page for current prices." in g
    assert "fetch('cbb_public_v2.json',{cache:'no-store'})" in g and "id='newer'" in g
    assert "location.reload()" in g and "setInterval(newer,300000)" in g
    assert "location.reload();" not in g.split("function newer()")[1].split("setInterval")[0]   # never reloads by itself


def test_status_pill_does_not_say_open_when_every_price_has_expired():
    g = PG.render_games(_payload())
    assert "g.markets.some(m=>mopen(m,g.cutoff_utc))" in g and "Prices expired" in g


def test_iframe_height_message_contract_unchanged():
    for page in (PG.render_games(_payload()), PG.render_props(_payload())):
        assert "frameHeight:h" in page and "type:'cbb-embed-height'" in page


def test_ev_is_labelled_as_a_model_estimate():
    g, pr = PG.render_games(_payload()), PG.render_props(_payload())
    for page in (g, pr):
        assert "Model EV (best)" in page and ">EV (best)<" not in page
        assert "it is an estimate, not a prediction of actual results" in page
    assert "Model EV above 0 only" in g and "Positive EV only" not in g
    assert "Sort: model EV" in g and "Sort: model EV" in pr
