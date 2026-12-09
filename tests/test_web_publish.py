"""FINAL-READINESS 2026-12-09: the dormant CBB website publisher (prod/web_publish.py). Synthetic trees only."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pytest

from cbb_platform.prod import exports as EX, public_contract as PUB, web_publish as WP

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


def _stage(tmp_path, generated_at=NOW - pd.Timedelta(minutes=5), qa="PASS", day=DAY, games=None, props=None):
    games = games if games is not None else [_game("A @ H", "2026-12-09 19:00"), _game("B @ C", "2026-12-09 15:30")]
    props = props if props is not None else [_prop("A @ H", "2026-12-09 19:00"), _prop("B @ C", "2026-12-09 15:30")]
    pay = PUB.payload(games, props, pd.Timestamp(generated_at).isoformat(), day)
    files = {"cbb_public_v1.json": json.dumps(pay, sort_keys=True), "index.html": PUB.render_html(pay),
             "qa_receipt.json": json.dumps({"WIZARDOFODDS_ROW_QA": qa, "generated_at": pay["generated_at"]})}
    exp = tmp_path / "exports"
    EX.activate_public(exp / DAY, files, pay["generated_at"])
    return exp


@pytest.fixture()
def web(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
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
