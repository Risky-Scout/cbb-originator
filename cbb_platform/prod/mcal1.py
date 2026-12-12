"""MCAL-1 market-informed line recalibration: FROZEN, DORMANT (ENABLED = False; not wired into any pricing path).

Protocol: docs/audits/2026-12-07-final-readiness/MCAL1_PROTOCOL.json (declared 2026-12-08T07:15Z, coefficients frozen
before any prospective outcome). The daily read-only shadow evaluator (Droplet timer cbb-qa-mcal-shadow,
qa/final-readiness-20261207/scripts/mcal_shadow.py) scores exactly this mathematics; this module reproduces it
bit-for-bit (tests/test_mcal1.py) so that an activation release, if every gate passes AND the owner approves, changes
only the wiring, never the mathematics.

    q' = sigmoid(A + B * logit(q_model_over) + C * logit(q_market_fair_over))     (logits clipped to [1e-4, 1 - 1e-4])
    p'(k) proportional to p(k) * exp(theta * (k - mean(k))), theta in [-5, 5] solved by bisection so P'(X > line) = q'

The coefficients are the ROUNDED values the shadow evaluator uses (the population the gate is measured on); the
unrounded fit is evidence/mcal_coef.json.

OPEN DESIGN DECISION (blocks wiring; owner / architect): the protocol was fitted and is evaluated on each frozen
evaluation's OWN best-offer book de-vig. The Board prices every book x line; a per-book tilt would give one player x
stat several PMFs, contradicting the protocol's "PMF, Distributions, Boards and public prices stay one object". The
market reference for multi-book pricing (e.g. the consensus line's median de-vig) must be decided and, because it
differs from the evaluated quantity, would itself need prospective confirmation.
"""
from __future__ import annotations

import numpy as np

ID = "MCAL-1"
ENABLED = False                          # never True without every MCAL1 gate PASS + explicit owner approval
A, B, C = -0.1299, 0.4730, 0.3139        # frozen (MCAL1_PROTOCOL.json; rounded as in the shadow evaluator)
THETA_LO, THETA_HI, BISECT_IT = -5.0, 5.0, 80
CLIP = 1e-4


def _logit(x):
    x = np.clip(np.asarray(x, float), CLIP, 1 - CLIP)
    return np.log(x / (1 - x))


def recalibrate(q_model_over, q_market_over):
    """q' (probability of OVER at the line, no-push scale as in the evaluator)."""
    return 1.0 / (1.0 + np.exp(-(A + B * _logit(q_model_over) + C * _logit(q_market_over))))


def _bisect(f, lo, hi, it=BISECT_IT):
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        raise ValueError("target outside the tilt range")
    for _ in range(it):
        mid = 0.5 * (lo + hi)
        fm = f(mid)
        if (fm > 0) == (fhi > 0):
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return 0.5 * (lo + hi)


def tilt(probabilities, support_min: int, line: float, q_target: float) -> tuple[np.ndarray, float | None]:
    """(tilted PMF, theta). Exponential tilt matching P'(X > line) = q_target; zero-probability support stays zero.
    When the target is unreachable within [THETA_LO, THETA_HI] the PMF is returned unchanged with theta None."""
    pr = np.asarray(probabilities, float)
    k = np.arange(len(pr)) + support_min
    up = k > line
    lp = np.log(np.clip(pr, 1e-300, None))
    kc = k - k.mean()

    def w(th):
        z = lp + th * kc
        z -= z.max()
        e = np.exp(z) * (pr > 0)
        return e / e.sum()

    try:
        th = _bisect(lambda t: w(t)[up].sum() - q_target, THETA_LO, THETA_HI)
    except ValueError:
        return pr, None
    return w(th), th
