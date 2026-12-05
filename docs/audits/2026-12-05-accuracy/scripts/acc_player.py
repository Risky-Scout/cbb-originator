#!/usr/bin/env python3
"""ACC-0 player survey (read-only): residual minutes / participation / scoring-rate error of the PRODUCTION DAILY-REFIT model.

Population: every production run whose run_summary.model_identity.model_kind == DAILY_WALK_FORWARD; per (game, player) the last
run with prediction_as_of <= the row's prediction_cutoff_utc; joined to flagship.player_game_outcomes (2026-27 finals).
Tiers: role_l5_minutes_rank 1-5 / 6-8 / 9+, cold_start_class, teammate-absent (team has a CONFIRMED_UNAVAILABLE row with
p_play_base >= 0.5 and min_mu_base >= 10 in the same run). Game-clustered bootstrap (B 400). Writes one JSON to qa/s14/acc/.
"""
import glob, json, os
import numpy as np, pandas as pd, duckdb, pyarrow.parquet as pq

PROD = "/var/lib/sports-models/cbb-originator/prod"
OUT = "/var/lib/sports-models/cbb-originator/qa/s14-20261202/acc"
WANT = ["game_id", "team_id", "player_id", "prediction_cutoff_utc", "cold_start_class", "role_l5_minutes_rank", "p_play", "min_mu",
        "min_sigma", "cur_n_app", "PTS_mu", "REB_mu", "AST_mu", "FG3M_mu", "player_suppression", "p_play_base", "min_mu_base",
        "min_mu_s12_base"]
fr, kinds = [], {}
for d in sorted(glob.glob(PROD + "/runs/R*")):
    try:
        rs = json.load(open(d + "/run_summary.json"))
    except Exception:
        continue
    k = (rs.get("model_identity") or {}).get("model_kind")
    kinds[k] = kinds.get(k, 0) + 1
    f = d + "/model_inputs.parquet"
    if k != "DAILY_WALK_FORWARD" or not os.path.exists(f):
        continue
    have = set(pq.read_schema(f).names)
    x = pd.read_parquet(f, columns=[c for c in WANT if c in have])
    for c in WANT:
        if c not in x:
            x[c] = np.nan
    x["player_suppression"] = x["player_suppression"].fillna("")
    x["p_play_base"] = x["p_play_base"].fillna(x["p_play"]); x["min_mu_base"] = x["min_mu_base"].fillna(x["min_mu"])
    x["min_mu_s12_base"] = x["min_mu_s12_base"].fillna(x["min_mu"])
    x["pa"] = pd.Timestamp(rs["prediction_as_of"]).tz_convert("UTC") if pd.Timestamp(rs["prediction_as_of"]).tzinfo else pd.Timestamp(rs["prediction_as_of"], tz="UTC")
    x["run_id"] = rs["run_id"]; x["model_version"] = rs["model_identity"].get("model_version")
    fr.append(x)
print("run kinds", kinds)
X = pd.concat(fr, ignore_index=True)
X["co"] = pd.to_datetime(X["prediction_cutoff_utc"], utc=True)
X = X[X["pa"] <= X["co"]].sort_values("pa")
cu = (X["player_suppression"] == "CONFIRMED_UNAVAILABLE") & (X["p_play_base"] >= 0.5) & (X["min_mu_base"] >= 10)
X["team_absent"] = cu.groupby([X["run_id"], X["game_id"], X["team_id"]]).transform("max")
X = X.groupby(["game_id", "player_id"]).tail(1)
st = json.load(open(PROD + "/state/CURRENT.json"))
db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
db = db if os.path.isabs(db) else os.path.join(PROD, "state", db)
c = duckdb.connect(db, read_only=True)
O = c.execute("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, minutes, points, reb, ast, "
              "three_pm, starter from flagship.player_game_outcomes where season = 2027").df()
c.close()
gfin = set(O["game_id"])
X = X[X["game_id"].isin(gfin)]
J = X.merge(O, on=["game_id", "team_id", "player_id"], how="left")
J["minutes"] = J["minutes"].fillna(0); J["played"] = J["minutes"] > 0
unproj = O.merge(X[["game_id", "team_id", "player_id"]], how="left", indicator=True)
unproj = unproj[(unproj["_merge"] == "left_only") & (unproj["minutes"] > 0) & unproj["game_id"].isin(set(X["game_id"]))]
print("daily-fit rows", len(J), "games", J["game_id"].nunique(), "players", J["player_id"].nunique(), "played", int(J["played"].sum()),
      "date range", X["pa"].min(), X["pa"].max())
