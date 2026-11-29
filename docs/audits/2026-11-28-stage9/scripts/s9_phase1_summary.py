"""Phase 1 tables: §1 distortion budget (A0 incumbent vs the JM2-style candidate C, same draws) and the A0 / A1 / A2 ladder
by role (TOP5 / ROTATION / BENCH / COLD_NO_HISTORY) and pregame regime; paired game-cluster bootstrap (B = 1000).
    s9_phase1_summary.py PHASE1_DIR OUT_JSON"""
import json, sys
import numpy as np, pandas as pd

di, out = sys.argv[1:3]
e = pd.read_parquet(f"{di}/phase1_rows.parquet")
tm = pd.read_parquet(f"{di}/phase1_teams.parquet")
e["role4"] = np.where(e["cold_start_class"] == "COLD_NO_HISTORY", "COLD_NO_HISTORY", e["role_diagnostic"])
pl = e["played"] > 0
gcode, gi = np.unique(e["game_id"], return_inverse=True)
G = len(gcode)
W = np.random.default_rng(20261129).multinomial(G, np.full(G, 1 / G), size=1000).astype(float)


def boot(v, m):
    m = m & np.isfinite(v)
    s = np.bincount(gi[m], weights=v[m], minlength=G); n = np.bincount(gi[m], minlength=G).astype(float)
    if n.sum() == 0:
        return None
    b = (W @ s) / np.maximum(W @ n, 1e-12)
    return [float(s.sum() / n.sum()), float(np.quantile(b, .025)), float(np.quantile(b, .975)), int(n.sum())]


