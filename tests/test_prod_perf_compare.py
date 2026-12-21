"""Known-answer tests of CBB-PERF-COMPARE-1 (prod/perf_compare.py), independent of the production pricing helpers."""
import json
import math

import pytest

from cbb_platform.prod import perf_compare as PC


def _fixture():
    """+150 win, loss, push, DNP void; every decided row model probability 0.60."""
    d150 = PC.american_to_decimal(150)
    rows = []
    for res, dec in (("WIN", d150), ("LOSS", 1.909090909090909), ("PUSH", 1.909090909090909), ("VOID_DNP", 1.8)):
        rows.append({"result": res, "p": 0.60 if res != "VOID_DNP" else None, "q": None, "decimal": dec,
                     "units": PC.unit_return(res, dec), "game_id": "G1", "slate_date": "2026-12-20"})
    return rows


def test_regression_fixture_compare_convention():
    m = PC.summarize(_fixture())
    assert m["units"] == pytest.approx(0.50)
    assert m["stakes"] == 3
    assert m["roi"] == pytest.approx(0.5 / 3)                  # 16.67 %
    assert m["win_rate"] == pytest.approx(0.50)
    assert m["calibration_gap"] == pytest.approx(0.10)         # +10 pp: model 60 % vs realized 50 %
    assert (m["WIN"], m["LOSS"], m["PUSH"], m["VOID_DNP"], m["PENDING"]) == (1, 1, 1, 1, 0)


def test_regression_fixture_legacy_conventions_side_by_side():
    m = PC.summarize(_fixture())
    assert m["legacy_grades_roi_WL"] == pytest.approx(0.25)    # Grades: two stakes
    assert m["legacy_grades_calibration_gap_realized_minus_model"] == pytest.approx(-0.10)
    assert m["legacy_grades_hit_rate_WLP"] == pytest.approx(1 / 3)
    assert m["legacy_replay_roi_WLP"] == pytest.approx(0.5 / 3)


def test_fixture_against_the_production_legacy_implementations():
    """The legacy production metrics, fed the same four records, reproduce the legacy numbers quoted above."""
    from cbb_platform.prod import market_exports as MX, selection_replay as SR
    gr = [{"result": r, "model_probability": 0.6, "units": u, "clv_status": "NO_CLOSE_QUOTE", "probability_clv": None,
           "edge": None, "ev": None, "log_odds_clv": None}
          for r, u in (("WIN", 1.5), ("LOSS", -1.0), ("PUSH", 0.0), ("VOID_DNP", None))]
    g = MX.metrics(gr)
    assert g["ROI"] == pytest.approx(0.25) and g["Calibration Gap"] == pytest.approx(-0.10)
    assert g["Hit Rate"] == pytest.approx(1 / 3) and g["Win %"] == pytest.approx(0.5)
    rp = [{"result": r, "model_p": 0.6, "fair_p": None, "units": u, "edge": None, "ev": 0.0}
          for r, u in (("WIN", 1.5), ("LOSS", -1.0), ("PUSH", 0.0))]
    s = SR.metrics(rp)
    assert s["roi"] == pytest.approx(0.5 / 3) and s["calibration_gap"] == pytest.approx(0.10)


def test_empty_denominators_are_undefined():
    m = PC.summarize([{"result": "VOID_DNP", "p": None, "units": None, "game_id": "G", "slate_date": "D"},
                      {"result": "PENDING", "p": 0.5, "units": None, "game_id": "G", "slate_date": "D"}])
    assert m["stakes"] == 0 and m["roi"] is None and m["win_rate"] is None and m["calibration_gap"] is None
    assert m["units"] is None
    only_push = PC.summarize([{"result": "PUSH", "p": 0.5, "units": 0.0, "game_id": "G", "slate_date": "D"}])
    assert only_push["roi"] == 0.0 and only_push["win_rate"] is None and only_push["legacy_grades_roi_WL"] is None


