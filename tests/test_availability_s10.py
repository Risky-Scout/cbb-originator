"""S10 Checkpoint B / B1: availability integration (GTD shift, ineligible, starter clamp, roster-coverage disposition)."""
import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import inputs as IN, production_board as PB, readiness as RD, roster_coverage as RC

T0 = pd.Timestamp("2026-11-20T15:00:00Z")


def _team(tid, n, napp=8, mu=None, cold=None):
    mu = mu if mu is not None else [32, 30, 28, 26, 24, 18, 14, 10, 6, 3, 2, 1][:n]
    return pd.DataFrame({"game_id": "G1", "team_id": tid, "player_id": [f"{tid}P{i}" for i in range(n)],
                         "p_play": 0.9, "min_mu": mu, "min_sigma": 5.0, "cur_n_app": napp,
                         "cold_start_class": cold or "WARM", "prediction_cutoff_utc": T0,
                         "role_diagnostic": ["TOP5_MINUTES"] * 5 + ["BENCH_9PLUS"] * (n - 5),
                         **{f"{s}_mu": 1.0 for s in IN.L.STATS}})


def _avail(st):
    return pd.DataFrame([{"game_id": "G1", "player_id": p, "status": s, "received_at": T0} for p, s in st.items()])


def test_params_sealed_and_reason_is_priced_but_never_actionable():
    assert RC.params()["id"] == RC.ID and 0 < RC.params()["threshold"] < 0.1
    assert RC.REASON in RD.KNOWN and RD.evaluate((), [RC.REASON])["readiness_state"] == "BLOCKED"
    assert PB.CODE_CONDITION[RC.REASON] == "UNRESOLVED_AVAILABILITY" and RC.REASON in PB.PRICED_BLOCKED_REASONS


def test_complete_rotation_not_flagged_thin_candidate_set_flagged():
    full = pd.concat([_team("A", 12), _team("B", 12)], ignore_index=True)
    _, f = IN.apply_availability(full, None)
    assert RC.REASON not in f["G1"]["reasons"] and f["G1"]["roster_coverage"] == "EVALUATED"
    # opener-like candidate set (no season history, cold players, short list): the coverage-gap mode
    thin = pd.concat([_team("A", 12), _team("B", 6, napp=0, mu=[30, 25, 20, 15, 10, 5], cold="COLD_NO_HISTORY")],
                     ignore_index=True)
    _, f = IN.apply_availability(thin, None)
    assert RC.REASON in f["G1"]["reasons"]


def test_coverage_never_changes_the_forecast():
    thin = pd.concat([_team("A", 12), _team("B", 6, napp=0, mu=[30, 25, 20, 15, 10, 5], cold="COLD_NO_HISTORY")],
                     ignore_index=True)
    rows, _ = IN.apply_availability(thin, None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RC, "ENABLED", False)
        rows0, f0 = IN.apply_availability(thin, None)
    pd.testing.assert_frame_equal(rows, rows0)
    assert RC.REASON not in f0["G1"]["reasons"]


def test_ineligible_is_deterministic_zero_and_gtd_shift_is_shadow_only():
    d = pd.concat([_team("A", 12), _team("B", 12)], ignore_index=True)
    rows, _ = IN.apply_availability(d, _avail({"AP8": "INELIGIBLE", "AP9": "GTD", "AP10": "QUESTIONABLE"}))
    r = rows.set_index("player_id")
    assert r.loc["AP8", "player_suppression"] == "CONFIRMED_UNAVAILABLE" and not r.loc["AP8", "_scored"]
    # owner 2026-11-29: GTD is SHADOW-only -> official P(play) unchanged, shadow column carries the exact -0.86 shift
    assert r.loc["AP9", "p_play"] == 0.9 and r.loc["AP9", "availability_p_adjust"] == ""
    assert np.isclose(r.loc["AP9", "p_play_shadow_s10"], 1 / (1 + np.exp(-(np.log(9) - 0.86))), atol=1e-15)
    assert (r.drop(index="AP9")["p_play_shadow_s10"] == r.drop(index="AP9")["p_play"]).all()
    assert r.loc["AP10", "p_play"] == 0.9 and r.loc["AP10", "availability_p_adjust"] == ""


def test_starter_clamp():
    d = pd.concat([_team("A", 12), _team("B", 12)], ignore_index=True)
    rows, _ = IN.apply_availability(d, _avail({"AP6": "WILL_START"}))
    r = rows.set_index("player_id").loc["AP6"]
    assert r["p_play"] == 1.0 and r["p_play_base"] == 0.9 and r["availability_p_adjust"] == "STARTER_CLAMP"
