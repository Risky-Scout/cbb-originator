"""S12 prospective RotoWire lineup reliability monitor (P1 activation evidence)."""
import json

import duckdb
import pandas as pd
import pytest

from cbb_platform.prod import lineup_reliability_s12 as LR


def test_wilson_lower_bound_is_below_the_rate_and_tightens_with_n():
    assert LR.wilson_lower(10, 10) < 1.0
    assert LR.wilson_lower(900, 1000) > LR.wilson_lower(9, 10)
    assert LR.wilson_lower(0, 0) == 0.0


def test_gate_states():
    assert LR.gate({"team_games": 500, "r_q05": 0.99}, None) == "SHADOW_NO_PASSING_RELIABILITY"
    assert LR.gate({"team_games": 10, "r_q05": 0.99}, 0.9) == "SHADOW_ACCUMULATING"
    assert LR.gate({"team_games": 300, "r_q05": 0.85}, 0.9) == "SHADOW_RELIABILITY_BELOW_THRESHOLD"
    assert LR.gate({"team_games": 300, "r_q05": 0.95}, 0.9) == "ACTIVE"


def test_measure_scores_the_last_snapshot_against_box_starters(tmp_path):
    fr = tmp_path / "forecasts"
    day, sid = "2026-12-01", "F1"
    (fr / day / sid).mkdir(parents=True)
    players = [f"p{i}" for i in range(8)]
    pd.DataFrame({"game_id": "G", "team_id": "A", "player_id": players,
                  "rw_lineup_role": ["PROJECTED_DEPTH_CHART"] * 5 + ["NOT_ON_SLATE"] * 3,
                  "rw_lineup_coverage": ["COMPLETE"] * 8}).to_parquet(fr / day / sid / "forecast_players.parquet")
    (fr / "index.jsonl").write_text(json.dumps({"status": "FORECAST", "slate_date": day, "snapshot_id": sid,
                                                "executed_at": "2026-12-01T23:00:00Z", "games": ["G"]}) + "\n")
    db = tmp_path / "inc.duckdb"
    con = duckdb.connect(str(db))
    con.execute("create schema flagship")
    box = pd.DataFrame({"canonical_game_id": "G", "canonical_team_id": "A", "canonical_player_id": players,
                        "starter": [True, True, True, True, False, True, False, False]})   # p4 projected, p5 started
    con.execute("create table flagship.player_game_outcomes as select * from box")
    con.close()
    r = LR.measure(fr, db)
    assert (r["team_games"], r["slots"], r["correct"]) == (1, 5, 4)
    assert r["r_hat"] == pytest.approx(0.8)
