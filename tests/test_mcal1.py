"""MCAL-1 dormant module: frozen, unwired, bit-identical to the shadow evaluator's mathematics."""
import json
from pathlib import Path

import numpy as np
import pytest

from cbb_platform.prod import mcal1 as MC

ROOT = Path(__file__).resolve().parents[1]


def _reference(pr, support_min, line, q, mq):
    """Verbatim mathematics of qa/final-readiness-20261207/scripts/mcal_shadow.py (2026-12-08)."""
    A, B, C = -0.1299, 0.4730, 0.3139
    lg = lambda x: np.log(np.clip(x, 1e-4, 1 - 1e-4) / (1 - np.clip(x, 1e-4, 1 - 1e-4)))

    def brentq(f, lo, hi, it=80):
        flo, fhi = f(lo), f(hi)
        if flo * fhi > 0:
            raise ValueError
        for _ in range(it):
            mid = 0.5 * (lo + hi); fm = f(mid)
            if (fm > 0) == (fhi > 0): hi, fhi = mid, fm
            else: lo, flo = mid, fm
        return 0.5 * (lo + hi)
    q2 = 1 / (1 + np.exp(-(A + B * lg(q) + C * lg(mq))))
    pr = np.asarray(pr, float); k = np.arange(len(pr)) + support_min; up = k > line
    lp = np.log(np.clip(pr, 1e-300, None)); kc = k - k.mean()

    def tilt(th):
        z = lp + th * kc; z -= z.max(); w = np.exp(z) * (pr > 0); return w / w.sum()
    try:
        w = tilt(brentq(lambda th: tilt(th)[up].sum() - q2, -5, 5))
    except ValueError:
        w = pr
    return q2, w


def test_dormant_and_frozen():
    assert MC.ENABLED is False
    assert (MC.A, MC.B, MC.C) == (-0.1299, 0.4730, 0.3139)
    # not wired: no production module imports it
    hits = sorted(str(p.relative_to(ROOT)) for p in (ROOT / "cbb_platform").rglob("*.py") if "mcal1" in p.read_text())
    assert hits == ["cbb_platform/prod/mcal1.py"]


@pytest.mark.parametrize("seed", range(25))
def test_bit_identical_to_the_shadow_evaluator(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(5, 40))
    pr = rng.dirichlet(np.ones(n) * 0.7)
    pr[rng.integers(0, n)] = 0.0
    pr /= pr.sum()
    smin, line = int(rng.integers(0, 3)), float(rng.integers(1, n)) + 0.5
    q, mq = float(rng.uniform(0.05, 0.95)), float(rng.uniform(0.05, 0.95))
    q2_ref, w_ref = _reference(pr, smin, line, q, mq)
    q2 = MC.recalibrate(q, mq)
    w, th = MC.tilt(pr, smin, line, float(q2))
    assert float(q2) == q2_ref
    assert np.array_equal(w, w_ref)
    if th is not None:
        k = np.arange(n) + smin
        assert abs(w[k > line].sum() - q2) < 1e-3          # consistency gate (|P'(X>line) - q'| < 0.001)
        assert np.all(w[pr == 0] == 0)


def test_protocol_coefficients_round_to_the_frozen_values():
    d = ROOT / "docs" / "audits" / "2026-12-07-final-readiness"
    coef = json.loads((d / "evidence" / "mcal_coef.json").read_text())
    assert (round(coef["a"], 4), round(coef["b_model"], 4), round(coef["c_market"], 4)) == (MC.A, MC.B, MC.C)
    assert "shadow only" in json.loads((d / "MCAL1_PROTOCOL.json").read_text())["id"]