groups = {"ALL": np.ones(len(e), bool)}
groups.update({f"role={r}": (e["role4"] == r).to_numpy() for r in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS", "COLD_NO_HISTORY")})
groups.update({f"regime={g}": (e["regime"] == g).to_numpy() for g in ("NORMAL", "FRESH_SHOCK", "RETURN_CANDIDATE")})
groups["player_return_from_absence"] = ((e["h_miss_streak"] >= 1) & (e["h_app_n"] > 0)).to_numpy()
res = {"pilot": {"games": int(G), "rows": int(len(e)), "played": int(pl.sum()), "team_games": int(len(tm)),
                 "regimes_team_games": tm["regime"].value_counts().to_dict()}}

# ---------------------------------------------------------------- §1 distortion budget (means over rows of the group)
dist = {}
for k, m in groups.items():
    mp = m & pl
    x = e[m]; xp = e[mp]
    dist[k] = {"n": int(m.sum()), "n_played": int(mp.sum()),
               "mu_intended": float(x["min_mu"].mean()),
               "raw_sampled_mean_unclipped": float(x["raw_unclipped_mean"].mean()),
               "post_clip_mean_A0": float(x["A0_post_clip_mean"].mean()),
               "post_scale_conditional_mean_A0": float(x["A0_Ecm"].mean()),
               "jensen_clip_bias_A0": float((x["A0_post_clip_mean"] - x["raw_unclipped_mean"]).mean()),
               "conditional_mean_A1": float(x["A1_Ecm"].mean()), "conditional_mean_A2": float(x["A2_Ecm"].mean()),
               "candidate_C_conditional_mean_post_projection": float(np.nanmean(x["C_Ecm"])),
               "unconditional_mean_A0_p_x_E": float(x["A0_Eum"].mean()), "unconditional_mean_C": float(x["C_Eum"].mean()),
               "net_projection_transfer_C_unconditional": float(x["C_proj_transfer"].mean()),
               "conditional_var_A0": float(x["A0_Vcm"].mean()), "conditional_var_C": float(np.nanmean(x["C_Vcm"])),
               "variance_compression_C_over_A0": float(np.nanmean(x["C_Vcm"]) / x["A0_Vcm"].mean()),
               "unconditional_var_A0": float(x["A0_Vum"].mean()), "unconditional_var_C": float(x["C_Vum"].mean()),
               "P_M0_given_play_A0": float(x["A0_P0c"].mean()), "P_Mle2_given_play_A0": float(x["A0_P2c"].mean()),
               "P_Mle2_given_play_C": float(np.nanmean(x["C_P2c"])),
               "realized_played_mean": float(xp["y"].mean()) if mp.any() else None,
               "realized_played_P_le2": float((xp["y"] <= 2).mean()) if mp.any() else None,
               "realized_play_rate": float(x["played"].mean()), "p0_mean": float(x["p_play"].mean()), "pC_mean": float(x["C_p"].mean())}
res["distortion_budget"] = dist
# net transfer between role categories during projection (per team-game, minutes)
tg_n = e.groupby(["game_id", "team_id"]).ngroups
res["projection_net_transfer_by_role_per_team_game"] = {r: float(e.loc[e["role4"] == r, "C_proj_transfer"].sum() / tg_n)
                                                         for r in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS", "COLD_NO_HISTORY")}
# team totals, regulation vs OT
tot = {}
for name, m in (("REGULATION_ot0", tm["ot"] == 0), ("OVERTIME_ot_ge1", tm["ot"] >= 1), ("ALL", tm["ot"] >= 0)):
    t = tm[m]
    tot[name] = {"team_games": int(len(t))} | {c: float(t[c].mean()) for c in
                 ("T_base_p_mu", "T_A0_raw_unclipped", "T_A0_clipped_scaled", "T_A1", "T_A2", "T_C_raw", "T_C_proj", "T_5D",
                  "T_realized_candidates", "cons_A0_within1", "cons_A1_within1", "cons_A2_within1", "cons_C_within1")}
res["team_totals"] = tot

# ---------------------------------------------------------------- A0 / A1 / A2 ladder (+ C reference)
def metrics(a, m):
    mp = m & pl
    em = e[f"{a}_Ecm"]; y = e["y"]
    resid2 = ((y - em) ** 2)[mp].mean()
    return {"crps_conditional": float(e.loc[mp, f"{a}_crps_c"].mean()), "crps_unconditional": float(e.loc[m, f"{a}_crps_u"].mean()),
            "mae_conditional_mean": float(np.abs(y - em)[mp].mean()), "bias_conditional": float((em - y)[mp].mean()),
            "variance_ratio_model_over_mse": float(e.loc[mp, f"{a}_Vcm"].mean() / resid2),
            "cov_below_q10": float((y <= e[f"{a}_q10"])[mp].mean()), "cov_below_q90": float((y <= e[f"{a}_q90"])[mp].mean()),
            "P_le2_forecast": float(e.loc[mp, f"{a}_P2c"].mean()), "P_le2_realized": float((y <= 2)[mp].mean()),
            "P0_forecast": float(e.loc[mp, f"{a}_P0c"].mean())}


lad = {}
for k, m in groups.items():
    lad[k] = {a: metrics(a, m) for a in ("A0", "A1", "A2", "C")}
    lad[k]["paired"] = {}
    for a, b in (("A1", "A0"), ("A2", "A1"), ("A2", "A0")):
        lad[k]["paired"][f"{a}-{b}"] = {
            "crps_conditional": boot((e[f"{a}_crps_c"] - e[f"{b}_crps_c"]).to_numpy(), m & pl.to_numpy()),
            "crps_unconditional": boot((e[f"{a}_crps_u"] - e[f"{b}_crps_u"]).to_numpy(), m),
            "bias_change": boot((e[f"{a}_Ecm"] - e[f"{b}_Ecm"]).to_numpy(), m & pl.to_numpy()),
            "abs_error_change": boot((np.abs(e["y"] - e[f"{a}_Ecm"]) - np.abs(e["y"] - e[f"{b}_Ecm"])).to_numpy(), m & pl.to_numpy())}
res["ladder"] = lad
res["conservation_team_sims_within_1min"] = {a: float(tm[f"cons_{a}_within1"].mean()) for a in ("A0", "A1", "A2", "C")}
json.dump(res, open(out, "w"), indent=1, default=float)
print("ok")
