#!/usr/bin/env python3
"""ACC-0 read-only survey: what the 2026-27 production records say about pre-tip availability at the game level.

For every production game snapshot (ops/forecasts/*/*/game_pmfs.parquet) and its player run (runs/<run>/model_inputs.parquet):
  gross_delta  = availability_delta (production field; = -sum p_play_base * PTS_mu over CONFIRMED_UNAVAILABLE rows)
  repl_gain    = sum over present teammates of p_play * PTS_mu * (min_mu / min_mu_s12_base - 1)   (R_RD minutes x own rate)
  net_delta    = gross_delta + repl_gain
Selects the last snapshot with prediction_as_of <= cutoff per game, joins finals, prints counts, residual regressions
and the largest absent-starter example. Writes nothing.
"""
import glob, json, os, sys
import numpy as np, pandas as pd, duckdb

PROD = "/var/lib/sports-models/cbb-originator/prod"
OPS = PROD + "/ops"

def finals():
    st = json.load(open(PROD + "/state/CURRENT.json"))
    db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
    if not os.path.isabs(db): db = os.path.join(PROD, "state", db)
    c = duckdb.connect(db, read_only=True)
    try:
        return c.execute("select canonical_game_id game_id, cast(home_points as double) hp, cast(away_points as double) ap "
                         "from flagship.games where home_points is not null").df().set_index("game_id")
    finally: c.close()

COLS = ["game_id", "snapshot_id", "player_run_id", "prediction_as_of", "cutoff_utc", "scheduled_tip_utc", "window",
        "home_team_id", "away_team_id", "neutral_site", "top_down_home", "top_down_away", "availability_delta_home",
        "availability_delta_away", "S_home", "S_away", "model_margin", "model_total", "model_version", "player_engine_id"]
rows = []
for f in sorted(glob.glob(OPS + "/forecasts/*/*/game_pmfs.parquet")):
    g = pd.read_parquet(f, columns=[c for c in COLS if c in pd.read_parquet(f).columns])
    rows.append(g)
G = pd.concat(rows, ignore_index=True)
G["pa"] = pd.to_datetime(G["prediction_as_of"], utc=True, format="mixed"); G["co"] = pd.to_datetime(G["cutoff_utc"], utc=True, format="mixed")
print("game snapshot rows", len(G), "games", G["game_id"].nunique(), "snapshots", G["snapshot_id"].nunique(),
      "dates", G["pa"].min(), G["pa"].max())
G = G[G["pa"] <= G["co"]].sort_values("pa")
first = G.groupby("game_id").head(1).set_index("game_id")
L = G.groupby("game_id").tail(1).set_index("game_id")
print("games with a pre-cutoff snapshot", len(L), "snapshots per game median", G.groupby("game_id").size().median())

# replacement gain from the matched player runs
need = set(L["player_run_id"].dropna()) | set(first["player_run_id"].dropna())
mi = {}
for r in need:
    p = f"{PROD}/runs/{r}/model_inputs.parquet"
    if os.path.exists(p):
        want = ["game_id", "team_id", "player_id", "p_play", "min_mu", "PTS_mu", "player_suppression", "p_play_base",
                "min_mu_base", "min_mu_s12_base", "cur_n_app", "role_l5_minutes_rank", "availability_status", "availability_received_at"]
        import pyarrow.parquet as pq
        have = set(pq.read_schema(p).names)
        x = pd.read_parquet(p, columns=[c for c in want if c in have])
        if "player_suppression" not in x: x["player_suppression"] = ""
        x["player_suppression"] = x["player_suppression"].fillna("")
        if "p_play_base" not in x: x["p_play_base"] = x["p_play"]
        if "min_mu_base" not in x: x["min_mu_base"] = x["min_mu"]
        if "min_mu_s12_base" not in x: x["min_mu_s12_base"] = x["min_mu"]
        for c in want:
            if c not in x: x[c] = np.nan
        mi[r] = x
print("player runs matched", len(mi), "of", len(need))

def team_terms(run, gid, tid):
    m = mi.get(run)
    if m is None: return np.nan, np.nan, 0
    x = m[(m["game_id"] == gid) & (m["team_id"] == tid)].drop_duplicates("player_id")
    cu = x["player_suppression"].fillna("") == "CONFIRMED_UNAVAILABLE"
    pres = x["player_suppression"].fillna("") == ""
    gross = -float((x.loc[cu, "p_play_base"].astype(float) * x.loc[cu, "PTS_mu"].astype(float)).sum())
    base = x.loc[pres, "min_mu_s12_base"].astype(float).replace(0, np.nan)
    gain = float((x.loc[pres, "p_play"] * x.loc[pres, "PTS_mu"] * (x.loc[pres, "min_mu"] / base - 1)).fillna(0).sum())
    mat = int((cu & (x["p_play_base"] >= 0.5) & (x["min_mu_base"] >= 10)).sum())
    return gross, gain, mat

for side in ("home", "away"):
    t = [team_terms(r, g, h) for r, g, h in zip(L["player_run_id"], L.index, L[f"{side}_team_id"])]
    L[f"gross_{side}"] = [a for a, _, _ in t]; L[f"gain_{side}"] = [b for _, b, _ in t]; L[f"mat_{side}"] = [c for _, _, c in t]
