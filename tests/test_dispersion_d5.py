"""S10 Gate 5 D5_PHI: per-stat NB dispersion multiplier at scoring time (prod.dispersion_d5)."""
import numpy as np
import pytest

from cbb_platform.prod import dispersion_d5 as D5, engine as ENG, simulate as SIM
from cbb_platform.v2 import latent as L


def test_multipliers_are_the_gate5_adopted_vector():
    assert D5.MULT == {"PTS": 1.0, "REB": 2.0, "AST": 1.5, "FG3M": 1.5, "STL": 1.5, "BLK": 1.5, "TOV": 1.0}
    assert tuple(D5.MULT) == L.STATS


def test_apply_scales_phi_and_is_identity_when_off(monkeypatch):
    phi = np.array([0.115, 0.0227, 0.0491, 0.0555, 0.0374, 0.131, 0.0])
    assert np.array_equal(D5.apply(phi), phi * D5.VEC)
    monkeypatch.setattr(D5, "ENABLED", False)
    assert np.array_equal(D5.apply(phi), phi) and not D5.enabled()
    with pytest.raises(ValueError):
        monkeypatch.setattr(D5, "ENABLED", True); D5.apply(np.ones(3))


def test_scorer_tables_use_the_multiplied_phi(monkeypatch):
    rng = np.random.default_rng(1)
    lm = rng.uniform(0.5, 12, (50, 2 * len(L.STATS)))
    phi = np.array([0.115, 0.0227, 0.0491, 0.0555, 0.0374, 0.131, 0.0])
    on = SIM._scorer_tables(lm, phi)
    ref = SIM.bounded_mixture_tables(lm, phi * D5.VEC, keep=("pmf", "thr"))
    assert all(np.array_equal(on[k], ref[k]) for k in ref)
    monkeypatch.setattr(D5, "ENABLED", False)
    off = SIM._scorer_tables(lm, phi)
    assert not np.array_equal(on["pmf"], off["pmf"])


def test_engine_tag_names_d5():
    assert "+D5+" in ENG.engine_id().split("#")[0] or ENG.engine_id().split("#")[0].count("D5") == 1
