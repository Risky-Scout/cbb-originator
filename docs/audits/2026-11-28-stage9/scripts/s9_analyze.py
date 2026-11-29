"""Stage 09 analysis of one evaluated population (INNER or PROTECTED): participation, starters, minutes, team counts,
conservation, downstream stats; paired game-cluster bootstrap (B = 1000, seed 20261129) of arm deltas.

    s9_analyze.py EVAL_PARQUET LABEL OUT_JSON
"""
import json, sys
import numpy as np, pandas as pd

ev_path, label, out = sys.argv[1:4]
e = pd.read_parquet(ev_path)
tm = pd.read_parquet(ev_path.replace(".parquet", "_team.parquet"))
ARMS = [a for a in ("INC", "A", "B", "C0", "C", "D") if f"{a}_crps_unc" in e]
STEPS = [("A", "INC"), ("B", "A"), ("C0", "B"), ("C", "C0"), ("C", "B"), ("D", "C"), ("D", "INC"), ("C", "INC")]
STEPS = [s for s in STEPS if s[0] in ARMS and s[1] in ARMS]
STATS = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV", "PRA", "PR", "PA", "RA", "STOCKS"]
B, SEED = 1000, 20261129
gcode, gidx = np.unique(e["game_id"], return_inverse=True)
G = len(gcode)
W = np.random.default_rng(SEED).multinomial(G, np.full(G, 1 / G), size=B).astype(float)   # B x G


def ll(p, y):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def boot(vals, mask):
    """mean of vals over mask rows; returns (est, lo, hi, n) with game-cluster bootstrap."""
    m = mask & np.isfinite(vals)
    s = np.bincount(gidx[m], weights=vals[m], minlength=G)
    n = np.bincount(gidx[m], minlength=G).astype(float)
    if n.sum() == 0:
        return None
    bs = (W @ s) / np.maximum(W @ n, 1e-12)
    return [float(s.sum() / n.sum()), float(np.quantile(bs, .025)), float(np.quantile(bs, .975)), int(n.sum())]


def slope(p, y):
    x = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))
    X = np.column_stack([np.ones_like(x), x])
    b = np.zeros(2)
    for _ in range(50):
        q = 1 / (1 + np.exp(-np.clip(X @ b, -35, 35)))
        H = (X * (q * (1 - q))[:, None]).T @ X + 1e-9 * np.eye(2)
        st = np.linalg.solve(H, X.T @ (y - q))
        b += st
        if np.abs(st).max() < 1e-10:
            break
    return float(b[1])


y = e["played"].to_numpy(float)
tier = e["role_diagnostic"].fillna("NONE")
miss = e["h_miss_streak"].fillna(0)
appn = e["h_app_n"].fillna(0)
absence = np.select([(e["tgi"] == 0), (appn == 0), (miss == 0), (miss == 1), (miss <= 3)],
                    ["OPENER", "NEVER_APPEARED", "APPEARED_LAST", "NEW_ABSENCE_1", "ABSENT_2_3"], "CHRONIC_4P")
strata = {"ALL": np.ones(len(e), bool)}
strata.update({f"tier={t}": (tier == t).to_numpy() for t in sorted(tier.unique())})
strata.update({f"absence={a}": absence == a for a in np.unique(absence)})
strata.update({f"cold={c}": (e["cold_start_class"] == c).to_numpy() for c in sorted(e["cold_start_class"].dropna().unique())})
strata["openers_tg_le_2"] = (e["tgi"] <= 2).to_numpy()
strata["p0_gt_0.97"] = (e["p_play"] > 0.97).to_numpy()
strata["realized_starter"] = (e["starter"] == 1).to_numpy()
strata["realized_bench"] = (e["starter"] == 0).to_numpy()
played = y > 0
# identical comparison eligibility for every arm: conditional metrics only where EVERY arm's conditional law is represented
cond_ok = played & np.all([np.isfinite(e[f"{a}_crps_cond"].to_numpy()) for a in ARMS], axis=0)
stat_arms = [a for a in ARMS if f"{a}_PTS" in e]
stat_ok = played & (np.all([np.isfinite(e[f"{a}_PTS"].to_numpy()) for a in stat_arms], axis=0) if stat_arms else True)
res_disp = {"played_rows": int(played.sum()), "conditional_common_rows": int(cond_ok.sum()),
            "excluded_CONDITIONAL_LAW_NOT_REPRESENTED_IN_DRAWS": int((played & ~cond_ok).sum()),
            "stat_common_rows": int(np.sum(stat_ok)), "rule": "conditional minutes and stat metrics of ALL arms on the common rows; "
            "unconditional minutes CRPS on all rows (always defined)"}
