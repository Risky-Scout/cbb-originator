"""S10 Checkpoint B / Gate 5 D5_PHI (docs/audits/2026-11-28-s10/PROTOCOL_CHECKPOINT_B.json gate5, results/ckb_gate5*.json):
per-stat multiplier on the sealed JM1 conditional NB dispersion phi (structural s4 dispersion), applied at scoring time
in prod.simulate._scorer_tables (production path only; the frozen artifacts are not edited).

Selected on F2025 (2024-25 OOS, argmin played-row CRPS over m in {0.5 .. 2.0}); every adopted stat improved on F2026
(2025-26) with a paired game-cluster 95% CI upper bound < 0, and every combo improved. PTS stays 1.0: production PTS
is the PTSC1 compound law (own count dispersion PHI_N), so the NB phi multiplier does not apply to it. TOV phi is 0
(Poisson) -> 1.0. Conditional means are unchanged (dispersion only)."""
from __future__ import annotations

import numpy as np

from cbb_platform.v2 import latent as L

ID = "CBB_S10_GATE5_D5_PHI_V1"
ENABLED = True
MULT = {"PTS": 1.0, "REB": 2.0, "AST": 1.5, "FG3M": 1.5, "STL": 1.5, "BLK": 1.5, "TOV": 1.0}
VEC = np.array([MULT[s] for s in L.STATS], float)


def enabled() -> bool:
    return ENABLED and bool((VEC != 1.0).any())


def apply(phi: np.ndarray) -> np.ndarray:
    phi = np.asarray(phi, float)
    if not enabled():
        return phi
    if phi.shape != (len(L.STATS),):
        raise ValueError(f"D5: phi must be one value per stat {L.STATS}, got shape {phi.shape}")
    return phi * VEC
