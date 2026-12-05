#!/usr/bin/env python3
"""FT-0 (2026-12-05) team continuity table -- NO OUTCOMES OF EVALUATED GAMES ARE READ.
Rebuilds the TP1 feature panel (docs/audits/2026-11-26-rootcause/scripts/r9_team_prior.py::features, Starter Pack value term)
because the original intermediate (data/qa/large/rootcause_20261126/tp1p_priors.parquet, team_finals.parquet) was pruned.
Differences from r9 (recorded as coverage findings, not silently substituted):
  * 2027 roster = CBBD teams/roster pull 2026-11-08T22:37Z (production evidence cache; the 11-12 pull used by the sealed prior
    no longer exists). 2027 recruit class = production recruiting_players pull 2026-12-02 (explanatory only).
  * value term = Starter Pack PORPAG (TP1); production TP1P used the CBBD API term (r12 equivalence E2 sign agreement >= 0.95).
Season-final strengths (team_finals, r3 logic) are the s-1 prior-side input x0 and the s-side LABEL y (y is not used here).
Outputs (scratch): ft_team_finals.parquet, ft_features.parquet; prints coverage only."""
import gzip, glob, json, os, sys
import duckdb, numpy as np, pandas as pd
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../.."))
sys.path.insert(0, ROOT)
from cbb_platform.game import params as GP, ratings as GR
from cbb_platform.game.research import backtest as BT
import importlib.util
spec = importlib.util.spec_from_file_location("r9", os.path.join(ROOT, "docs/audits/2026-11-26-rootcause/scripts/r9_team_prior.py"))
R9 = importlib.util.module_from_spec(spec); spec.loader.exec_module(R9)
OUT = sys.argv[1]
ROS27, REC27 = sys.argv[2], sys.argv[3]
LOCK = R9.LOCK

