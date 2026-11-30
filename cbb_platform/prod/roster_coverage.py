"""ROSTER_COVERAGE_RISK (S10 Checkpoint B / B1): empirical risk that a team's pregame candidate set is incomplete.

Target (docs/audits/2026-11-28-s10 Gate 2.7): regulation team-game box minutes from players OUTSIDE the pregame
candidate set >= 10 (the coverage-gap mode, mean ~50 min). Ridge logistic on pregame-knowable aggregates of the
candidate set, fitted on F2024; AUC F2025 0.933 / F2026 0.839, Brier 0.0133 vs climatology 0.0294 (F2025).

Disposition only: the forecast is unchanged; a team-game above the sealed threshold (5% FPR on F2025) adds the game
reason ROSTER_COVERAGE_RISK (priced, published, never actionable: production_board UNRESOLVED_AVAILABILITY).
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ID = "CBB_ROSTER_COVERAGE_RISK_V1"
REASON = "ROSTER_COVERAGE_RISK"
PARAMS = Path(__file__).resolve().parent / "roster_coverage_params.json"
PARAMS_SHA256 = "8e5c64da5ff146331a12cf91f60f0a870605660df8d60b1e32d264e49a2a1e8b"
ENABLED = True
REQUIRED_COLUMNS = ("game_id", "team_id", "player_id", "p_play", "min_mu", "cold_start_class", "cur_n_app",
                    "prediction_cutoff_utc")
FEATURES = ("tgi0", "tgi1_4", "log1p_tgi", "nov", "n_cand", "n_hist_share", "n_cold_nohist", "n_cold_transfer",
            "gap_sum_mu", "gap_sum_pmu", "n_mu_ge15")


class CoverageParamsError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def params() -> dict:
    raw = PARAMS.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PARAMS_SHA256:
        raise CoverageParamsError(f"{PARAMS.name}: sha256 mismatch")
    return json.loads(raw)


def team_features(rows: pd.DataFrame, month: pd.Series | None = None) -> pd.DataFrame:
    """One row per (game_id, team_id) from the candidate rows: p_play, min_mu, cold_start_class, cur_n_app (current
    season appearances); month = tip month per game_id (None -> from prediction_cutoff_utc)."""
    d = rows.copy()
    d["_napp"] = pd.to_numeric(d.get("cur_n_app", pd.Series(np.nan, index=d.index)), errors="coerce").fillna(0.0)
    d["_pmu"] = d["p_play"].fillna(0.5) * d["min_mu"].fillna(0.0)
    g = d.groupby(["game_id", "team_id"], sort=True)
    t = g.agg(n_cand=("player_id", "size"), tgi=("_napp", "max"), n_hist=("_napp", lambda s: int((s > 0).sum())),
              n_cold_nohist=("cold_start_class", lambda s: int((s == "COLD_NO_HISTORY").sum())),
              n_cold_transfer=("cold_start_class", lambda s: int((s == "COLD_TRANSFER_IN").sum())),
              sum_mu=("min_mu", "sum"), sum_pmu=("_pmu", "sum"),
              n_mu_ge15=("min_mu", lambda s: int((s >= 15).sum()))).reset_index()
    if month is None:
        cut = pd.to_datetime(d.groupby("game_id")["prediction_cutoff_utc"].first(), utc=True)
        month = cut.dt.tz_convert("America/New_York").dt.month
    t["month"] = t["game_id"].map(month).to_numpy()
    return t


def design(t: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"tgi0": (t["tgi"] == 0).astype(float), "tgi1_4": t["tgi"].between(1, 4).astype(float),
                         "log1p_tgi": np.log1p(t["tgi"]), "nov": (t["month"] == 11).astype(float), "n_cand": t["n_cand"],
                         "n_hist_share": t["n_hist"] / t["n_cand"], "n_cold_nohist": t["n_cold_nohist"],
                         "n_cold_transfer": t["n_cold_transfer"], "gap_sum_mu": (200 - t["sum_mu"]).clip(lower=-100) / 10,
                         "gap_sum_pmu": (200 - t["sum_pmu"]).clip(lower=-100) / 10, "n_mu_ge15": t["n_mu_ge15"]})


def risk(t: pd.DataFrame) -> np.ndarray:
    p = params()
    X = design(t)
    mu, sd = pd.Series(p["scaler"]["mu"]), pd.Series(p["scaler"]["sd"])
    Z = ((X[list(FEATURES)] - mu[list(FEATURES)]) / sd[list(FEATURES)]).to_numpy(float)
    b = np.array([p["coef"][k] for k in FEATURES])
    z = p["coef"]["intercept"] + Z @ b
    return 1.0 / (1.0 + np.exp(-z))


def flags(rows: pd.DataFrame, month: pd.Series | None = None) -> pd.DataFrame:
    """game_id, team_id, risk, flagged (risk > sealed threshold)."""
    t = team_features(rows, month)
    t["risk"] = risk(t) if len(t) else np.array([])
    t["flagged"] = t["risk"] > params()["threshold"]
    return t[["game_id", "team_id", "risk", "flagged"]]
