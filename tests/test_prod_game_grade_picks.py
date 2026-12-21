"""Game Grades / Performance: a graded game row is labeled a pick only when the original frozen decision had a
positive-EV model side (PICK_SIDE != NO_POSITIVE_EV); Performance reports the picks-only population separately."""
import json

from cbb_platform.game import markets as GM
from cbb_platform.prod import game_exports as GX


def _eval(gid, mt, side, point, ev, pick):
    return {"kind": "GAME_MARKET_EVALUATION", "game_id": gid, "market_type": mt, "side": side, "point": point,
            "model_p": 0.55, "fair_p": 0.5, "p_push": 0.0, "edge": 0.05, "ev": ev, "book": "bk", "decimal": 1.91,
            "home_team_id": "H", "away_team_id": "A", "forecast_id": "F1", "quote_id": "q",
            "game_model_version": "cbb-game-model-1.3.0", "PICK_SIDE": pick}


def _ops(tmp_path):
    d = tmp_path / "evaluations" / "2026-12-20"
    d.mkdir(parents=True)
    rows = [_eval("G1", "GAME_TOTAL", "OVER", 140.5, 0.04, "OVER"),
            _eval("G1", "SPREAD", "HOME", -3.5, -0.02, GM.NO_POSITIVE_EV)]
    (d / "game_market_evaluations.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return tmp_path


def test_no_positive_ev_decision_is_never_labeled_a_pick(tmp_path):
    rows = GX.graded(_ops(tmp_path), "2026-12-20", {"G1": (75, 70)}, GX.pd.DataFrame(), {"H": "Home", "A": "Away"})
    by = {r["MARKET_TYPE"]: r for r in rows}
    assert by["GAME_TOTAL"]["PICK"] == "Over 140.5"
    assert by["SPREAD"]["PICK"] == GM.NO_POSITIVE_EV                 # graded, but not a pick
    assert by["SPREAD"]["RESULT"] == "WIN"                             # settlement of the best offer is unchanged
    assert by["SPREAD"]["PROFIT"] == by["SPREAD"]["PROFIT"]


def test_performance_reports_the_picks_only_population(tmp_path):
    rows = GX.graded(_ops(tmp_path), "2026-12-20", {"G1": (75, 70)}, GX.pd.DataFrame(), {"H": "Home", "A": "Away"})
    t = GX.performance_tables(rows)["Game Overall"]["rows"]
    assert [r[0] for r in t] == ["GAME MARKETS (SHADOW)", "POSITIVE-EV PICKS (SHADOW)"]
    assert t[0][1] == 2 and t[1][1] == 1                               # N: all evaluations vs picks only