L["net_home"] = L["gross_home"] + L["gain_home"]; L["net_away"] = L["gross_away"] + L["gain_away"]
F = finals()
L = L.join(F, how="inner")
L["M"] = L["hp"] - L["ap"]; L["T"] = L["hp"] + L["ap"]
L["rM"] = L["M"] - L["model_margin"]; L["rT"] = L["T"] - L["model_total"]
print("settled games", len(L), "by model_version", L["model_version"].value_counts().to_dict())
print("check production field = gross (max abs diff):", float((L["availability_delta_home"] - L["gross_home"]).abs().max()),
      float((L["availability_delta_away"] - L["gross_away"]).abs().max()))
aff = (L["mat_home"] + L["mat_away"]) > 0
print("games with >=1 material confirmed-unavailable player at last pre-tip snapshot:", int(aff.sum()), "of", len(L),
      "| team-games:", int((L["mat_home"] > 0).sum() + (L["mat_away"] > 0).sum()))
print("gross delta per affected team: mean", float(pd.concat([L.loc[L.mat_home > 0, "gross_home"], L.loc[L.mat_away > 0, "gross_away"]]).mean()),
      "replacement gain mean", float(pd.concat([L.loc[L.mat_home > 0, "gain_home"], L.loc[L.mat_away > 0, "gain_away"]]).mean()))

def ols(y, x, cl):
    x = np.asarray(x, float); y = np.asarray(y, float)
    b = (x * y).sum() / (x * x).sum()
    e = y - b * x
    se = np.sqrt(((x * e) ** 2).sum()) / (x * x).sum()
    return round(b, 3), round(se, 3)

for lab, dm, dt in (("gross", L["gross_home"] - L["gross_away"], L["gross_home"] + L["gross_away"]),
                    ("net", L["net_home"] - L["net_away"], L["net_home"] + L["net_away"])):
    b, se = ols(L["rM"], dm, L.index); bt, set_ = ols(L["rT"], dt, L.index)
    print(f"{lab}: margin residual on delta diff: slope {b} (se {se}); total residual on delta sum: slope {bt} (se {set_}); "
          f"sd(diff) {float(dm.std()):.2f}, nonzero {int((dm.abs() > 0.05).sum())}")
    s = aff.to_numpy()
    if s.sum() >= 5:
        b, se = ols(L["rM"][s], dm[s], None); bt, set_ = ols(L["rT"][s], dt[s], None)
        print(f"   affected games only (n={int(s.sum())}): margin slope {b} (se {se}); total slope {bt} (se {set_})")
        print(f"   affected: mean rM {float(L['rM'][s].mean()):.2f} mean (net diff) {float(dm[s].mean()):.2f}; "
              f"MSE margin incumbent {float((L['rM'][s]**2).mean()):.1f} vs +1.0*net {float(((L['rM']-dm)[s]**2).mean()):.1f} "
              f"vs +0.3*gross {float(((L['rM']-0.3*(L['gross_home']-L['gross_away']))[s]**2).mean()):.1f}")

# traceable example: largest material absence
L["absmax"] = np.maximum(-L["gross_home"].fillna(0), -L["gross_away"].fillna(0))
ex = L[aff].sort_values("absmax", ascending=False).head(3)
for gid, r in ex.iterrows():
    side = "home" if -r["gross_home"] >= -r["gross_away"] else "away"
    tid = r[f"{side}_team_id"]
    m = mi[r["player_run_id"]]; x = m[(m["game_id"] == gid) & (m["team_id"] == tid)].drop_duplicates("player_id").copy()
    x["d_min"] = x["min_mu"] - x["min_mu_s12_base"]
    x["exp_min_change"] = np.where(x["player_suppression"] == "CONFIRMED_UNAVAILABLE", -x["p_play_base"] * x["min_mu_base"], x["p_play"] * x["d_min"])
    x["exp_pts_change"] = np.where(x["player_suppression"] == "CONFIRMED_UNAVAILABLE", -x["p_play_base"] * x["PTS_mu"],
                                   x["p_play"] * x["PTS_mu"] * (x["min_mu"] / x["min_mu_s12_base"].replace(0, np.nan) - 1))
    print("\nEXAMPLE", gid, "snapshot", r["snapshot_id"], "as_of", r["pa"], "side", side, tid, "home", r["home_team_id"], "away", r["away_team_id"])
    print(f"  ratings top_down H {r['top_down_home']:.2f} A {r['top_down_away']:.2f}; model margin {r['model_margin']:.2f} total {r['model_total']:.2f}; "
          f"final {r['hp']:.0f}-{r['ap']:.0f}")
    print(f"  gross {r[f'gross_{side}']:.2f} gain {r[f'gain_{side}']:.2f} net {r[f'net_{side}']:.2f}")
    cols = ["player_id", "player_suppression", "availability_status", "cur_n_app", "role_l5_minutes_rank", "p_play_base", "p_play",
            "min_mu_base", "min_mu_s12_base", "min_mu", "PTS_mu", "exp_min_change", "exp_pts_change"]
    print(x[x["exp_min_change"].abs() > 0.05][cols].sort_values("exp_min_change").round(2).to_string(index=False))

