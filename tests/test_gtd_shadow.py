"""GTD_SHADOW_GATE_V1 prospective evaluator (read-only; single-look decision)."""
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import gtd_shadow as GS, inputs as IN, selection_audit as SA

ROOT = Path(__file__).resolve().parents[1]


def test_frozen_constants_match_production_shadow_and_the_declared_protocol():
    assert GS.DELTA == IN.SHADOW_STATUS_LOGIT_DELTA["GTD"]
    assert IN.STATUS_LOGIT_DELTA == {}                       # incumbent prices no GTD shift
    proto = json.loads((ROOT / "docs" / "governance" / "GTD_SHADOW_GATE_V1.json").read_text())
    assert proto["gate_id"] == GS.GATE_ID and proto["t0"] == GS.T0 == proto["declared_at"]
    assert f">= {GS.MIN_ROWS} rows from >= {GS.MIN_GAMES} distinct games" in proto["gate_all_required"][0]


def test_shadow_p_equals_the_production_shadow_column():
    rows = pd.DataFrame({"game_id": "G", "team_id": "A", "player_id": ["a", "b", "c"], "p_play": [0.8, 0.3, 0.6],
                         "min_mu": [20.0, 5.0, 12.0], "min_sigma": 4.0, "role_diagnostic": "ROTATION"})
    for s in IN.L.STATS:
        rows[f"{s}_mu"] = 1.0
    av = pd.DataFrame({"game_id": "G", "player_id": ["a", "b", "c"], "status": ["GTD", "GTD", "NO_REPORT"],
                       "received_at": pd.Timestamp("2026-12-12T12:00Z")})
    out, _ = IN.apply_availability(rows, av)
    out = out.set_index("player_id")
    np.testing.assert_allclose(GS.shadow_p(out.loc[["a", "b"], "p_play_base"]), out.loc[["a", "b"], "p_play_shadow_s10"])
    assert (out.loc[["a", "b"], "p_play"] == out.loc[["a", "b"], "p_play_base"]).all()     # incumbent unshifted


def _fixture(tmp_path, n_games, played_every, executed="2026-12-13T23:00:00Z", status="GTD"):
    fr = tmp_path / "forecasts"
    day, sid = "2026-12-13", "F1"
    (fr / day / sid).mkdir(parents=True)
    rows, box, games = [], [], [f"G{i}" for i in range(n_games)]
    for i, g in enumerate(games):
        for t in ("A", "B"):
            for k in range(6):
                pid = f"{g}{t}{k}"
                st = status if (t == "A" and k == 0) else "NO_REPORT"
                rows.append({"game_id": g, "team_id": t, "player_id": pid, "p_play": 0.6, "p_play_base": 0.6,
                             "availability_status": st, "player_suppression": ""})
                gtd_played = (i % played_every == 0)
                if st != status or gtd_played:
                    box.append({"canonical_game_id": g, "canonical_team_id": t, "canonical_player_id": pid,
                                "minutes": 20})
                else:                                       # the GTD player has a 0-minute line (did not play)
                    box.append({"canonical_game_id": g, "canonical_team_id": t, "canonical_player_id": pid,
                                "minutes": 0})
    pd.DataFrame(rows).to_parquet(fr / day / sid / "forecast_players.parquet")
    (fr / "index.jsonl").write_text(json.dumps({"status": "FORECAST", "slate_date": day, "snapshot_id": sid,
                                                "executed_at": executed, "games": games,
                                                "cutoffs": {g: "2026-12-14T00:30:00Z" for g in games}}) + "\n")
    db = tmp_path / "inc.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create schema flagship")
    b = pd.DataFrame(box)
    con.execute("create table flagship.player_game_outcomes as select * from b")
    con.close()
    return fr, db


def test_accumulating_below_sample_and_no_decision_written(tmp_path):
    fr, db = _fixture(tmp_path, 20, 5)
    r = GS.evaluate(fr, db, tmp_path / "out")
    assert r["rows"] == 20 and r["games"] == 20 and r["status"] == GS.ACCUMULATING
    assert r["played_rate"] == pytest.approx(0.2)
    assert not (tmp_path / "out" / "decision.json").exists() and (tmp_path / "out" / "latest.json").exists()


def test_pass_when_gtd_players_rarely_play_and_decision_is_written_once(tmp_path):
    fr, db = _fixture(tmp_path, 220, 5)                    # played 20% vs priced 0.60: the -0.86 shift helps
    r = GS.evaluate(fr, db, tmp_path / "out", now="2026-12-20T00:00Z")
    assert r["status"] == GS.PASS and r["gates"] == {"sample": True, "log_loss": True, "brier": True}
    assert r["log_loss_diff"] < 0 and r["log_loss_diff_ci95"][1] < 0
    first = json.loads((tmp_path / "out" / "decision.json").read_text())
    # a later look never rewrites the decision, even if the data would now say otherwise
    fr2, db2 = _fixture(tmp_path / "later", 220, 1)       # everyone played: the shift would now hurt
    r2 = GS.evaluate(fr2, db2, tmp_path / "out", now="2026-12-27T00:00Z")
    assert r2["status"] == GS.PASS and json.loads((tmp_path / "out" / "decision.json").read_text()) == first


