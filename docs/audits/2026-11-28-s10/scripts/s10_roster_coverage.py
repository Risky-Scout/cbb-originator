"""S10 Gate 2.7: empirical pregame roster-coverage (incomplete candidate set) risk.
Target: regulation-game team-games whose box minutes from players OUTSIDE the pregame candidate set are >= 10 (Stage 09:
the coverage-gap mode, mean ~52 min; below 10 = walk-on mode). Features: pregame-knowable aggregates of the candidate set
(no outcome of the target game). Fit F2024 -> score F2025, F2026 (chronological; seasons strictly earlier).
Baseline rule (Stage 09): projected sum of p * mu * 40 / E[D] < 200 - r.
    s10_roster_coverage.py OUT_JSON
"""
import json, sys
import duckdb, numpy as np, pandas as pd
from cbb_platform.prod import rotation_s9 as R

out = sys.argv[1]
d = pd.read_parquet("data/qa/large/stage09_work/s9_rows.parquet")
d = d[d["tgi"].notna()].copy()
con = duckdb.connect("data/lockbox_2025_26/canonical/cbb.duckdb", read_only=True)
box = con.execute("SELECT canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, coalesce(minutes,0)::DOUBLE m "
                  "FROM fact.player_games WHERE season >= 2024").df()
con.close()
inset = d[["game_id", "team_id", "player_id"]].drop_duplicates().assign(inset=1)
b = box.merge(inset, on=["game_id", "team_id", "player_id"], how="left")
o = b.assign(out=np.where(b["inset"].isna(), b["m"], 0.0)).groupby(["game_id", "team_id"])["out"].sum().rename("out_min")
d["pmu"] = d["p_play"].fillna(0.5) * d["min_mu"].fillna(0)
tg = d.groupby(["fold_id", "game_id", "team_id"]).agg(
    tip=("tip", "first"), ot=("ot", "first"), tgi=("tgi", "first"), n_cand=("player_id", "size"),
    n_hist=("h_app_n", lambda s: int((s.fillna(0) > 0).sum())), n_cold_nohist=("cold_start_class", lambda s: int((s == "COLD_NO_HISTORY").sum())),
    n_cold_transfer=("cold_start_class", lambda s: int((s == "COLD_TRANSFER_IN").sum())),
    sum_mu=("min_mu", "sum"), sum_pmu=("pmu", "sum"), n_mu_ge15=("min_mu", lambda s: int((s >= 15).sum()))).reset_index()
tg = tg.join(o, on=["game_id", "team_id"])
tg = tg[tg["out_min"].notna() & (tg["ot"] == 0)].copy()
tg["tip"] = pd.to_datetime(tg["tip"], utc=True)
tg["y"] = (tg["out_min"] >= 10).astype(float)
tg["month"] = tg["tip"].dt.month


def X(t):
    return pd.DataFrame({"tgi0": (t["tgi"] == 0).astype(float), "tgi1_4": t["tgi"].between(1, 4).astype(float), "log1p_tgi": np.log1p(t["tgi"]),
                         "nov": (t["month"] == 11).astype(float), "n_cand": t["n_cand"], "n_hist_share": t["n_hist"] / t["n_cand"],
                         "n_cold_nohist": t["n_cold_nohist"], "n_cold_transfer": t["n_cold_transfer"],
                         "gap_sum_mu": (200 * 40 / 40 - t["sum_mu"]).clip(lower=-100) / 10, "gap_sum_pmu": (200 - t["sum_pmu"]).clip(lower=-100) / 10,
                         "n_mu_ge15": t["n_mu_ge15"]})


tr, te = tg[tg["fold_id"] == "F2024"], tg[tg["fold_id"].isin(["F2025", "F2026"])]
Xt = X(tr); mu_, sd_ = Xt.mean(), Xt.std().replace(0, 1)
Z = lambda t: np.column_stack([np.ones(len(t)), ((X(t) - mu_) / sd_).to_numpy()])
beta, H = R.ridge_logistic(Z(tr), tr["y"].to_numpy(), 0.0, 1.0, free=1)


def auc(y, s):
    o = np.argsort(s); r = np.empty(len(s)); r[o] = np.arange(1, len(s) + 1)
    n1 = y.sum(); n0 = len(y) - n1
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


res = {"definition": "y = 1 if regulation team-game box minutes outside the pregame candidate set >= 10", "train": "F2024",
       "coef": dict(zip(["intercept"] + list(Xt.columns), beta.tolist())), "train_n": int(len(tr)), "train_rate": float(tr["y"].mean())}
for F, t in te.groupby("fold_id"):
    p = R.sigmoid(Z(t) @ beta); y = t["y"].to_numpy()
    base_rule = (t["sum_pmu"] < 200 - 3.5).to_numpy()
    r = {"team_games": int(len(t)), "events": int(y.sum()), "rate": float(y.mean()), "mean_out_min_when_event": float(t.loc[y == 1, "out_min"].mean()),
         "auc": auc(y, p), "brier": float(((p - y) ** 2).mean()), "brier_climatology": float(((y.mean() - y) ** 2).mean()),
         "calibration_by_decile": [], "stage09_rule_sum_pmu_lt_196.5": {"flagged": int(base_rule.sum()), "tp": int((base_rule & (y == 1)).sum())}}
    q = pd.qcut(p, 10, labels=False, duplicates="drop")
    for k in range(q.max() + 1):
        r["calibration_by_decile"].append([float(p[q == k].mean()), float(y[q == k].mean()), int((q == k).sum())])
    for fpr in (0.02, 0.05, 0.10):
        thr = np.quantile(p[y == 0], 1 - fpr)
        fl = p > thr
        r[f"at_FPR_{fpr}"] = {"threshold": float(thr), "sensitivity": float(fl[y == 1].mean()), "precision": float(y[fl].mean()), "flagged": int(fl.sum()),
                              "missed_events": int(((~fl) & (y == 1)).sum())}
    r["november"] = {"team_games": int((t["month"] == 11).sum()), "events": int(y[(t["month"] == 11).to_numpy()].sum()),
                     "auc": auc(y[(t["month"] == 11).to_numpy()], p[(t["month"] == 11).to_numpy()])}
    res[F] = r
    print(F, {k: v for k, v in r.items() if k != "calibration_by_decile"})
json.dump(res, open(out, "w"), indent=1)
