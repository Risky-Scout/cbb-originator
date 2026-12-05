#!/usr/bin/env python3
"""FT-0 turnover / carryover diagnostic under PROTOCOL_FT0.json (frozen at 69f75a1 before this script existed).
Inputs: ft_features.parquet (ft_features.py), g1_TP1P_walk/g1_TP1P parquet (F2024, F2025, R2027), ft_prod_2027.parquet +
ft_schedule_2027.parquet (P2027, ft_prod.py). Writes ft_diag.json to argv[2]."""
import json, os, sys
import numpy as np, pandas as pd
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../.."))
S, OUTD = sys.argv[1], sys.argv[2]
B = 2000
BLOCK = os.environ.get("FT_BLOCK", "week")   # registered: ISO week; "day" = unregistered sensitivity
rng = np.random.default_rng(20261205)
F = pd.read_parquet(f"{S}/ft_features.parquet")
F = F[F.RET.notna() & F.x0.notna()].copy()
F["x0c"] = F.x0 - F.groupby("season").x0.transform("mean")
F["T"] = 1 - F.RET.clip(0, 1)
F["z"] = F.x0c / 10 * F["T"]
FE = F.set_index(["team", "season"])

def attach(D, season_col="season"):
    for side in ("home", "away"):
        k = list(zip(D[side], D[season_col]))
        for c in ("z", "T", "RET", "x0c", "TVd"):
            D[f"{c}_{side[0]}"] = [FE[c].get(t, np.nan) for t in k]
    D["dz"] = D.z_h - D.z_a; D["dT"] = D.T_h - D.T_a
    return D

W = pd.read_parquet(f"{ROOT}/data/qa/large/game_20261125/g1_TP1P_walk.parquet")
X = pd.read_parquet(f"{ROOT}/data/qa/large/game_20261125/g1_TP1P.parquet")[["game_id", "close_spread"]]
W = W.merge(X, on="game_id", how="left")
W["pred"] = W.exp_home - W.exp_away; W["y"] = W.home_pts - W.away_pts; W["mkt"] = -W.close_spread
W["week"] = W.game_date_et.dt.strftime("%G-%V" if BLOCK == "week" else "%Y-%m-%d")
W = attach(W)
P = pd.read_parquet(f"{S}/ft_prod_2027.parquet")
Sc = pd.read_parquet(f"{S}/ft_schedule_2027.parquet")
Sc = Sc[Sc.home_points.notna() & (Sc.game_universe == "DI_VS_DI")]
Sc["d"] = pd.to_datetime(Sc.game_date_et).dt.normalize()
tg = pd.concat([Sc[["home_team_id", "d"]].rename(columns={"home_team_id": "t"}), Sc[["away_team_id", "d"]].rename(columns={"away_team_id": "t"})])
tgd = {t: np.sort(v.d.to_numpy()) for t, v in tg.groupby("t")}
P["d"] = pd.to_datetime(P.game_date_et).dt.normalize()
cnt = lambda t, d: int(np.searchsorted(tgd.get(t, np.array([], dtype="datetime64[ns]")), np.datetime64(d)))
P["ngp_h"] = [cnt(t, d) for t, d in zip(P.home_team_id, P.d)]; P["ngp_a"] = [cnt(t, d) for t, d in zip(P.away_team_id, P.d)]
P["ngp"] = np.minimum(P.ngp_h, P.ngp_a)
P = P.rename(columns={"home_team_id": "home", "away_team_id": "away"}); P["season"] = 2027
P["pred"] = P.model_margin; P["y"] = P.home_points - P.away_points; P["mkt"] = P.mkt_margin
P["week"] = P.d.dt.strftime("%G-%V" if BLOCK == "week" else "%Y-%m-%d")
P = attach(P)
P = P[P.y.notna()]
fallback = sorted(set(pd.read_parquet(f"{ROOT}/cbb_platform/game/params/ratings_prior_2027_tp1p.parquet").team_id) - set(F[F.season == 2027].team))

def ols(d, ycol="r", xcol="dz"):
    x = d[xcol].to_numpy(float); y = d[ycol].to_numpy(float)
    xc = x - x.mean()
    return float((xc * (y - y.mean())).sum() / (xc * xc).sum())

def boot(d, f):
    wk = d.week.to_numpy(); u, inv = np.unique(wk, return_inverse=True)
    idx = [np.flatnonzero(inv == i) for i in range(len(u))]
    v = []
    for _ in range(B):
        pick = rng.integers(0, len(u), len(u))
        v.append(f(d.iloc[np.concatenate([idx[i] for i in pick])]))
    return [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))]

def stats(d):
    r = d.y - d.pred
    return {"games": int(len(d)), "teams": int(pd.concat([d.home, d.away]).nunique()), "dates": int(d.game_date_et.nunique() if "game_date_et" in d else d.d.nunique()),
            "blocks": int(d.week.nunique()), "bias": round(float(r.mean()), 3), "mae": round(float(r.abs().mean()), 3), "rmse": round(float(np.sqrt((r ** 2).mean())), 3)}

