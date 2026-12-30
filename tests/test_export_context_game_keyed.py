"""Regression (2026-12-30, D-1): a snapshot can list one player under two games (a stale roster row on another team's
game). The exported per-player context (P_PLAY, expected minutes, availability, player role) must come from the SAME
game's prediction, never from the other game's row; an ambiguous legacy (forecast, player) key is left blank."""
import pandas as pd
import pytest

from cbb_platform.prod import exports as EX
from cbb_platform.prod import market_exports as MX

D = "2026-12-29"


def _snapshot(tmp_path, rows):
    s = tmp_path / "forecasts" / D / "F1"
    s.mkdir(parents=True)
    pd.DataFrame(rows).to_parquet(s / "forecast_players.parquet", index=False)


def _rec(game, player="P1", team="T1"):
    return {"source_kind": "FORECAST_SNAPSHOT", "forecast_id": "F1", "game_id": game, "player_id": player,
            "team_id": team}


TWO_GAMES = [
    {"game_id": "G1", "team_id": "T1", "player_id": "P1", "p_play": 0.951, "min_mu": 25.49, "availability_status": None},
    {"game_id": "G2", "team_id": "T9", "player_id": "P1", "p_play": 0.0025, "min_mu": 20.08, "availability_status": None},
    {"game_id": "G1", "team_id": "T1", "player_id": "P2", "p_play": 0.99, "min_mu": 31.0, "availability_status": "ACTIVE"},
]


def test_context_is_keyed_by_game_and_the_ambiguous_legacy_key_is_blank(tmp_path):
    _snapshot(tmp_path, TWO_GAMES)
    ctx = EX.player_context(tmp_path, D, [_rec("G1"), _rec("G2")])
    assert ctx[("F1", "G1", "P1")]["p_play"] == 0.951 and ctx[("F1", "G1", "P1")]["min_mu"] == 25.49
    assert ctx[("F1", "G2", "P1")]["p_play"] == 0.0025
    assert ("F1", "P1") not in ctx                               # ambiguous: never another game's values
    assert ctx[("F1", "P2")]["min_mu"] == 31.0                   # unambiguous legacy key kept
    assert EX.context_for(ctx, "F1", "G1", "P1")["min_mu"] == 25.49
    assert EX.context_for(ctx, "F1", "G2", "P1")["min_mu"] == 20.08
    assert EX.context_for(ctx, "F1", None, "P2")["min_mu"] == 31.0
    assert EX.context_for(ctx, "F1", None, "P1") == {}


def test_distribution_summary_rows_use_the_rows_own_game(tmp_path):
    import numpy as np
    _snapshot(tmp_path, TWO_GAMES)
    pmf = np.zeros(121); pmf[:3] = [0.5, 0.3, 0.2]
    base = {"source_kind": "FORECAST_SNAPSHOT", "forecast_id": "F1", "player_id": "P1", "player": "Player One",
            "market": "PTS", "mean": 0.7, "model_version": "m", "engine_id": "e", "pmf": pmf}
    recs = [{**base, "game_id": "G1", "game": "A @ B", "team_id": "T1", "team": "A"},
            {**base, "game_id": "G2", "game": "C @ D", "team_id": "T9", "team": "C"}]
    rows = EX.summary_rows(recs, EX.player_context(tmp_path, D, recs))
    i_play = EX.DIST_SUMMARY_COLS.index("P_PLAY")
    assert rows[0][i_play] == pytest.approx(0.951) and rows[1][i_play] == pytest.approx(0.0025)


def test_board_role_uses_the_rows_own_game_context(tmp_path):
    import numpy as np
    rows_ = [dict(r) for r in TWO_GAMES]
    rows_[1]["min_mu"] = 35.0                                   # the other game's row would make P1 a 30+ core player
    _snapshot(tmp_path, rows_)
    pmf = np.zeros(121); pmf[:3] = [0.5, 0.3, 0.2]
    base = {"forecast_id": "F1", "source_kind": "FORECAST_SNAPSHOT", "player_id": "P1", "player_label": "Player One",
            "stat": "PTS", "pmf": pmf, "tip": "2026-12-30T00:00:00+00:00", "cutoff": "2026-12-29T23:00:00+00:00",
            "mean": 0.7, "model_version": "m", "engine_id": "e"}
    pmfs = [{**base, "game_id": "G1", "game_label": "A @ B", "team_id": "T1"},
            {**base, "game_id": "G2", "game_label": "C @ D", "team_id": "T9"}]
    ctx = EX.player_context(tmp_path, D, [_rec("G1"), _rec("G2")])
    rows, _, _, _ = MX.board(pmfs, {}, {}, ctx, "2026-12-29T12:00:00+00:00")
    c = list(MX.BOARD_COLS)
    role = {r[c.index("Canonical Game ID")]: r[c.index("Player Role")] for r in rows}
    assert role == {"G1": EX.player_role(25.49), "G2": EX.player_role(35.0)}
    assert role["G1"] != role["G2"]


def test_health_reports_where_game_lines_live():
    import inspect
    src = inspect.getsource(EX)
    assert '"container": "BOARDS_WORKBOOK_SHEET"' in src and 'rep["game_lines"] = {**rep["game_lines"], "path": str(p)' in src