res = {"comparison_eligibility": res_disp, "label": label, "games": int(G), "rows": int(len(e)), "played_rows": int(played.sum()), "arms": ARMS}

# ---------------------------------------------------------------------------- participation
part = {}
for a in ARMS:
    p = e[f"{a}_p"].to_numpy()
    part[a] = {"logloss": float(ll(p, y).mean()), "brier": float(((p - y) ** 2).mean()), "citl": float(p.mean() - y.mean()),
               "slope": slope(p, y),
               "reliability": [{"bin": f"{lo:.2f}-{hi:.2f}", "n": int(((p >= lo) & (p < hi)).sum()),
                                "p": float(p[(p >= lo) & (p < hi)].mean()) if ((p >= lo) & (p < hi)).any() else None,
                                "y": float(y[(p >= lo) & (p < hi)].mean()) if ((p >= lo) & (p < hi)).any() else None}
                               for lo, hi in [(0, .02), (.02, .05), (.05, .1), (.1, .2), (.2, .35), (.35, .5), (.5, .65),
                                              (.65, .8), (.8, .9), (.9, .97), (.97, 1.01)]],
               "by_stratum": {k: {"n": int(m.sum()), "logloss": float(ll(p[m], y[m]).mean()), "p": float(p[m].mean()),
                                  "y": float(y[m].mean())} for k, m in strata.items() if m.sum() > 0}}
res["participation"] = part
res["participation_paired"] = {f"{a}-{b}": {k: boot(ll(e[f"{a}_p"].to_numpy(), y) - ll(e[f"{b}_p"].to_numpy(), y), m)
                                             for k, m in strata.items() if m.sum() >= 30} for a, b in STEPS}
# ---------------------------------------------------------------------------- starters
if "pi_start" in e and e["pi_start"].notna().any():
    s = e["starter"].to_numpy(float)
    pi = e["pi_start"].to_numpy()
    ok = np.isfinite(pi)
    pa = e["pA"].to_numpy()
    res["starters"] = {"n": int(ok.sum()), "logloss": float(ll(pi[ok], s[ok]).mean()), "brier": float(((pi[ok] - s[ok]) ** 2).mean()),
                       "citl": float(pi[ok].mean() - s[ok].mean()), "slope": slope(pi[ok], s[ok]),
                       "reliability": [{"bin": f"{lo:.2f}-{hi:.2f}", "n": int(((pi >= lo) & (pi < hi) & ok).sum()),
                                        "p": float(pi[(pi >= lo) & (pi < hi) & ok].mean()) if ((pi >= lo) & (pi < hi) & ok).any() else None,
                                        "y": float(s[(pi >= lo) & (pi < hi) & ok].mean()) if ((pi >= lo) & (pi < hi) & ok).any() else None}
                                       for lo, hi in [(0, .02), (.02, .1), (.1, .25), (.25, .5), (.5, .75), (.75, .9), (.9, .98), (.98, 1.01)]],
                       "top5_exact_rate": float(tm["start_top5_exact"].mean()), "top5_mean_overlap": float(tm["start_top5_overlap"].mean()),
                       "feasible_team_rate": float(tm["feasible"].mean()), "team_games": int(len(tm)),
                       "distortion_rows_pi_gt_pA": int((pi[ok] > pa[ok] + 1e-12).sum()),
                       "distortion_mean_abs_pB_minus_pA": float(np.abs(e["B_p"] - e["pA"]).mean()) if "B_p" in e else None,
                       "distortion_max_abs_pB_minus_pA": float(np.abs(e["B_p"] - e["pA"]).max()) if "B_p" in e else None,
                       "starters_who_did_not_play": int(((s > 0) & (y == 0)).sum())}