# ---------------------------------------------------------------- market reference (no outcome noise): does the same-time market move with the absence?
import sys as _s
_s.path.insert(0, "/var/lib/sports-models/cbb-originator/qa/s14-20261202/scripts")
os.environ.setdefault("MRD_B", "200")
import mrd_p0 as MP
cand, _ = MP.load_game_evals()
sp = cand[(cand["market_type"] == "SPREAD") & cand["fair_p"].notna()].copy()
sp["mkt_margin"] = -sp["point"].astype(float)
sp["near"] = (sp["fair_p"].astype(float) - 0.5).abs()
sp = sp[sp["near"] < 0.06]
mk = sp.groupby("game_id")["mkt_margin"].median()
tt = cand[(cand["market_type"] == "GAME_TOTAL") & cand["fair_p"].notna()].copy()
tt = tt[(tt["fair_p"].astype(float) - 0.5).abs() < 0.06]
mt = tt.groupby("game_id")["point"].median().astype(float)
L = L.join(mk.rename("mkt_margin")).join(mt.rename("mkt_total"))
H = L[L["mkt_margin"].notna()].copy()
H["gapM"] = H["mkt_margin"] - H["model_margin"]
H["gapT"] = H["mkt_total"] - H["model_total"]
for lab in ("gross", "net"):
    dm = H[f"{lab}_home"] - H[f"{lab}_away"]; dt = H[f"{lab}_home"] + H[f"{lab}_away"]
    b, se = ols(H["gapM"], dm, None); bt, set_ = ols(H["gapT"].fillna(0), dt, None)
    print(f"MARKET {lab}: (market - model) margin on delta diff slope {b} (se {se}); total gap on delta sum slope {bt} (se {set_}); n {len(H)}")
s = ((H["mat_home"] + H["mat_away"]) > 0)
print("affected with market:", int(s.sum()), "| margin MSE model", round(float((H.loc[s, 'rM'] ** 2).mean()), 1),
      "market", round(float(((H.loc[s, 'M'] - H.loc[s, 'mkt_margin']) ** 2).mean()), 1),
      "| unaffected model", round(float((H.loc[~s, 'rM'] ** 2).mean()), 1), "market", round(float(((H.loc[~s, 'M'] - H.loc[~s, 'mkt_margin']) ** 2).mean()), 1))
print(H.loc[s, ["gross_home", "gross_away", "gain_home", "gain_away", "model_margin", "mkt_margin", "M", "model_total", "mkt_total", "T"]].round(2).to_string())

# ---------------------------------------------------------------- R_RD era example (after 0f82c51 2026-12-02T01:07Z): who gains minutes
R = L[(L["pa"] >= pd.Timestamp("2026-12-02T01:07Z")) & ((L["mat_home"] + L["mat_away"]) > 0)]
print("\nR_RD-era affected games:", len(R))
for gid, r in R.sort_values("absmax", ascending=False).head(2).iterrows():
    side = "home" if -r["gross_home"] >= -r["gross_away"] else "away"
    tid = r[f"{side}_team_id"]
    m = mi[r["player_run_id"]]; x = m[(m["game_id"] == gid) & (m["team_id"] == tid)].drop_duplicates("player_id").copy()
    cu = x["player_suppression"] == "CONFIRMED_UNAVAILABLE"
    x["exp_min_change"] = np.where(cu, -x["p_play_base"] * x["min_mu_base"], x["p_play"] * (x["min_mu"] - x["min_mu_s12_base"]))
    x["exp_pts_change"] = np.where(cu, -x["p_play_base"] * x["PTS_mu"], x["p_play"] * x["PTS_mu"] * (x["min_mu"] / x["min_mu_s12_base"].replace(0, np.nan) - 1))
    fr = first.loc[gid]
    print(f"EXAMPLE_RRD {gid} side {side} first snapshot {fr['pa'] if 'pa' in fr else fr['prediction_as_of']} last {r['pa']}; "
          f"ratings H {r['top_down_home']:.2f} A {r['top_down_away']:.2f}; model margin {r['model_margin']:.2f} total {r['model_total']:.2f}; "
          f"market margin {r.get('mkt_margin')} total {r.get('mkt_total')}; final {r['hp']:.0f}-{r['ap']:.0f}")
    print(f"  gross {r[f'gross_{side}']:.2f} gain {r[f'gain_{side}']:.2f} net {r[f'net_{side}']:.2f}; production availability_delta {r[f'availability_delta_{side}']:.2f}")
    print(x[x["exp_min_change"].abs() > 0.05][["player_id", "player_suppression", "availability_status", "cur_n_app", "role_l5_minutes_rank",
          "p_play_base", "p_play", "min_mu_base", "min_mu_s12_base", "min_mu", "PTS_mu", "exp_min_change", "exp_pts_change"]].sort_values("exp_min_change").round(2).to_string(index=False))
