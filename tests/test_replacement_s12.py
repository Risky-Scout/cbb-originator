"""S12 R_RD replacement-minute layer (docs/audits/2026-12-01-s12)."""
import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import replacement_s12 as RS


def _rows():
    # team A: one confirmed-unavailable regular (pre-news p .9, 30 min) + 4 present; team B untouched
    r = pd.DataFrame({
        "game_id": ["G"] * 8, "team_id": ["A"] * 5 + ["B"] * 3, "player_id": [f"p{i}" for i in range(8)],
        "p_play": [0.0, 1.0, 0.8, 0.5, 0.2, 1.0, 0.9, 0.4], "min_mu": [0.0, 30.0, 20.0, 12.0, 6.0, 30.0, 20.0, 8.0],
        "p_play_base": [0.9, 1.0, 0.8, 0.5, 0.2, 1.0, 0.9, 0.4], "min_mu_base": [30.0, 30.0, 20.0, 12.0, 6.0, 30.0, 20.0, 8.0],
        "player_suppression": ["CONFIRMED_UNAVAILABLE"] + [""] * 7})
    return r


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(RS, "ENABLED", True)
    monkeypatch.setattr(RS, "KAPPA", 0.53)
    monkeypatch.setattr(RS, "GAMMA", 0.0)
    monkeypatch.setattr(RS, "LAMBDA", 0.0)


def test_disabled_is_identity(monkeypatch):
    monkeypatch.setattr(RS, "ENABLED", False)
    r = _rows()
    out, rep = RS.apply(r)
    pd.testing.assert_frame_equal(out, r)
    assert rep["enabled"] is False


def test_redistributes_kappa_share_of_lost_expected_minutes_to_present_teammates_only(on):
    r = _rows()
    out, rep = RS.apply(r)
    a = out["team_id"] == "A"
    gain = (out["p_play"] * (out["min_mu"] - r["min_mu"]))[a].sum()
    assert gain == pytest.approx(0.53 * 0.9 * 30.0)                 # kappa * L (no cap binds here)
    assert (out.loc[~a, "min_mu"] == r.loc[~a, "min_mu"]).all()     # other team unchanged
    assert out.loc[0, "min_mu"] == 0.0 and out.loc[0, "p_play"] == 0.0   # the absent player stays at zero
    assert (out["p_play"] == r["p_play"]).all()                     # LAMBDA 0: participation unchanged
    assert (out["min_mu_s12_base"] == r["min_mu"]).all()
    assert rep["players_adjusted"] == 4 and rep["teams_adjusted"] == 1


def test_gamma_zero_gives_equal_expected_minute_gain_per_present_teammate(on):
    out, _ = RS.apply(_rows())
    g = (out["p_play"] * (out["min_mu"] - _rows()["min_mu"]))[1:5].to_numpy()
    w = np.array([1.0, 0.8, 0.5, 0.2]) / 2.5
    np.testing.assert_allclose(g, 0.53 * 27.0 * w)


def test_cap_never_lowers_a_target(on, monkeypatch):
    monkeypatch.setattr(RS, "KAPPA", 5.0)
    out, _ = RS.apply(_rows())
    assert out.loc[1, "min_mu"] == pytest.approx(38.0)
    assert (out["min_mu"] >= _rows()["min_mu"]).all()


def test_low_share_absences_do_not_trigger(on):
    r = _rows()
    r.loc[0, "p_play_base"] = 0.3                                  # below ABS_P: not in the estimation population
    out, rep = RS.apply(r)
    assert (out["min_mu"] == r["min_mu"]).all() and rep["players_adjusted"] == 0


def test_shipped_parameters_are_the_pooled_preregistered_fit():
    import json
    from pathlib import Path
    f = json.loads((Path(__file__).resolve().parents[1] / "docs/audits/2026-12-01-s12/results/fit_POOLED.json").read_text())["R"]
    assert RS.ENABLED is True
    assert (RS.KAPPA, RS.GAMMA, RS.LAMBDA) == (f["kappa"], f["gamma"], f["lambda"])


def test_shipped_lambda_leaves_participation_within_a_thousandth(monkeypatch):
    out, _ = RS.apply(_rows())
    assert np.abs(out["p_play"] - _rows()["p_play"]).max() < 1e-3