# ---------------------------------------------------------------------------- minutes
mins = {}
ym = e["y_min0"].to_numpy()
for a in ARMS:
    em = e[f"{a}_emin_cond"].to_numpy()
    low = e[f"{a}_p_low5"].to_numpy()
    mins[a] = {"undefined_conditional_rows_played": int((~np.isfinite(em) & played).sum()),
               "crps_unconditional": float(e[f"{a}_crps_unc"].mean()),
               "crps_conditional_played": float(e.loc[cond_ok, f"{a}_crps_cond"].mean()),
               "bias_conditional": float((em - ym)[cond_ok].mean()), "mae_conditional_mean": float(np.abs(em - ym)[cond_ok].mean()),
               "rmse_conditional_mean": float(np.sqrt(((em - ym)[cond_ok] ** 2).mean())),
               "low5_forecast": float(low[cond_ok].mean()), "low5_realized": float((ym[cond_ok] < 5).mean()),
               "by_stratum": {k: {"n": int((m & cond_ok).sum()), "crps_cond": float(e.loc[m & cond_ok, f"{a}_crps_cond"].mean()),
                                  "bias_cond": float((em - ym)[m & cond_ok].mean()),
                                  "low5_f": float(low[m & cond_ok].mean()), "low5_y": float((ym[m & cond_ok] < 5).mean())}
                              for k, m in strata.items() if (m & cond_ok).sum() > 0}}
res["minutes"] = mins
res["minutes_paired"] = {}
for a, b in STEPS:
    r_ = {}
    for k, m in strata.items():
        if m.sum() < 30:
            continue
        r_[k] = {"crps_unc": boot((e[f"{a}_crps_unc"] - e[f"{b}_crps_unc"]).to_numpy(), m),
                 "crps_cond": boot((e[f"{a}_crps_cond"] - e[f"{b}_crps_cond"]).to_numpy(), m & cond_ok),
                 "bias_cond_change": boot((e[f"{a}_emin_cond"] - e[f"{b}_emin_cond"]).to_numpy(), m & cond_ok)}
    res["minutes_paired"][f"{a}-{b}"] = r_
# ---------------------------------------------------------------------------- team counts and conservation
res["team"] = {a: {"n_play_bias": float((tm[f"{a}_n_play_mean"] - tm["y_n_play"]).mean()),
                   "n_play_crps": float(tm[f"{a}_n_play_crps"].mean()),
                   "conservation_violation_rate_10min": float(tm[f"{a}_conservation_viol_10"].mean()),
                   "mean_active_minutes_minus_5D": float(tm[f"{a}_min_sum_dev_mean"].mean())} for a in ARMS}
res["team"]["realized"] = {"y_starters_eq_5": float((tm["y_starters"] == 5).mean()),
                           "y_min_sum_minus_5D_regulation_share_abs_le_2": float((np.abs(tm["y_min_sum"] - 5 * (40 + 5 * tm["ot"].fillna(0))) <= 2).mean())}
# ---------------------------------------------------------------------------- downstream
ds_arms = [a for a in ARMS if f"{a}_PTS" in e]
if ds_arms:
    res["downstream"] = {a: {s: float(e.loc[stat_ok, f"{a}_{s}"].mean()) for s in STATS} for a in ds_arms}
    res["downstream_paired"] = {f"{a}-{b}": {s: boot((e[f"{a}_{s}"] - e[f"{b}_{s}"]).to_numpy(), stat_ok) for s in STATS}
                                for a, b in STEPS if a in ds_arms and b in ds_arms}
    pz = {}
    yp = e["y_PTS"].to_numpy() if "y_PTS" in e else None
    for a in ds_arms:
        f0 = e[f"{a}_P_PTS0"].to_numpy()
        pz[a] = {k: {"n": int((m & stat_ok).sum()), "forecast": float(f0[m & stat_ok].mean()),
                    "realized": float((yp[m & stat_ok] == 0).mean())}
                 for k, m in strata.items() if k.startswith("tier=") or k == "ALL"}
    res["pts_zero_conditional"] = pz
json.dump(res, open(out, "w"), indent=1, default=float)
print(json.dumps({"participation": {a: {k: part[a][k] for k in ("logloss", "brier", "citl", "slope")} for a in ARMS},
                  "minutes": {a: {k: mins[a][k] for k in ("crps_unconditional", "crps_conditional_played", "bias_conditional", "low5_forecast", "low5_realized")} for a in ARMS},
                  "team": res["team"]}, indent=1))