def test_fail_retains_incumbent_when_gtd_players_play(tmp_path):
    fr, db = _fixture(tmp_path, 220, 1)
    r = GS.evaluate(fr, db, tmp_path / "out")
    assert r["status"] == GS.FAIL and not r["gates"]["log_loss"]


def test_population_excludes_pre_t0_snapshots_and_other_statuses(tmp_path):
    fr, db = _fixture(tmp_path, 30, 2, executed="2026-12-11T23:00:00Z")
    assert GS.evaluate(fr, db)["rows"] == 0                 # last snapshot before T0: not in the population
    fr, db = _fixture(tmp_path / "q", 30, 2, status="QUESTIONABLE")
    r = GS.evaluate(fr, db)
    assert r["rows"] == 0 and r["reporting_only_statuses"]["QUESTIONABLE"]["rows"] == 30


def test_incomplete_games_are_not_scored(tmp_path):
    fr, db = _fixture(tmp_path, 5, 1)
    con = duckdb.connect(str(db))
    con.execute("delete from flagship.player_game_outcomes where canonical_team_id = 'B'")
    con.close()
    assert GS.evaluate(fr, db)["rows"] == 0


def test_daily_audit_monitors_are_isolated(tmp_path, monkeypatch):
    from cbb_platform.prod import state as ST
    ops = tmp_path / "prod" / "ops"
    ops.mkdir(parents=True)
    out = tmp_path / "audit"
    out.mkdir()
    monkeypatch.setattr(ST, "current", lambda root: (_ for _ in ()).throw(RuntimeError("no state")))
    r = SA.monitors(ops, out, pd.Timestamp("2026-12-12T14:15Z"))
    assert r["gtd_shadow"]["status"] == "SKIPPED_NO_STATE" and "state_error" in r
    fr, db = _fixture(tmp_path / "f", 20, 5)
    (ops / "forecasts").symlink_to(fr)
    monkeypatch.setattr(ST, "current", lambda root: {"increment_db": db})
    r = SA.monitors(ops, out, pd.Timestamp("2026-12-14T14:15Z"))
    assert r["gtd_shadow"]["status"] == GS.ACCUMULATING and r["gtd_shadow"]["rows"] == 20
    assert r["lineup_reliability"]["status"] == "SHADOW_NO_PASSING_RELIABILITY"
    assert json.loads((out / "monitors.json").read_text())["gtd_shadow"]["rows"] == 20
    monkeypatch.setattr(GS, "evaluate", lambda *a, **k: 1 / 0)
    r = SA.monitors(ops, out, pd.Timestamp("2026-12-15T14:15Z"))
    assert r["gtd_shadow"]["status"] == "ERROR" and r["lineup_reliability"]["status"] == "SHADOW_NO_PASSING_RELIABILITY"


def test_only_pre_cutoff_snapshots_count(tmp_path):
    """A snapshot executed at/after a game's cutoff (or carrying no cutoff) is never prospective evidence; the game
    falls back to its last pre-cutoff snapshot."""
    fr = tmp_path / "f"
    for sid in ("F1", "F2"):
        (fr / "2026-12-13" / sid).mkdir(parents=True)
        pd.DataFrame({"game_id": ["G1", "G2", "G3"], "team_id": "A", "player_id": ["a", "b", "c"], "p_play": 0.5,
                      "p_play_base": 0.5, "availability_status": "GTD", "player_suppression": ""}
                     ).to_parquet(fr / "2026-12-13" / sid / "forecast_players.parquet")
    cut = {"G1": "2026-12-13T20:00:00Z", "G2": "2026-12-13T20:00:00Z"}          # G3 has no cutoff
    idx = [{"status": "FORECAST", "slate_date": "2026-12-13", "snapshot_id": "F1", "executed_at": "2026-12-13T15:00:00Z",
            "games": ["G1", "G2", "G3"], "cutoffs": cut},
           {"status": "FORECAST", "slate_date": "2026-12-13", "snapshot_id": "F2", "executed_at": "2026-12-13T20:00:00Z",
            "games": ["G1", "G2", "G3"], "cutoffs": cut}]
    (fr / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in idx))
    got = GS.last_snapshot_rows(fr, t0="2026-12-13T00:00:00Z")
    assert sorted(got.game_id) == ["G1", "G2"] and set(got.snapshot_id) == {"F1"}
