"""Player minutes law B1 (S10 Checkpoint B / B1; component of the ratified M1_RAW player baseline champion).

Replaces the PS2 state-calibrated normal draw for one scoring call. Evidence: docs/audits/2026-11-28-stage9 (B1 sealed,
TRAIN F2024) and docs/audits/2026-11-28-s10 (Gate 2: M1_RAW = native hash-free refit + B1, accepted on F2025 and F2026;
F2026 conditional minutes CRPS -0.0111 [-0.0124, -0.0096] vs A0 with PS2).

Law (positive support, empirical shape): for a candidate with conditional minutes mean mu and SD sigma,
    bin  = 0 if mu <= 1 else 1 + searchsorted(edges, mu * 40 / E_D)          (31 residual tables, 400 quantiles each)
    tgt  = floor_target if bin == 0 else min(mu * 40 / E_D, 40 - 1e-3)        (regulation scale)
    s    = sigma * 40 / E_D;  location m solves mean_k clip(m + s q_bin,k, 0, 40) == tgt exactly (bisection, 80 steps)
    M    = clip(m + s q_bin,floor(U * 400), 0, 40) * D / 40,   U = Phi(eps)
so E[M | D] = mu D / E_D, as the frozen raw_minutes. eps is the SAME frozen 'minutes' stream (common random numbers);
only the marginal shape of each candidate's minutes changes. Copula, conditional stat model and P(play) are untouched.

A target the law cannot attain (never observed: 0 of 508,073 research rows) falls back to the frozen PS2 draw for that
column; the count is exposed as LAST_FALLBACKS and recorded by the caller.
"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import numpy as np

from cbb_platform.prod import minutes_state as MS2
from cbb_platform.v2 import joint_minutes_v2 as JM

ID = "CBB_PLAYER_MINUTES_LAW_B1_V1"
LAW = Path(__file__).resolve().parent / "minutes_b1_law.json"
LAW_SHA256 = "41d64d91d34527348d15775fe6b98d7f27193859479b23538eb610b4e2a54862"
REGULATION = 40.0
ENABLED = True
LAST_FALLBACKS = {"columns": 0}


class LawIntegrityError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(ENABLED)


@lru_cache(maxsize=1)
def law() -> dict:
    raw = LAW.read_bytes()
    if hashlib.sha256(raw).hexdigest() != LAW_SHA256:
        raise LawIntegrityError(f"{LAW.name}: sha256 mismatch")
    m = json.loads(raw)
    q = np.asarray(m["q"], float)
    if q.shape != (len(m["edges_mu_reg"]) + 2, int(m["nq"])):
        raise LawIntegrityError("B1 table shape")
    return {"e_dur": float(m["e_dur"]), "edges": np.asarray(m["edges_mu_reg"], float), "floor": float(m["floor_target_reg"]),
            "q": q, "nq": int(m["nq"])}


def b1_bin(mu, mu_reg, edges) -> np.ndarray:
    return np.where(np.asarray(mu) <= 1.0 + 1e-9, 0, 1 + np.searchsorted(np.asarray(edges), mu_reg, side="right"))


def b1_solve(target, s, q, cap=REGULATION, iters=80) -> np.ndarray:
    """Location m with mean_k clip(m + s q_k, 0, cap) == target; NaN when not attainable."""
    target, s = np.asarray(target, float), np.asarray(s, float)
    f = lambda m: np.clip(m[:, None] + s[:, None] * q, 0.0, cap).mean(1)
    lo, hi = np.full(len(target), -10.0 * cap), np.full(len(target), 10.0 * cap)
    with np.errstate(invalid="ignore"):
        ok = (f(lo) < target) & (target < f(hi))
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        with np.errstate(invalid="ignore"):
            up = f(mid) > target
        hi, lo = np.where(up, mid, hi), np.where(up, lo, mid)
    return np.where(ok, 0.5 * (lo + hi), np.nan)


def params(min_mu, min_sigma) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(location, scale, bin) per candidate (regulation scale)."""
    L = law()
    sc = REGULATION / L["e_dur"]
    mu = np.asarray(min_mu, float)
    bn = b1_bin(mu, mu * sc, L["edges"])
    tgt = np.minimum(np.where(bn == 0, L["floor"], mu * sc), REGULATION - 1e-3)
    s = np.asarray(min_sigma, float) * sc
    return b1_solve(tgt, s, L["q"][bn]), s, bn


def raw_minutes(min_mu, min_sigma, z, dur, e_dur) -> np.ndarray:
    """joint_minutes_v2.raw_minutes signature: (draws, candidates) minutes under B1 from the same eps stream z."""
    L = law()
    z = np.asarray(z, float)
    m, s, bn = params(min_mu, min_sigma)
    k = np.minimum((MS2._phi(z) * L["nq"]).astype(int), L["nq"] - 1)   # Phi as PS2 (erf; no scipy)
    qv = L["q"][bn[None, :], k]
    out = np.clip(m[None, :] + s[None, :] * qv, 0.0, REGULATION) * (np.asarray(dur, float) / REGULATION)[:, None]
    bad = ~np.isfinite(m) & np.isfinite(np.asarray(min_mu, float)) & np.isfinite(np.asarray(min_sigma, float))
    LAST_FALLBACKS["columns"] = int(bad.sum())
    if bad.any():                                    # deterministic fallback: the frozen PS2 draw of that column
        alt = MS2.raw_minutes(np.asarray(min_mu, float), np.asarray(min_sigma, float), z, dur, e_dur)
        out[:, bad] = alt[:, bad]
    return out


@contextmanager
def minutes_law():
    """Install the promoted minutes draw for one scoring call: B1 when enabled (it supersedes PS2), else PS2 as before.
    Always restores the frozen function."""
    if not enabled():
        with MS2.calibrated_minutes():
            yield
        return
    JM.raw_minutes = raw_minutes
    try:
        yield
    finally:
        JM.raw_minutes = MS2._FROZEN_RAW_MINUTES