def primary(d, tag, full=True):
    d = d.dropna(subset=["dz", "y", "pred"]).copy(); d["r"] = d.y - d.pred
    out = {"all_eligible": stats(d)}
    pp = d[d.ngp <= 7]
    b = ols(pp); sd = float(pp.dz.std())
    ci = boot(pp, ols)
    out["primary"] = {**stats(pp), "b": round(b, 3), "b_ci": [round(v, 3) for v in ci], "sd_dz": round(sd, 4),
                      "effect_pts_per_sd": round(b * sd, 3), "effect_ci": [round(v * sd, 3) for v in ci]}
    if full:
        teams = pd.concat([pp.home, pp.away]).unique()
        lt = [abs(ols(pp[(pp.home != t) & (pp.away != t)]) - b) for t in teams]
        lw = [abs(ols(pp[pp.week != w]) - b) for w in pp.week.unique()]
        out["primary"]["loo_team_max_abs_change"] = round(float(max(lt)), 3)
        out["primary"]["loo_week_max_abs_change"] = round(float(max(lw)), 3)
    bins = {"0-3": (0, 3), "4-7": (4, 7), "8-14": (8, 14), "15+": (15, 999)}
    out["by_games_before_tip"] = {}
    for k, (lo, hi) in bins.items():
        q = d[(d.ngp >= lo) & (d.ngp <= hi)]
        if len(q) < 40: out["by_games_before_tip"][k] = {"games": int(len(q))}; continue
        bk = ols(q); ck = boot(q, ols) if full else [np.nan, np.nan]
        out["by_games_before_tip"][k] = {**stats(q), "b": round(bk, 3), "b_ci": [round(v, 3) for v in ck], "effect_pts_per_sd": round(bk * float(q.dz.std()), 3)}
    # supporting
    sup = {}
    for lab, m in (("conference", d.conference_game.astype(bool)), ("nonconference", ~d.conference_game.astype(bool)),
                   ("neutral", d.neutral.astype(bool) if "neutral" in d else d.neutral_site.astype(bool)),
                   ("home_venue", ~(d.neutral.astype(bool) if "neutral" in d else d.neutral_site.astype(bool)))):
        q = pp[m.loc[pp.index]]
        if len(q) >= 40: sup[lab] = {**stats(q), "b": round(ols(q), 3)}
    for nm, col in (("dT_tercile", "dT"), ("dz_tercile", "dz")):
        qs = pd.qcut(pp[col], 3, labels=["low", "mid", "high"])
        sup[nm] = {str(k): {**stats(g), "mean_resid": round(float(g.r.mean()), 3), "mean_x": round(float(g[col].mean()), 3)} for k, g in pp.groupby(qs, observed=True)}
    tvd = (pp.TVd_h.fillna(0) - pp.TVd_a.fillna(0))
    sup["TVd_diff_tercile"] = {str(k): {**stats(g), "mean_resid": round(float(g.r.mean()), 3)} for k, g in pp.groupby(pd.qcut(tvd, 3, labels=["low", "mid", "high"], duplicates="drop"), observed=True)}
    # absolute-error contrast: high-turnover teams (team-level abs error, not directional)
    sup["abs_dT_tercile_rmse"] = {str(k): stats(g) for k, g in pp.groupby(pd.qcut(pp.dT.abs(), 3, labels=["low", "mid", "high"]), observed=True)}
    out["supporting_primary_pop"] = sup
    # market
    mm = d.dropna(subset=["mkt"])
    if len(mm) >= 40:
        mp = mm[mm.ngp <= 7]
        mp = mp.assign(gap=mp.mkt - mp.pred, dse=(mp.y - mp.pred) ** 2 - (mp.y - mp.mkt) ** 2)
        mall = mm.assign(dse=(mm.y - mm.pred) ** 2 - (mm.y - mm.mkt) ** 2)
        out["market"] = {"matched_games_all": int(len(mm)), "matched_primary": int(len(mp)),
                         "rmse_model_all": round(float(np.sqrt(((mm.y - mm.pred) ** 2).mean())), 3),
                         "rmse_market_all": round(float(np.sqrt(((mm.y - mm.mkt) ** 2).mean())), 3),
                         "dse_all": round(float(mall.dse.mean()), 3), "dse_all_ci": [round(v, 3) for v in boot(mall, lambda q: q.dse.mean())],
                         "gap_slope_on_dz_primary": round(ols(mp, "gap"), 3), "gap_slope_ci": [round(v, 3) for v in boot(mp, lambda q: ols(q, "gap"))],
                         "dse_primary": round(float(mp.dse.mean()), 3),
                         "dse_by_dz_tercile": {str(k): {"games": int(len(g)), "dse": round(float(g.dse.mean()), 2), "mean_gap": round(float(g.gap.mean()), 2)}
                                               for k, g in mp.groupby(pd.qcut(mp.dz, 3, labels=["low", "mid", "high"]), observed=True)},
                         "resid_slope_matched_primary": round(ols(mp.assign(r=mp.y - mp.pred)), 3)}
    return out

