"""FINAL-READINESS 2026-12-09: the dormant CBB website publisher (prod/web_publish.py). Synthetic trees only."""
from __future__ import annotations

import json
import re
import os
from pathlib import Path

import pandas as pd
import pytest

from cbb_platform.prod import exports as EX, public_contract as PUB, public_pages as PG, web_publish as WP

DAY = "2026-12-09"
NOW = pd.Timestamp("2026-12-09T20:00Z")                     # 15:00 ET


def _game(game, tip, **k):
    r = dict.fromkeys(PUB.GAME_FIELDS)
    r.update(game=game, tip_et=tip, away_team="A", home_team="H", projected_away_score=70.1,
             projected_home_score=72.3, market="Spread", market_line=-2.5, model_line=-2.2, model_side="H",
             best_odds=-110, sportsbook="book", model_probability=0.52, devigged_probability=0.5, edge=0.02, ev=0.01)
    r.update(k)
    return r


def _prop(game, tip):
    r = dict.fromkeys(PUB.PROP_FIELDS)
    r.update(game=game, tip_et=tip, player="P", team="H", opponent="A", stat="PTS", projection=12.3, market_line=11.5,
             model_side="Over", best_odds=-115, sportsbook="book", model_probability=0.55, devigged_probability=0.51,
             edge=0.04, ev=0.02)
    return r


def _pages(generated_at, day, tips):
    """A minimal valid V2 payload: one game per tip (ET), each with one featured spread offer."""
    games, pgames, quoted = [], [], []
    gen = pd.Timestamp(generated_at)
    for i, tip in enumerate(tips):
        cut = None if tip is None else (pd.Timestamp(tip).tz_localize("America/New_York") - pd.Timedelta(hours=1)
                                        ).tz_convert("UTC")
        open_ = cut is not None and gen < cut
        feat = {"book": "Bovada", "affiliate": True, "side": "HOME", "line": -2.5, "odds": -115,
                "devigged_probability": 0.51, "edge": 0.01, "ev": -0.007,
                "valid_until": (cut or gen).strftime("%Y-%m-%dT%H:%M:%SZ"), "link": None,
                "link_status": "REDIRECT_UNVERIFIED"} if open_ else None
        m = {"market": "Spread", "bet": "H -2.5", "side": "HOME", "line": -2.5, "model_line": -2.2, "model_side": None,
             "model_probability": 0.52, "push_probability": 0.0, "devigged_probability": 0.5, "edge": 0.02, "ev": 0.01,
             "market_best": {"book": "DraftKings", "odds": -105,
                             "exp": int((cut or gen).timestamp())}, "books_quoted": 2, "featured": feat,
             "featured_status": "AFFILIATE" if feat else "NONE", "featured_is_market_best": False if feat else None}
        games.append({"matchup": f"A{i} @ H{i}", "away": f"A{i}", "home": f"H{i}", "tip_et": tip,
                      "cutoff_utc": None if cut is None else cut.isoformat(), "status": PG.OPEN, "proj_away": 70.1,
                      "proj_home": 72.3, "model_spread_home": -2.2, "model_total": 142.4, "p_home_win": 0.58,
                      "p_away_win": 0.42, "fair_ml_home": -138, "fair_ml_away": 138, "markets": [m]})
        pgames.append([f"A{i} @ H{i}", tip, None if cut is None else cut.isoformat()])
        quoted.append({"g": i, "player": "P", "team": f"H{i}", "opponent": f"A{i}", "stat": "PTS", "projection": 12.3,
                       "market": {**{k: m[k] for k in ("side", "model_side", "model_probability", "push_probability",
                                                       "devigged_probability", "edge", "ev", "market_best",
                                                       "featured_status", "featured_is_market_best")},
                                  "side": "OVER", "line": 11.5, "model_fair_odds": -120, "books_at_line": 2,
                                  "featured": None if feat is None else {**feat, "side": "OVER", "line": 11.5},
                                  }})
    p = {"contract": PG.CONTRACT_ID, "slate_date": day, "generated_at": gen.isoformat(), "disclaimer": PUB.DISCLAIMER,
         "actionability_validated": False, "disclosures": {"affiliate": "a", "jurisdiction": "j"},
         "page_stale_sec": PG.PAGE_STALE_SEC, "page_expire_sec": PG.PAGE_EXPIRE_SEC, "games": games,
         "props": {"games": pgames, "quoted": quoted, "model_only": {"stats": ["REB"], "rows": [[0, "Q", "H0", [4.1]]]}}}
    PG.validate(p)
    return p