print("UNPROJECTED players who played (in covered games):", len(unproj), "minutes mean", round(float(unproj["minutes"].mean()), 1),
      "points mean", round(float(unproj["points"].mean()), 2), "share of team minutes", round(float(unproj["minutes"].sum() / O[O["game_id"].isin(set(X['game_id']))]["minutes"].sum()), 4))

rng = np.random.default_rng(20261205)
def boot(df, f, B=400):
    g = df["game_id"].to_numpy(); u, inv = np.unique(g, return_inverse=True)
    pt = f(df); vals = []
    idx = [np.flatnonzero(inv == i) for i in range(len(u))]
    for _ in range(B):
        s = np.concatenate([idx[i] for i in rng.integers(0, len(u), len(u))])
        vals.append(f(df.iloc[s]))
    return [round(float(pt), 4), round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]

J["tier"] = np.select([J["role_l5_minutes_rank"] <= 5, J["role_l5_minutes_rank"] <= 8], ["TOP5", "ROT6_8"], "BENCH9P")
J.loc[J["role_l5_minutes_rank"].isna(), "tier"] = "NO_RANK"
J["cold"] = J["cold_start_class"].fillna("NA")
J["hist"] = np.select([J["cur_n_app"].fillna(0) == 0, J["cur_n_app"].fillna(0) <= 3], ["APP0", "APP1_3"], "APP4P")
P = J[J["player_suppression"] == ""].copy()
res = {"population": "PRODUCTION_DAILY_FIT last pre-cutoff run", "rows": int(len(P)), "games": int(P["game_id"].nunique()),
       "players": int(P["player_id"].nunique()), "unprojected_played": int(len(unproj)), "by": {}}
def summarize(lab, S):
    pl = S[S["played"]]
    r = {"rows": int(len(S)), "played": int(len(pl)), "games": int(S["game_id"].nunique()), "players": int(S["player_id"].nunique())}
    if len(S) >= 30:
        r["participation_bias(played-p)"] = boot(S, lambda d: (d["played"] - d["p_play"]).mean())
    if len(pl) >= 30:
        r["min_bias_c(min-mu)"] = boot(pl, lambda d: (d["minutes"] - d["min_mu"]).mean())
        r["min_mae_c"] = round(float((pl["minutes"] - pl["min_mu"]).abs().mean()), 2)
        r["pts_bias_c(pts-PTS_mu)"] = boot(pl, lambda d: (d["points"] - d["PTS_mu"]).mean())
        q = pl[(pl["minutes"] >= 5) & (pl["min_mu"] >= 3)]
        if len(q) >= 30:
            r["pts_per_min_ratio(real/pred)"] = boot(q, lambda d: (d["points"].sum() / d["minutes"].sum()) / (d["PTS_mu"].sum() / d["min_mu"].sum()))
            r["pts_given_minutes_bias"] = boot(q, lambda d: (d["points"] - d["PTS_mu"] * d["minutes"] / d["min_mu"]).mean())
    res["by"][lab] = r
    print(lab, json.dumps(r))
summarize("ALL", P)
for t in ("TOP5", "ROT6_8", "BENCH9P", "NO_RANK"):
    summarize(f"tier={t}", P[P["tier"] == t])
for t in sorted(P["cold"].unique()):
    summarize(f"cold={t}", P[P["cold"] == t])
for t in ("APP0", "APP1_3", "APP4P"):
    summarize(f"hist={t}", P[P["hist"] == t])
summarize("teammate_absent", P[P["team_absent"]])
summarize("teammate_absent&ROT6_8", P[P["team_absent"] & (P["tier"] == "ROT6_8")])
summarize("no_absent", P[~P["team_absent"]])
summarize("ROT6_8&no_absent", P[~P["team_absent"] & (P["tier"] == "ROT6_8")])
os.makedirs(OUT, exist_ok=True)
json.dump(res, open(OUT + "/acc_player_survey.json", "w"), indent=1)