def test_prices_no_vig_and_ev():
    assert PC.american_to_decimal(-110) == pytest.approx(1 + 100 / 110)
    assert PC.american_to_decimal(124) == pytest.approx(2.24)
    assert PC.no_vig(1.909090909090909, 1.909090909090909) == pytest.approx(0.5)
    q = PC.no_vig(PC.american_to_decimal(-161), PC.american_to_decimal(124))
    assert q == pytest.approx((1 / 1.6211180124) / (1 / 1.6211180124 + 1 / 2.24), rel=1e-9)
    # positive probability edge with negative EV: p = 0.53 vs fair 0.50 at -125
    p_win, p_lose = 0.53, 0.47
    assert PC.cond_p(p_win, p_lose) - 0.5 > 0
    assert PC.ev(p_win, p_lose, PC.american_to_decimal(-125)) < 0
    # push-aware: a refunded push is never a loss
    assert PC.ev(0.45, 0.45, 2.0) == pytest.approx(0.0)
    assert PC.check_probs(0.45, 0.45, 0.10) and not PC.check_probs(0.45, 0.45, 0.2)
    assert PC.cond_p(0.0, 0.0) is None


def test_settlement_integer_push_void_and_game_markets():
    assert PC.settle_ou("OVER", 5.0, 5) == "PUSH"
    assert PC.player_result("PTS", "OVER", 0.5, {"participation": "DNP", "minutes": 0}) == ("VOID_DNP", None)
    assert PC.player_result("PTS", "OVER", 0.5, {"participation": "PLAYED", "minutes": 3.0, "act_PTS": 0.0}) == ("LOSS", 0.0)
    assert PC.player_result("PTS", "OVER", 0.5, None)[0] == "PENDING"
    assert PC.game_result("SPREAD", "HOME", -3.5, 80, 76) == "WIN"     # home -3.5 wins by 4
    assert PC.game_result("SPREAD", "AWAY", 3.5, 80, 76) == "LOSS"
    assert PC.game_result("SPREAD", "HOME", -4.0, 80, 76) == "PUSH"
    assert PC.game_result("GAME_TOTAL", "OVER", 150.5, 80, 71) == "WIN"
    assert PC.game_result("HOME_TEAM_TOTAL", "UNDER", 80, 80, 71) == "PUSH"
    assert PC.game_result("AWAY_TEAM_TOTAL", "OVER", 70.5, 80, 71) == "WIN"
    assert PC.game_result("MONEYLINE", "AWAY", None, 80, 81) == "WIN"   # OT-inclusive final
    assert PC.base_market("ALT_GAME_TOTAL") == "GAME_TOTAL"


def test_reference_contract_modal_line_and_deterministic_ties():
    o = lambda b, ln, s, p=True: {"book": b, "line": ln, "side": s, "paired": p, "decimal": 1.91, "market": "PTS"}  # noqa
    offers = [o("b", 10.5, "OVER"), o("b", 10.5, "UNDER"), o("a", 11.5, "OVER"), o("a", 11.5, "UNDER"),
              o("c", 12.5, "OVER", False)]
    assert PC.modal_line(offers) == 10.5                        # tie 10.5 vs 11.5 (2 each) -> lower line
    offers += [o("c", 11.5, "OVER"), o("c", 11.5, "UNDER")]
    assert PC.modal_line(offers) == 11.5
    assert PC.reference_offer(offers, "OVER")["book"] == "a"     # alphabetical first at the modal line
    q, n = PC.consensus_q(offers, PC.reference_offer(offers, "OVER"))
    assert n == 1 and q == pytest.approx(0.5)                   # selected book withheld


def test_spread_pairing_flips_the_handicap():
    offers = [{"book": "x", "market": "SPREAD", "line": -3.5, "side": "HOME", "decimal": 1.8, "paired": True},
              {"book": "x", "market": "SPREAD", "line": 3.5, "side": "AWAY", "decimal": 2.0, "paired": True}]
    assert PC.pair_of(offers, offers[0]) is offers[1]