def _stage(tmp_path, generated_at=NOW - pd.Timedelta(minutes=5), qa="PASS", day=DAY, games=None, props=None,
           pages_qa="PASS", drop=None, pages_generated_at=None):
    games = games if games is not None else [_game("A @ H", "2026-12-09 19:00"), _game("B @ C", "2026-12-09 15:30")]
    props = props if props is not None else [_prop("A @ H", "2026-12-09 19:00"), _prop("B @ C", "2026-12-09 15:30")]
    pay = PUB.payload(games, props, pd.Timestamp(generated_at).isoformat(), day)
    p2 = _pages(pages_generated_at or generated_at, day, [g["tip_et"] for g in games])
    files = {"cbb_public_v1.json": json.dumps(pay, sort_keys=True), "index.html": PUB.render_html(pay), **PG.files(p2),
             "qa_receipt.json": json.dumps({"WIZARDOFODDS_ROW_QA": qa, "generated_at": pay["generated_at"],
                                            "pages_v2": {"PAGES_ROW_QA": pages_qa}})}
    if drop:
        files.pop(drop)
    exp = tmp_path / "exports"
    EX.activate_public(exp / DAY, files, pay["generated_at"])
    return exp


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
    monkeypatch.setenv(WP.MODE_ENV, "FULL")                         # the full (priced) set: redistribution confirmed
    monkeypatch.setattr(WP, "redistribution_confirmed", lambda: True)
    w = tmp_path / "www" / "cbb"
    w.mkdir(parents=True)
    os.chmod(w, 0o755)
    return w


def _pub(exp, web, now=NOW):
    return WP.publish(now, export_root=exp, web_root=web)


def test_disabled_flag_reads_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "disabled")
    w = tmp_path / "missing"
    assert WP.publish(NOW, export_root=tmp_path / "none", web_root=w)["status"] == "DISABLED"
    assert not w.exists()
    monkeypatch.delenv(WP.FLAG)
    assert WP.publish(NOW, export_root=tmp_path / "none", web_root=w)["status"] == "DISABLED"
    assert WP.main(["rollback"]) == 0                                                # CLI: disabled, no receipt


def test_publish_activates_a_complete_version_atomically_and_drops_past_cutoff_rows(tmp_path, web):
    exp = _stage(tmp_path)
    r = _pub(exp, web)
    assert r["status"] == "PUBLISHED" and r["previous_version"] is None
    assert os.readlink(web / "current") == f"releases/{r['active_version']}"
    assert sorted(p.name for p in (web / "current").iterdir()) == sorted(WP.FILES)    # no qa_receipt / private files
    assert os.readlink(web / "index.html") == "current/index.html"
    pay = WP.contract_order(json.loads((web / "cbb_public_v1.json").read_text()))
    PUB.validate(pay)
    # 15:30 ET tip -> cutoff 14:30 ET, already passed at 15:00 ET: removed from both tabs; 19:00 tip kept
    assert [g["game"] for g in pay["tabs"][PUB.TABS[0]]] == ["A @ H"]
    assert [p["game"] for p in pay["tabs"][PUB.TABS[1]]] == ["A @ H"]
    assert r["rows"][PUB.TABS[0]] == {"published": 1, "removed_past_cutoff": 1}
    assert oct((web / "current" / "index.html").stat().st_mode & 0o777) == "0o644"
    assert _pub(exp, web)["status"] == "UNCHANGED"


def test_new_version_keeps_previous_for_rollback_and_prunes_older(tmp_path, web):
    names = []
    for i in range(3):
        exp = _stage(tmp_path, generated_at=NOW - pd.Timedelta(minutes=9 - i))
        names.append(_pub(exp, web)["active_version"])
    assert WP._versions(web) == names[1:]                                            # live + previous only
    rb = WP.rollback(web)
    assert rb == {"status": "ROLLED_BACK", "active_version": names[1], "from_version": names[2]}
    assert os.readlink(web / "current") == f"releases/{names[1]}"