gm = GP.game_model()
rp = GR.RatingParams(**{k: gm["ratings"][k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry", "lam_league", "carry_level", "carry_pace")})
fp = f"{OUT}/ft_team_finals.parquet"
if not os.path.exists(fp):
    con = duckdb.connect(LOCK, read_only=True); hist = GR.games_frame(con, (2013, 2026)); con.close()
    pri, rows = None, []
    for s in range(gm["ratings"]["prior_chain_first_season"], 2027):
        fin = BT.season_final(hist, s, pri, rp)
        n = pd.concat([hist.loc[hist.season == s, "home"], hist.loc[hist.season == s, "away"]]).value_counts()
        rows.append(pd.DataFrame({"team": fin.teams, "season": s, "strength": fin.off - fin.dfn, "n_games": [int(n.get(t, 0)) for t in fin.teams]}))
        pri = fin.prior_for(rp.rho_carry, rp.carry_level, rp.carry_pace)
    pd.concat(rows, ignore_index=True).to_parquet(fp, index=False)
fin = pd.read_parquet(fp)
STR = {(t, s): v for t, s, v in zip(fin.team, fin.season, fin.strength)}

c = duckdb.connect(LOCK, read_only=True)
pmap = dict(c.execute("select provider_player_key, canonical_player_id from metadata.player_id_map where provider='CBBD'").fetchall())
tmap = dict(c.execute("select provider_team_key, canonical_team_id from metadata.team_id_map where provider='CBBD'").fetchall())
ros = c.execute("select distinct canonical_player_id p, canonical_team_id t, season from core.rosters where season between 2014 and 2026").df()
rc = c.execute("select committed_source_team_id st, recruit_year y, coalesce(rating, 0) rating from core.recruits where committed_source_team_id is not null").df()
c.close()
b = json.load(gzip.open(ROS27))
r27 = pd.DataFrame([{"p": pmap.get(str(p["id"])), "t": tmap.get(str(t["teamId"])), "season": 2027} for t in b for p in t["players"]])
unmapped27 = {"players": int(r27.p.isna().sum()), "rows": int(len(r27)), "teams_unmapped": int(r27.t.isna().sum())}
ros = pd.concat([ros, r27.dropna(subset=["t"])], ignore_index=True)
rec = json.load(gzip.open(REC27))
rc = pd.concat([rc, pd.DataFrame([{"st": (x.get("committedTo") or {}).get("id"), "y": 2026, "rating": x.get("rating") or 0} for x in rec])])
rc["t"] = rc.st.map(lambda v: tmap.get(str(int(v))) if pd.notna(v) else None)
RC = rc.dropna(subset=["t"]).groupby(["t", "y"]).rating.sum()
ps = {}
for y in range(2014, 2027):
    d = R9.load_pss(y, "pack").sort_values("minutes", ascending=False).drop_duplicates("athleteId")
    d["p"] = d.athleteId.astype(str).map(pmap); d["t"] = d.teamId.astype(str).map(tmap)
    d["v"] = d.PORPAG.fillna(0) * d.games.fillna(0) / 30.0
    ps[y] = d.dropna(subset=["p", "t"])
rows = []
for s in range(2015, 2028):
    prev = ps[s - 1]; tmin = prev.groupby("t").minutes.sum()
    R = ros[ros.season == s].dropna(subset=["p"]).merge(prev[["p", "t", "minutes", "v"]].rename(columns={"t": "t_prev"}), on="p", how="left")
    R["ret"] = R.t == R.t_prev; R["trn"] = R.t_prev.notna() & ~R.ret
    R["dstr"] = [np.clip(STR.get((a, s - 1), 0.0) - STR.get((b2, s - 1), 0.0), -25, 25) / 10 if isinstance(b2, str) else 0.0 for a, b2 in zip(R.t, R.t_prev)]
    onr = set(zip(R.p, R.t))
    lost = prev[[(p, t) not in onr for p, t in zip(prev.p, prev.t)]].groupby("t").v.sum()
    g = R.groupby("t").apply(lambda q: pd.Series({"RETmin": q.loc[q.ret, "minutes"].sum(), "RV": q.loc[q.ret, "v"].sum(), "TV": q.loc[q.trn, "v"].sum(),
        "TVd": (q.loc[q.trn, "v"] * q.loc[q.trn, "dstr"]).sum(), "TRNmin": q.loc[q.trn, "minutes"].sum(), "n_roster": len(q)}), include_groups=False).reset_index()
    g["season"] = s
    g["prev_team_min"] = g.t.map(tmin)
    g["RET"] = g.RETmin / g.prev_team_min.replace(0, np.nan)
    g["LV"] = g.t.map(lost).fillna(0)
    g["RC"] = [RC.get((t, s - 1), 0.0) for t in g.t]
    g["x0"] = [STR.get((t, s - 1), np.nan) for t in g.t]
    g["x0ret"] = g.x0.fillna(0) * (g.RET.fillna(0.5) - 0.5)
    rows.append(g)
F = pd.concat(rows, ignore_index=True).rename(columns={"t": "team"})
# TP1 refit (pack), same estimator as r9.fit_predict; needs y = season-s final strength as TRAINING label of earlier seasons only
F["y"] = [STR.get((t, s), np.nan) for t, s in zip(F.team, F.season)]
Fz = F.copy(); Fz["x0"] = Fz.x0.fillna(0.0)
P = R9.fit_predict(Fz).drop(columns=["beta"])
F = F.merge(P[["team", "season", "tp1"]], on=["team", "season"], how="left").drop(columns=["y"])
F.to_parquet(f"{OUT}/ft_features.parquet", index=False)
print(json.dumps({"unmapped_2027_roster": unmapped27, "teams_by_season": F.groupby("season").size().to_dict(),
                  "RET_missing_by_season": F.groupby("season").RET.apply(lambda v: int(v.isna().sum())).to_dict(),
                  "x0_missing_by_season": F.groupby("season").x0.apply(lambda v: int(v.isna().sum())).to_dict()}, default=int))