res = {"protocol": "PROTOCOL_FT0.json @69f75a1", "fallback_teams_2027": fallback}
res["coverage"] = {"F2024_games": int((W.season == 2024).sum()), "F2025_games": int((W.season == 2025).sum()), "R2027_games": int((W.season == 2027).sum()),
                   "F_missing_dz": W.groupby("season").dz.apply(lambda v: int(v.isna().sum())).to_dict(),
                   "P2027_settled": int(len(P)), "P2027_missing_dz": int(P.dz.isna().sum()),
                   "P2027_by_version": P.model_version.value_counts().to_dict()}
for s, tag in ((2024, "F2024"), (2025, "F2025"), (2027, "R2027")):
    res[tag] = primary(W[W.season == s].copy(), tag)
res["P2027_all"] = primary(P.copy(), "P2027", full=True)
res["P2027_TP1P_served"] = primary(P[P.model_version != "cbb-game-model-1.0.0"].copy(), "P2027tp", full=True)
res["P2027_pre_TP1P_1.0.0"] = primary(P[P.model_version == "cbb-game-model-1.0.0"].copy(), "P2027gc", full=False)
# current specification separately (0f82c51 live 2026-12-02 01:07Z; f6f0937 2026-12-03 21:46Z): forecasts made after 12-02 01:07Z
P["pa"] = pd.to_datetime(P.prediction_as_of, utc=True, format="mixed")
cur = P[P.pa >= pd.Timestamp("2026-12-02T01:07Z")]
cm = cur.dropna(subset=["mkt"]); cc = cur.dropna(subset=["close_margin"])
res["current_spec_margin"] = {"games": int(len(cur)), "rmse_model": round(float(np.sqrt(((cur.y - cur.pred) ** 2).mean())), 3),
    "market_matched": int(len(cm)), "rmse_model_matched": round(float(np.sqrt(((cm.y - cm.pred) ** 2).mean())), 3),
    "rmse_market_same_time": round(float(np.sqrt(((cm.y - cm.mkt) ** 2).mean())), 3),
    "close_matched": int(len(cc)), "rmse_model_close_matched": round(float(np.sqrt(((cc.y - cc.pred) ** 2).mean())), 3),
    "rmse_close": round(float(np.sqrt(((cc.y - cc.close_margin) ** 2).mean())), 3),
    "dse_same_time": round(float(((cm.y - cm.pred) ** 2 - (cm.y - cm.mkt) ** 2).mean()), 2),
    "dse_same_time_ci": [round(v, 2) for v in boot(cm.assign(dse=(cm.y - cm.pred) ** 2 - (cm.y - cm.mkt) ** 2), lambda q: q.dse.mean())] if len(cm) > 20 else None,
    "dates": sorted(cur.d.dt.strftime("%m-%d").unique().tolist())}
pv = {}
for v, g in P.groupby("model_version"):
    gm_ = g.dropna(subset=["mkt"]); gc_ = g.dropna(subset=["close_margin"])
    pv[v] = {"games": int(len(g)), "rmse_model": round(float(np.sqrt(((g.y - g.pred) ** 2).mean())), 3), "market_matched": int(len(gm_)),
             "rmse_model_matched": round(float(np.sqrt(((gm_.y - gm_.pred) ** 2).mean())), 3), "rmse_market": round(float(np.sqrt(((gm_.y - gm_.mkt) ** 2).mean())), 3),
             "close_matched": int(len(gc_)), "rmse_close": round(float(np.sqrt(((gc_.y - gc_.close_margin) ** 2).mean())), 3) if len(gc_) else None}
res["P2027_by_version_margin"] = pv
res["block"] = BLOCK
json.dump(res, open(f"{OUTD}/ft_diag{'' if BLOCK == 'week' else '_dayblock_sensitivity'}.json", "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
for k in ("F2024", "F2025", "R2027", "P2027_all", "P2027_TP1P_served"):
    p = res[k]["primary"]; print(k, "all", res[k]["all_eligible"], "\n  primary", p)
    print("  bins", {b: (v.get("games"), v.get("b"), v.get("b_ci"), v.get("effect_pts_per_sd"), v.get("rmse")) for b, v in res[k]["by_games_before_tip"].items()})
    if "market" in res[k]: print("  market", {kk: vv for kk, vv in res[k]["market"].items() if kk != "dse_by_dz_tercile"})
print("current", res["current_spec_margin"]); print("by version", res["P2027_by_version_margin"]); print("coverage", res["coverage"], "fallback", fallback)
