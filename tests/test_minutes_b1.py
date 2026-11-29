"""S10 Checkpoint B / B1: the B1 positive-support minutes law in production scoring (prod/minutes_b1)."""
import numpy as np
import pytest

from cbb_platform.prod import engine as ENG, minutes_b1 as B, minutes_state as MS2
from cbb_platform.v2 import joint_minutes_v2 as JM


def _u_to_z(u):
    from statistics import NormalDist
    return np.vectorize(NormalDist().inv_cdf)(u)


def test_law_is_sealed():
    L = B.law()
    assert L["q"].shape == (31, 400) and np.all(np.diff(L["q"], axis=1) >= 0)


def test_exact_mean_conservation_on_the_quantile_grid():
    L = B.law()
    mu = np.array([1.5, 4.0, 9.0, 15.0, 22.0, 30.0, 36.0])
    sg = np.array([2.0, 3.0, 5.0, 6.0, 6.5, 5.0, 4.0])
    u = (np.arange(L["nq"]) + 0.5) / L["nq"]
    z = np.repeat(_u_to_z(u)[:, None], len(mu), axis=1)
    dur = np.full(len(u), 45.0)
    m = B.raw_minutes(mu, sg, z, dur, L["e_dur"])
    assert B.LAST_FALLBACKS["columns"] == 0 and (m >= 0).all() and (m <= 45.0 + 1e-12).all()
    assert np.allclose(m.mean(0), mu * 45.0 / L["e_dur"], atol=1e-9)        # E[M | D] = mu D / E_D exactly


def test_floor_bin_and_nan_columns():
    L = B.law()
    z = np.zeros((3, 2)); dur = np.full(3, 40.0)
    m = B.raw_minutes(np.array([0.5, np.nan]), np.array([1.0, np.nan]), z, dur, L["e_dur"])
    assert np.isfinite(m[:, 0]).all() and np.isnan(m[:, 1]).all() and B.LAST_FALLBACKS["columns"] == 0


def test_install_restores_and_supersedes_ps2(monkeypatch):
    frozen = MS2._FROZEN_RAW_MINUTES
    with B.minutes_law():
        assert JM.raw_minutes is B.raw_minutes
    assert JM.raw_minutes is frozen
    monkeypatch.setattr(B, "ENABLED", False)
    with B.minutes_law():
        assert JM.raw_minutes is MS2.raw_minutes
    assert JM.raw_minutes is frozen


def test_engine_identity_b1_supersedes_ps2(monkeypatch):
    assert ENG.engine_id().endswith("+PI2+B1#866789e4cfa9") and "PS2" not in ENG.engine_id()
    assert ENG.pre_context_tag() == "f37981890ea0"
    from cbb_platform.prod import dispersion_d5 as D5
    monkeypatch.setattr(B, "ENABLED", False)
    monkeypatch.setattr(D5, "ENABLED", False)                  # the PS2-era engine had no D5 (S10 Gate 5)
    assert ENG.engine_id() == "JM1_FINAL+RA2V1[AST,FG3M,STL,REB]+PTSC1[0]+TOVT1+DEV1+CTX1+PI2+PS2#972018d0ebf9"
    assert ENG.pre_context_tag() == "af49d60f2175"


def test_tampered_law_fails_closed(monkeypatch):
    B.law.cache_clear()
    monkeypatch.setattr(B, "LAW_SHA256", "0" * 64)
    with pytest.raises(B.LawIntegrityError):
        B.law()
    B.law.cache_clear()