@pytest.mark.parametrize("kw,reason", [
    ({"qa": "FAIL"}, None),                                   # activate_public never links a failed set
    ({"day": "2026-12-08"}, "NOT_TODAYS_SLATE"),
    ({"generated_at": NOW - pd.Timedelta(minutes=45)}, "SOURCE_STALE"),
    ({"games": [_game("B @ C", "2026-12-09 15:30")], "props": []}, "NO_PREGAME_ROWS"),
    ({"games": [_game("X @ Y", None)], "props": []}, "NO_PREGAME_ROWS"),             # unknown tip is not pregame
    ({"pages_qa": "FAIL"}, "SOURCE_PAGES_QA_NOT_PASS"),
    ({"drop": PG.PROPS_FILE}, "SOURCE_SET_INCOMPLETE"),                               # incomplete set: never mixed
    ({"drop": PG.DATA_FILE}, "SOURCE_SET_INCOMPLETE"),
    ({"pages_generated_at": NOW - pd.Timedelta(minutes=7)}, "PAGES_PAYLOAD_IS_FOR_ANOTHER_BUILD"),
])
def test_fail_closed_keeps_the_live_version(tmp_path, web, kw, reason):
    good = _pub(_stage(tmp_path / "g"), web)["active_version"]
    exp = _stage(tmp_path / "b", **kw)
    r = _pub(exp, web)
    assert r["status"] == "REFUSED" and (reason is None or r["reason"].startswith(reason)), r
    assert os.readlink(web / "current") == f"releases/{good}"


def test_unauthorized_target_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
    exp = _stage(tmp_path)
    w = tmp_path / "w"
    w.mkdir()
    os.chmod(w, 0o775)                                                                # group-writable
    assert _pub(exp, w)["reason"].startswith("TARGET_GROUP_OR_WORLD_WRITABLE")
    link = tmp_path / "link"
    link.symlink_to(w)
    assert _pub(exp, link)["reason"].startswith("TARGET_NOT_A_DIRECTORY")
    assert _pub(exp, tmp_path / "absent")["reason"].startswith("TARGET_NOT_A_DIRECTORY")
    assert not any(w.iterdir())


def test_tampered_source_row_is_refused(tmp_path, web):
    exp = _stage(tmp_path)
    src = exp / DAY / os.readlink(exp / DAY / "public") / "cbb_public_v1.json"
    pay = json.loads(src.read_text())
    pay["tabs"][PUB.TABS[0]][0]["internal_pmf"] = 1                                   # off-contract field
    src.write_text(json.dumps(pay))
    assert _pub(exp, web)["reason"].startswith("CONTRACT_INVALID")


def test_overdue_live_version_is_withdrawn_by_the_kill_switch(tmp_path, web):
    exp = _stage(tmp_path, games=[_game("A @ H", "2026-12-09 22:00")], props=[])
    _pub(exp, web)
    later = NOW + pd.Timedelta(hours=3, minutes=10)                                   # 18:10 ET, 22:00 tip still pregame
    r = _pub(exp, web, later)                                                         # source now stale too
    assert r["status"] == "REFUSED" and r["withdrawal"]["status"] == "WITHDRAWN"
    assert os.readlink(web / "current") == f"releases/{WP.UNAVAILABLE}"
    assert "temporarily unavailable" in (web / "index.html").read_text()
    assert len(WP._versions(web)) == 1                                                # data version kept for rollback
    assert WP.rollback(web)["status"] == "ROLLED_BACK"


def test_pages_v2_published_with_v1_and_closed_games_lose_every_price(tmp_path, web):
    r = _pub(_stage(tmp_path), web)
    assert r["status"] == "PUBLISHED" and r["rows"]["pages_v2"] == {"published": 2, "removed_past_cutoff": 2}
    for f in PG.FILES:
        assert os.readlink(web / f) == f"current/{f}"
    p2 = json.loads((web / PG.DATA_FILE).read_text())
    PG.validate(p2)
    closed, open_ = p2["games"][1], p2["games"][0]                                    # 15:30 tip: cutoff passed
    assert closed["status"] == PG.CLOSED and closed["markets"] == [] and closed["proj_home"] == 72.3
    assert open_["status"] == PG.OPEN and open_["markets"][0]["featured"]["book"] == "Bovada"
    assert p2["props"]["quoted"][1]["market"] is None and p2["props"]["quoted"][1]["projection"] == 12.3
    v1 = json.loads((web / "cbb_public_v1.json").read_text())
    assert v1["generated_at"] == p2["generated_at"]                                   # one build, one set
    h = (web / PG.GAMES_FILE).read_text()
    assert "B @ C" not in h or '"status":"CLOSED"' in h


def test_missing_pages_file_is_never_published_and_kill_switch_covers_every_page(tmp_path, web):
    exp = _stage(tmp_path, drop=PG.GAMES_FILE)
    r = _pub(exp, web)
    assert r["status"] == "REFUSED" and not (web / "current").exists()
    WP.withdraw(web)
    for f in WP.FILES:
        t = (web / f).read_text()
        assert "temporarily unavailable" in t or json.loads(t) == {"available": False}


