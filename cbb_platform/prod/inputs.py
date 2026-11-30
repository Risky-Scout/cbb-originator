"""Frozen-model inputs for each target game: the Phase 1B marginal forecasts (props_v0.predict / _band_sigma and
props_v0_participation.predict with the frozen marginal artifact -- exactly marginal.stage_oos), the pregame shared
environment (structural.env_predict with the frozen JM1_FINAL env), and the availability record.

Availability policy (JM1_FINAL has no validated teammate opportunity-redistribution model):
  * a player CONFIRMED unavailable (status OUT) is not priced (his own markets are suppressed);
  * statuses are recorded beside the forecast; nothing is redistributed to teammates (P(play) and the minutes draws
    of every other candidate are unchanged);
  * an unavailable player who carries a material share of the team's rotation (pregame TOP5_MINUTES role or a
    conditional minutes forecast >= ROTATION_SHOCK_MINUTES) is a rotation shock the frozen model cannot represent:
    the game is marked UNSUPPORTED_ROTATION_SHOCK and is never wager-eligible (the forecast is still shadowed).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from cbb_platform import props_v0 as P, props_v0_participation as Q
from cbb_platform.prod import roster_coverage as RC
from cbb_platform.v2 import latent as L, marginal as M, structural as S

ROTATION_SHOCK_MINUTES = 20.0
UNAVAILABLE = ("OUT", "OUT_FOR_SEASON", "OUT_SEASON", "SUSPENDED", "UNAVAILABLE", "LONG_TERM_OUT", "INELIGIBLE")
# S10 Checkpoint B / B1 (docs/audits/2026-11-28-s10 Gate 3): graded-status P(play) adjustments, logit p' = logit p + delta.
# GTD: offset-logistic MLE -0.86 (SE 0.28), 211 player-games, play rate .175 vs base .230 (chronological dLL -0.030
# [-0.084, +0.034], inconclusive; the GTD gate keeps every GTD row non-actionable). UNKNOWN / NOT_LISTED: no shift
# (NO_REPORT semantics; the NOT_LISTED shift was rejected). QUESTIONABLE / DOUBTFUL / ACTIVE / RETURN: insufficient
# identification (SE >= 0.9) -> no shift. Deterministic: UNAVAILABLE -> not priced (P(play) 0).
# Owner decision 2026-11-29: the GTD shift is SHADOW-ONLY. Official P(play) carries no graded-status shift
# (STATUS_LOGIT_DELTA empty); the fitted shift is applied to p_play_shadow_s10 only (persisted in model_inputs for
# prospective evaluation, never priced).
STATUS_LOGIT_DELTA: dict = {}
SHADOW_STATUS_LOGIT_DELTA = {"GTD": -0.86}
# A provider-confirmed starter plays (P(play) = 1); a confirmed reserve carries no P(play) information in M1_RAW (no
# start model). No current provider emits either; the clamp is inert until one does.
STARTER_STATUSES = ("WILL_START", "CONFIRMED_STARTER")
CONFIRMED_UNAVAILABLE_ZERO = True   # S11 switch (False = 486dc34: unavailable rows kept baseline p_play / min_mu, unscored)
# Optional provider columns (prod/rotowire_feed.availability_frame) carried beside the status. availability_gate marks an
# unresolved status (GTD / QUESTIONABLE / DOUBTFUL / RETURN_DESIGNATION: PRICED_BUT_NON_ACTIONABLE), an unrecognized
# code or a source conflict (suppressed on the boards): the player is still forecast with the model's own P(play),
# unchanged, and no row of his is ever actionable.
AVAILABILITY_EXTRA = ("availability_source", "availability_raw_status", "availability_gate")


def marginal_rows(cand: pd.DataFrame, cfg: dict, v0_state: dict, p_state: dict) -> pd.DataFrame:
    """Phase 1B store columns for every pregame candidate (marginal.stage_oos body; no label column)."""
    if cand.empty:
        raise ValueError("no pregame candidates")
    mu = P.predict(cand, cfg, v0_state)["challenger"]
    sig = P._band_sigma(mu["min"], cfg["minutes_sigma_buckets"], v0_state["minutes_sigma"])
    out = pd.DataFrame({
        "game_id": cand["canonical_game_id"], "team_id": cand["canonical_team_id"], "player_id": cand["canonical_player_id"],
        "player_game_example_id": cand["player_game_example_id"], "prediction_cutoff_utc": cand["prediction_cutoff_utc"],
        "is_home": cand["is_home"], "position_group": cand["pos"], "cold_start_class": cand["cold_start_class"],
        "pool_evidence": cand.get("pool_evidence"), "role_l5_minutes_rank": cand["role_l5_minutes_rank"],
        "role_diagnostic": M.role_of(cand["role_l5_minutes_rank"].to_numpy()),
        "p_play": Q.predict(cand, p_state), "min_mu": mu["min"], "min_sigma": sig,
        "cur_n_app": cand["cur_n_app"] if "cur_n_app" in cand else cand.get("pstd_appearances")})   # S10: coverage risk
    for k, t in cfg["count_targets"].items():
        out[f"{k}_family"] = v0_state["dispersion"][t]["family"]
        out[f"{k}_mu"] = mu[t]
        out[f"{k}_phi"] = float(v0_state["dispersion"][t]["phi"])
    out["pmf_support_max"] = cfg["pmf_support_max"]
    # phase3.load_store normalization of the diagnostic groups
    out["role_diagnostic"] = out["role_diagnostic"].fillna("NO_ROLE_HISTORY")
    out["position_group"] = out["position_group"].fillna("U")
    return out.sort_values(["game_id", "team_id", "player_id"], kind="mergesort").reset_index(drop=True)


def environment(team_frame: pd.DataFrame, env_fit: dict) -> dict:
    envp = S.env_predict(team_frame, env_fit)
    return {(r.game_id, r.team_id): np.array([r.pace_dev, r.own_eff_dev, r.opp_eff_dev]) for r in envp.itertuples(index=False)}


def apply_availability(rows: pd.DataFrame, availability: pd.DataFrame | None) -> tuple[pd.DataFrame, dict]:
    """Attach availability status; choose the priced set; detect rotation shocks. Returns (rows, game_flags)."""
    rows = rows.copy()
    rows["availability_status"] = "NO_REPORT"
    rows["availability_received_at"] = pd.NaT
    extra = [c for c in AVAILABILITY_EXTRA if availability is not None and c in availability]
    if availability is not None and len(availability):
        a = availability.sort_values("received_at").drop_duplicates(["game_id", "player_id"], keep="last")
        rows = rows.drop(columns=["availability_status", "availability_received_at"]).merge(
            a[["game_id", "player_id", "status", "received_at"] + extra].rename(
                columns={"status": "availability_status", "received_at": "availability_received_at"}),
            on=["game_id", "player_id"], how="left")
        rows["availability_status"] = rows["availability_status"].fillna("NO_REPORT")
    if "availability_gate" in rows:
        rows["availability_gate"] = rows["availability_gate"].fillna("")
    out = rows["availability_status"].isin(UNAVAILABLE)
    rows["player_suppression"] = np.where(out, "CONFIRMED_UNAVAILABLE", "")
    rows["p_play_base"] = rows["p_play"].astype(float)
    adj = np.zeros(len(rows))
    for st, dl in STATUS_LOGIT_DELTA.items():
        adj[(rows["availability_status"] == st).to_numpy()] = dl
    pb = rows["p_play_base"].to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        pa = np.where(adj != 0, 1.0 / (1.0 + np.exp(-(np.log(pb / (1 - pb)) + adj))), pb)
    pa = np.where(rows["availability_status"].isin(STARTER_STATUSES).to_numpy() & np.isfinite(pb), 1.0, pa)
    rows["p_play"] = pa
    rows["availability_p_adjust"] = np.where(rows["availability_status"].isin(STARTER_STATUSES), "STARTER_CLAMP",
                                             np.where(adj != 0, "STATUS_LOGIT_SHIFT", ""))
    sadj = np.zeros(len(rows))                                    # SHADOW only (owner 2026-11-29): never priced
    for st, dl in SHADOW_STATUS_LOGIT_DELTA.items():
        sadj[(rows["availability_status"] == st).to_numpy()] = dl
    with np.errstate(divide="ignore", invalid="ignore"):
        ps = np.where(sadj != 0, 1.0 / (1.0 + np.exp(-(np.log(pb / (1 - pb)) + sadj))), pb)
    rows["p_play_shadow_s10"] = np.where(rows["availability_status"].isin(STARTER_STATUSES).to_numpy() & np.isfinite(pb), 1.0, ps)
    missing = ~np.isfinite(rows[["p_play", "min_mu", "min_sigma"] + [f"{s}_mu" for s in L.STATS]].to_numpy(dtype=float)).all(axis=1)
    rows.loc[missing, "player_suppression"] = "MISSING_PLAYER_STATE"
    rows["_scored"] = (rows["player_suppression"] == "") & (rows["p_play"] > 0)
    cov, cov_status = {}, "NOT_EVALUATED_MISSING_COLUMNS"
    if RC.ENABLED and len(rows) and set(RC.REQUIRED_COLUMNS) <= set(rows.columns):   # S10 B1: disposition only
        base = rows[rows["player_suppression"] != "MISSING_PLAYER_STATE"].assign(p_play=rows["p_play_base"])
        if len(base):
            cf = RC.flags(base)
            cov = {g: bool(f.any()) for g, f in cf.groupby("game_id")["flagged"]}
        cov_status = "EVALUATED"
    flags = {}
    for gid, gp in rows.groupby("game_id", sort=True):
        shock = gp[out.loc[gp.index] & ((gp["role_diagnostic"] == "TOP5_MINUTES") | (gp["min_mu"] >= ROTATION_SHOCK_MINUTES))]
        f = []
        if len(shock):
            f.append("UNSUPPORTED_ROTATION_SHOCK")
        if "availability_gate" in gp:                     # an unresolved status in the rotation: the game is uncertain
            unc = gp[(gp["availability_gate"] != "") & ((gp["role_diagnostic"] == "TOP5_MINUTES")
                                                        | (gp["min_mu"] >= ROTATION_SHOCK_MINUTES))]
            if len(unc):
                f.append("AVAILABILITY_UNCERTAIN_ROTATION")
        if gp.loc[gp["_scored"], "team_id"].nunique() < 2:
            f.append("MISSING_PLAYER_STATE")
        if cov.get(gid):
            f.append(RC.REASON)
        flags[gid] = {"reasons": f, "shock_players": shock["player_id"].tolist(), "roster_coverage": cov_status}
    if CONFIRMED_UNAVAILABLE_ZERO:     # S11 (owner amendment §7): confirmed unavailable -> P(play) 0 and minutes 0
        rows["min_mu_base"] = rows["min_mu"].astype(float)
        rows.loc[out, "p_play"] = 0.0
        rows.loc[out, "p_play_shadow_s10"] = 0.0
        rows.loc[out, "min_mu"] = 0.0
    return rows.sort_values(["game_id", "team_id", "player_id"], kind="mergesort").reset_index(drop=True), flags
