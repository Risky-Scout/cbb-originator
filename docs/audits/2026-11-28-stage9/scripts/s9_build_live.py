"""Stage 09 PROTECTED population: the exact incumbent scoring rows (model_inputs.parquet of the latest daily-model run
before tip, LAST_PREGAME) for 2026-27 games tipped <= 2026-11-27T20:40:23Z with a player box score, joined to source
starters / minutes / stats; causal history from box lines with historical_knowable_at < the run's prediction time.
CONFIRMED_UNAVAILABLE rows are kept with eligible = False (deterministic zero in every arm) and counted.

    s9_build_live.py RUNS_DIR INCREMENT_DUCKDB OUT_PARQUET
"""
import glob, os, sys
import duckdb, numpy as np, pandas as pd

runs, inc, out = sys.argv[1:4]
END = pd.Timestamp("2026-11-27T20:40:23Z")
c = duckdb.connect(inc, read_only=True)
g = c.execute("""select canonical_game_id game_id, scheduled_tip_utc tip, home_team_id, away_team_id, has_player_box_score hb
                 from flagship.games where season = 2027""").df()
g["tip"] = pd.to_datetime(g["tip"], utc=True)
box = c.execute("""select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, starter::INT starter,
                   minutes box_min, points y_PTS, reb y_REB, ast y_AST, three_pm y_FG3M, stl y_STL, blk y_BLK, tov y_TOV,
                   historical_knowable_at kat from flagship.player_game_outcomes where season = 2027""").df()
box["kat"] = pd.to_datetime(box["kat"], utc=True)
parts = []
for f in sorted(glob.glob(os.path.join(runs, "R2026*", "model_inputs.parquet"))):
    rid = f.split(os.sep)[-2]
    t = pd.to_datetime(rid[1:16], format="%Y%m%dT%H%M%S", utc=True)
    m = pd.read_parquet(f)
    m["run_id"], m["run_at"] = rid, t
    parts.append(m)
mi = pd.concat(parts, ignore_index=True).merge(g[["game_id", "tip", "hb"]], on="game_id")
mi = mi[(mi["run_at"] < mi["tip"]) & (mi["tip"] <= END) & mi["hb"].fillna(False)]
last = mi.groupby("game_id")["run_at"].transform("max")
d = mi[mi["run_at"] == last].copy()
d = d.drop_duplicates(["game_id", "player_id"], keep="last")
d = d.merge(box.drop(columns=["kat"]).drop_duplicates(["game_id", "team_id", "player_id"], keep="first"), on=["game_id", "team_id", "player_id"], how="left")
d["played"] = (d["box_min"].fillna(0) > 0).astype(int)
d["y_min"] = d["box_min"].where(d["played"] > 0)
d["starter"] = d["starter"].fillna(0).astype(int)
tm = box.groupby(["game_id", "team_id"])["box_min"].sum().rename("team_min").reset_index()
tm["ot"] = np.clip(np.round((tm["team_min"] / 5 - 40) / 5), 0, 6)
d = d.merge(tm.groupby("game_id")["ot"].max().rename("ot").reset_index(), on="game_id", how="left")
# causal history over the team's prior completed games (knowable before the run)
tg = pd.concat([g.rename(columns={t: "team_id"})[["game_id", "tip", "team_id"]] for t in ("home_team_id", "away_team_id")])
tg = tg[tg["game_id"].isin(set(box["game_id"]))]
kat_g = box.groupby("game_id")["kat"].max()
tg["kat"] = tg["game_id"].map(kat_g)
dup = box.duplicated(["game_id", "team_id", "player_id"], keep="first")
print("duplicate box lines (game, team, player):", int(dup.sum()))
bxd = {(r.game_id, r.team_id, r.player_id): (float(r.box_min or 0), bool(r.starter)) for r in box[~dup].itertuples(index=False)}
rows = []
for (gid, tid), r in d.groupby(["game_id", "team_id"]):
    run_at, tip = r["run_at"].iat[0], r["tip"].iat[0]
    prior = tg[(tg["team_id"] == tid) & (tg["tip"] < tip) & (tg["kat"] < run_at)].sort_values("tip")
    gids = prior["game_id"].tolist()
    for p in r["player_id"]:
        v = [bxd.get((gg, tid, p), (0.0, False)) for gg in gids]
        app = np.array([float(m > 0) for m, _ in v])
        st = np.array([float(s_ and m > 0) for m, s_ in v])
        mins = [m for m, _ in v if m > 0]
        n = len(gids)
        miss = 0
        for x in app[::-1]:
            if x > 0:
                break
            miss += 1
        rows.append({"game_id": gid, "team_id": tid, "player_id": p, "tgi": n,
                     "h_app_last": app[-1] if n else np.nan, "h_st_last": st[-1] if n else np.nan,
                     "h_app_l5": app[-5:].mean() if n else np.nan, "h_st_l5": st[-5:].mean() if n else np.nan,
                     "h_app_n": app.sum(), "h_st_n": st.sum(), "h_min_l3": np.mean(mins[-3:]) if mins else np.nan,
                     "h_miss_streak": float(miss)})
d = d.merge(pd.DataFrame(rows), on=["game_id", "team_id", "player_id"], how="left")
d["fold_id"] = "LIVE"
d["unavailable"] = d["player_suppression"].eq("CONFIRMED_UNAVAILABLE")
d["eligible"] = (np.isfinite(d[["p_play", "min_mu", "min_sigma"]].to_numpy(float)).all(axis=1) & ~d["unavailable"]
                 & (d["player_suppression"].fillna("") == "") & (d["p_play"] > 0))
print(len(d), d["game_id"].nunique(), int(d["eligible"].sum()), "unavailable", int(d["unavailable"].sum()),
      "unavailable_played", int((d["unavailable"] & (d["played"] > 0)).sum()), "played", int(d["played"].sum()))
ns = d[d.eligible].groupby(["game_id", "team_id"])["starter"].sum()
print("starters among eligible per team-game", ns.value_counts().to_dict())
d.to_parquet(out, index=False)
