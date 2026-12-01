"""S12 R_RD: lost-minute redistribution to teammates of CONFIRMED-UNAVAILABLE players (docs/audits/2026-12-01-s12).

Runs after inputs.apply_availability (which, under S11 CONFIRMED_UNAVAILABLE_ZERO, sets an unavailable player's
p_play and min_mu to 0 and keeps the pre-news values in p_play_base / min_mu_base). For each team with at least one
confirmed-unavailable player whose pre-news forecast was a material rotation share (p_play_base >= ABS_P and
min_mu_base >= ABS_MU, the estimation population of the protocol):

    L       = sum over those absent players of p_play_base * min_mu_base               (expected lost minutes)
    w_i     = p_i * mu_i**GAMMA / sum_k p_k * mu_k**GAMMA   over present, scored teammates
    mu_i'   = min(mu_i + KAPPA * L * w_i / p_i, max(CAP_MU, mu_i))                    (conditional minutes target)
    p_i'    = 1 - (1 - p_i) * exp(-LAMBDA * L / 40)                                     (LAMBDA = 0: no lift)

Only min_mu (and p_play when LAMBDA != 0) changes; the B1 law, D5, the stat means' minutes-ratio law and the joint
game PMF consume the adjusted target exactly as they consume the native one. min_mu_s12_base keeps the pre-S12 value.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ID = "CBB_S12_R_RD"
ENABLED = True                     # S12 gate PASSED both seasons (results/cmp_F202{5,6}_R_RD_vs_R_S11.json); False = ab4017e
ABS_P, ABS_MU, CAP_MU = 0.5, 10.0, 38.0
# results/fit_POOLED.json (F2025 + F2026, 7,999 affected team-games, 173,712 teammate rows): gamma by SSE on {0,1,2},
# kappa closed form given gamma, lambda Bernoulli MLE (gain 5e-5 nats: participation effectively unchanged)
KAPPA, GAMMA, LAMBDA = 0.5291849877683898, 0.0, -0.0010514068703005497


def apply(rows: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rep = {"id": ID, "enabled": ENABLED, "teams_adjusted": 0, "players_adjusted": 0, "lost_minutes": 0.0}
    if not ENABLED or rows.empty or not {"p_play_base", "min_mu_base", "player_suppression"} <= set(rows.columns):
        return rows, rep
    rows = rows.copy()
    rows["min_mu_s12_base"] = rows["min_mu"].astype(float)
    out = (rows["player_suppression"] == "CONFIRMED_UNAVAILABLE").to_numpy()
    pb, mb = rows["p_play_base"].to_numpy(float), rows["min_mu_base"].to_numpy(float)
    absent = out & (pb >= ABS_P) & (mb >= ABS_MU)
    key = (rows["game_id"].astype(str) + "|" + rows["team_id"].astype(str)).to_numpy()
    lost = pd.Series(np.where(absent, pb * mb, 0.0)).groupby(key).transform("sum").to_numpy()
    p, mu = rows["p_play"].to_numpy(float), rows["min_mu"].to_numpy(float)
    present = (rows["player_suppression"] == "").to_numpy() & (p > 0) & np.isfinite(mu)
    wt = np.where(present, p * np.maximum(mu, 0.0) ** GAMMA, 0.0)
    den = pd.Series(wt).groupby(key).transform("sum").to_numpy()
    hit = present & (lost > 0) & (den > 0)
    x = np.where(hit, lost * wt / np.where(den > 0, den, 1.0) / np.maximum(p, 1e-3), 0.0)
    rows["min_mu"] = np.where(hit, np.minimum(mu + KAPPA * x, np.maximum(CAP_MU, mu)), mu)
    if LAMBDA:
        rows["p_play"] = np.where(hit, 1 - (1 - p) * np.exp(-LAMBDA * lost / 40.0), p)
    rep.update(teams_adjusted=int(len(set(key[hit]))), players_adjusted=int(hit.sum()),
               lost_minutes=float(pd.Series(lost[absent]).sum()),
               added_expected_minutes=float((p * (rows["min_mu"].to_numpy(float) - mu))[hit].sum()))
    return rows, rep