def test_rollback_restores_a_complete_consistent_set(tmp_path, web):
    a = _pub(_stage(tmp_path / "a", generated_at=NOW - pd.Timedelta(minutes=8)), web)["active_version"]
    _pub(_stage(tmp_path / "b", generated_at=NOW - pd.Timedelta(minutes=2)), web)
    assert WP.rollback(web)["active_version"] == a
    gen = {json.loads((web / f).read_text())["generated_at"] for f in ("cbb_public_v1.json", PG.DATA_FILE)}
    assert gen == {(NOW - pd.Timedelta(minutes=8)).isoformat()}
    assert sorted(p.name for p in (web / "current").iterdir()) == sorted(WP.FILES)


def test_page_constants_match_the_publisher():
    assert PG.PAGE_STALE_SEC == WP.STALE_SOURCE_SEC and PG.PAGE_EXPIRE_SEC == WP.WITHDRAW_SEC


# ============================================================================ projection-only publication (12-13)
def test_full_mode_is_refused_until_redistribution_is_confirmed(tmp_path, web, monkeypatch):
    monkeypatch.setattr(WP, "redistribution_confirmed", lambda: False)
    rec = _pub(_stage(tmp_path), web)
    assert rec["status"] == "REFUSED" and rec["reason"] == "FULL_MODE_REDISTRIBUTION_NOT_CONFIRMED"
    assert not (web / "current").exists()
    monkeypatch.setenv(WP.MODE_ENV, "SOMETHING")
    assert _pub(_stage(tmp_path), web)["reason"].startswith("UNKNOWN_PUBLICATION_MODE")


def test_projection_only_is_the_default_and_carries_no_sportsbook_data(tmp_path, web, monkeypatch):
    monkeypatch.delenv(WP.MODE_ENV)
    monkeypatch.setattr(WP, "redistribution_confirmed", lambda: False)
    rec = _pub(_stage(tmp_path), web)
    assert rec["status"] == "PUBLISHED", rec
    assert rec["rows"]["pages_v2"]["mode"] == "PROJECTION_ONLY"
    live = web / "current"
    assert sorted(p.name for p in live.iterdir()) == sorted(WP.FILES)
    assert json.loads((live / "cbb_public_v1.json").read_text())["available"] is False
    p2 = json.loads((live / PG.DATA_FILE).read_text())
    assert p2["mode"] == "PROJECTION_ONLY" and all(g["markets"] == [] for g in p2["games"])
    assert all(q["market"] is None for q in p2["props"]["quoted"]) and not any(p2["disclosures"].values())
    for f in WP.FILES:                                # no book name, price or affiliate wording in data or markup
        t = re.sub(r"<script>.*?</script>", "", (live / f).read_text(), flags=re.S)   # page code itself is inert
        for word in ("DraftKings", "Bovada", "-105", "-115", "Affiliate", "affiliate", "EV at this price"):
            assert word not in t, (f, word)
    games = (live / PG.GAMES_FILE).read_text()
    assert "CBB Game Projections" in games and "70.1" in games       # projections are published
    assert "games.html" in (live / "index.html").read_text()
    assert (web / "games.html").resolve() == (live / PG.GAMES_FILE).resolve()


def test_projection_only_version_is_withdrawn_when_overdue(tmp_path, web, monkeypatch):
    monkeypatch.delenv(WP.MODE_ENV)
    assert _pub(_stage(tmp_path), web)["status"] == "PUBLISHED"
    late = NOW + pd.Timedelta(hours=2, minutes=56)               # live version > 3 h old; a 19:00 ET game still pregame
    rec = WP.publish(late, export_root=_stage(tmp_path), web_root=web)
    assert rec["status"] == "REFUSED" and rec["withdrawal"]["status"] == "WITHDRAWN"


def test_registry_records_owner_confirmation_and_full_mode_needs_explicit_request(monkeypatch):
    """2026-12-15: the owner confirmed public display of Odds API prices/names and CBBD names/schedules. The registry
    records it (not rendered publicly); FULL is still chosen only when the publisher env asks for it, and links stay off
    until every redirect is verified."""
    reg = WP.OSEL.registry()
    assert WP.redistribution_confirmed() is True
    assert reg["redistribution_confirmation"]["status"] == "CONFIRMED"
    assert reg["redirect"]["status"] == "UNVERIFIED" and all(a["link_status"] == "UNVERIFIED" for a in reg["affiliates"])
    monkeypatch.delenv(WP.MODE_ENV, raising=False)
    assert WP.publication_mode() == WP.PG.PROJECTION_ONLY
    monkeypatch.setenv(WP.MODE_ENV, "FULL")
    assert WP.publication_mode() == WP.PG.FULL
