"""Stage 09 dataset: incumbent OOS forecasts (annual refit, every pregame candidate) x source starter labels x box minutes,
plus causal history features computed from box lines of the team's strictly earlier games only (shift(1) on the team-game
grid). Timing rule only (historical): label DIAGNOSTIC_CAUSAL.

    s9_build.py OOS_PARQUET CANON_DUCKDB OUT_PARQUET
"""
import sys, duckdb, numpy as np, pandas as pd

oos, canon, out = sys.argv[1:4]
ST = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV"]
cols = (["fold_id", "forecast_season", "game_id", "team_id", "player_id", "prediction_cutoff_utc", "is_home",
         "cold_start_class", "role_l5_minutes_rank", "role_diagnostic", "p_play", "min_mu", "min_sigma",
         "participation_status", "y_min"] + [f"{s}_mu" for s in ST] + [f"{s}_phi" for s in ST] + [f"y_{s}" for s in ST])
d = pd.read_parquet(oos, columns=cols)
c = duckdb.connect(canon, read_only=True)
box = c.execute("""select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id,
                   starter::INT starter, minutes box_min from fact.player_games where season >= 2024""").df()
g = c.execute("""select canonical_game_id game_id, season, scheduled_tip_utc tip, overtime_count ot, home_team_id, away_team_id
                 from flagship.games where season >= 2024""").df()
d = d.merge(g[["game_id", "tip", "ot"]], on="game_id", how="left")
d = d.merge(box, on=["game_id", "team_id", "player_id"], how="left")
d["starter"] = d["starter"].fillna(0).astype(int)
tg = pd.concat([g.rename(columns={t: "team_id"})[["game_id", "season", "tip", "team_id"]] for t in ("home_team_id", "away_team_id")])
tg = tg[tg["game_id"].isin(set(box["game_id"]))].sort_values(["team_id", "season", "tip", "game_id"])
tg["tgi"] = tg.groupby(["team_id", "season"]).cumcount()
d = d.merge(tg[["game_id", "team_id", "tgi"]], on=["game_id", "team_id"], how="left")
# dense grid: every (player, team, season) seen as a candidate x every team game of that season
pts = d[["player_id", "team_id", "forecast_season"]].drop_duplicates().rename(columns={"forecast_season": "season"})
grid = pts.merge(tg[["team_id", "season", "tgi", "game_id"]], on=["team_id", "season"])
grid = grid.merge(box, on=["game_id", "team_id", "player_id"], how="left")
grid["app"] = (grid["box_min"].fillna(0) > 0).astype(float)
grid["st"] = grid["starter"].fillna(0).astype(float)
grid["mn"] = grid["box_min"].where(grid["app"] > 0)
grid = grid.sort_values(["player_id", "team_id", "season", "tgi"])
k = ["player_id", "team_id", "season"]
gb = grid.groupby(k, sort=False)
grid["h_app_last"] = gb["app"].shift(1)
grid["h_st_last"] = gb["st"].shift(1)
grid["h_app_l5"] = gb["app"].transform(lambda s: s.shift(1).rolling(5, min_periods=1).mean())
grid["h_st_l5"] = gb["st"].transform(lambda s: s.shift(1).rolling(5, min_periods=1).mean())
grid["h_app_n"] = gb["app"].transform(lambda s: s.shift(1).fillna(0).cumsum())
grid["h_st_n"] = gb["st"].transform(lambda s: s.shift(1).fillna(0).cumsum())
grid["h_min_l3"] = gb["mn"].transform(lambda s: s.shift(1).rolling(30, min_periods=1).apply(lambda v: np.nanmean(v[~np.isnan(v)][-3:]) if (~np.isnan(v)).any() else np.nan, raw=True))
# consecutive team games missed immediately before this game (0 if appeared last; counts from season start if never)
def streak(s):
    a = s.shift(1).fillna(1.0).to_numpy()   # season start: no missed games yet
    out, run = np.zeros(len(a)), 0
    for i, v in enumerate(a):
        run = 0 if v > 0 else run + 1
        out[i] = run
    return pd.Series(out, index=s.index)
grid["h_miss_streak"] = gb["app"].transform(streak)
grid.loc[grid["tgi"] == 0, ["h_app_last", "h_st_last", "h_app_l5", "h_st_l5"]] = np.nan
d = d.merge(grid[k + ["tgi", "h_app_last", "h_st_last", "h_app_l5", "h_st_l5", "h_app_n", "h_st_n", "h_min_l3", "h_miss_streak"]]
            .rename(columns={"season": "forecast_season"}), on=["player_id", "team_id", "forecast_season", "tgi"], how="left")
d["h_tg"] = d["tgi"]
d["eligible"] = (np.isfinite(d[["min_mu", "min_sigma"]]).all(axis=1) & d["participation_status"].isin(["PLAYED", "DNP_CONFIRMED"])
                 & d["tgi"].notna())
d["played"] = (d["participation_status"] == "PLAYED").astype(int)
print(d.groupby("fold_id").agg(rows=("eligible", "size"), elig=("eligible", "sum"), played=("played", "mean"),
                               st=("starter", "sum"), games=("game_id", "nunique")))
tm = d[d.eligible].groupby(["game_id", "team_id"]).agg(ns=("starter", "sum"), nc=("player_id", "size"))
print("starters among eligible candidates per team-game:", tm["ns"].value_counts().head(8).to_dict())
d.to_parquet(out, index=False)