def test_pmf_scores_known_answers():
    s = PC.pmf_scores([0.5, 0.5], 0, 1.0)            # F = (0.5, 1); y = 1 -> (0.5-0)^2 + (1-1)^2
    assert s["crps"] == pytest.approx(0.25) and s["log_score"] == pytest.approx(math.log(2))
    assert s["mean"] == pytest.approx(0.5) and s["zero_mass"] == pytest.approx(0.5)
    t = PC.pmf_scores([0.5, 0.5], 0, 4.0)            # beyond support: k=0,1 -> .25 + 1 ; k=2,3 -> 1 + 1
    assert t["crps"] == pytest.approx(0.25 + 1 + 2)
    p = PC.pmf_scores([1.0], 0, 0.0)
    assert p["crps"] == 0.0 and p["cov80"]


def test_game_joint_scores():
    import numpy as np
    j = np.zeros((3, 3))
    j[2, 0] = 1.0                                  # home 72, away 70 for sure
    out = PC.game_dist(j, 70, 70, 72, 70)
    assert out["margin_mean"] == pytest.approx(2) and out["total_mean"] == pytest.approx(142)
    assert out["margin_crps"] == pytest.approx(0.0) and out["margin_cov80"] and out["p_home_win"] == 1.0
    blob = __import__("zlib").compress(j.astype(np.float32).tobytes())
    assert (PC.decode_joint(blob, 3, 3) == j).all()


def test_paired_scores_use_only_rows_with_both_probabilities():
    rows = [{"result": "WIN", "p": 0.6, "q": 0.5, "units": 0.9, "game_id": "G1", "slate_date": "D1"},
            {"result": "LOSS", "p": 0.6, "q": 0.5, "units": -1.0, "game_id": "G2", "slate_date": "D1"},
            {"result": "LOSS", "p": 0.7, "q": None, "units": -1.0, "game_id": "G3", "slate_date": "D2"}]
    m = PC.summarize(rows)
    assert m["paired_rows"] == 2 and m["unpaired_omitted"] == 1
    # model (.16 + .36)/2 = .26 ; market .25 -> diff +0.01 (positive = the market is better)
    assert m["brier_diff"]["mean"] == pytest.approx(0.01)
    assert m["model_brier"] == pytest.approx((0.16 + 0.36 + 0.49) / 3)   # model-only score keeps the unpaired row


def _write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _ops(tmp_path):
    ops = tmp_path / "ops"
    cos = [["bk", 10.5, "OVER", 150, 2.5, 0.42, 0.58, 0.0, 0.42, 0.40, 0.02, 0.05, 0.05, True, "t", "t", "q1", "ELIGIBLE"],
           ["bk", 10.5, "UNDER", -200, 1.5, 0.58, 0.42, 0.0, 0.58, 0.60, -0.02, -0.13, -0.13, True, "t", "t", "q2",
            "ELIGIBLE"]]
    rec = {"record_type": "MARKET_EVALUATION", "game_id": "G1", "player_id": "P1", "stat": "PTS", "book": "bk",
           "line": 10.5, "side": "OVER", "candidate_offer_set": cos, "slate_date": "2026-12-20"}
    _write(ops / "evaluations" / "2026-12-20" / "market_evaluations.jsonl", [rec, dict(rec)])   # duplicate record
    return ops


def test_player_day_dedupes_and_is_deterministic(tmp_path):
    ops = _ops(tmp_path)
    act = {("G1", "P1"): {"participation": "PLAYED", "minutes": 30.0, "act_PTS": 12.0}}
    a = PC.player_day(ops, "2026-12-20", act)
    b = PC.player_day(ops, "2026-12-20", act)
    assert a == b
    assert len(a["selected"]) == 1 and a["counts"]["DUPLICATE_RECORD"] == 1
    s = a["selected"][0]
    assert s["result"] == "WIN" and s["units"] == pytest.approx(1.5) and s["probs_ok"]
    assert s["q"] == pytest.approx((1 / 2.5) / (1 / 2.5 + 1 / 1.5))
    assert s["ev_pred"] == pytest.approx(0.42 * 1.5 - 0.58) and s["pos_ev"]
    assert len(a["reference"]) == 1 and a["reference"][0]["side"] == "OVER"
    assert PC._write_jsonl(tmp_path / "x.jsonl", a["selected"]) == PC._write_jsonl(tmp_path / "y.jsonl", b["selected"])
