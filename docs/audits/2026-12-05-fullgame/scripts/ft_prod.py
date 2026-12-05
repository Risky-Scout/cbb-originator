#!/usr/bin/env python3
"""FT-0 production extract (read-only; writes only $FT_OUT). One canonical pre-tip production forecast per 2026-27 game:
the last ops/forecasts/*/*/game_pmfs.parquet row with prediction_as_of <= cutoff_utc (the frozen decision cutoff).
Joins: finals + conference flag + D-I schedule (flagship.games), same-time no-vig main spread / total from the frozen
GAME_CANDIDATE_OFFERS (|fair_p - 0.5| < 0.06, median line), closing main lines (production GQ.closing rule, mrd_p0.closing_quotes).
Also writes the per-team schedule (game day, team) for games-before-tip counts."""
import glob, json, os, sys
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, "/var/lib/sports-models/cbb-originator/qa/s14-20261202/scripts")
os.environ.setdefault("MRD_B", "200")
import mrd_p0 as MP
OUT = os.environ["FT_OUT"]
PROD = MP.PROD; OPS = MP.OPS
COLS = ["game_id", "snapshot_id", "prediction_as_of", "cutoff_utc", "scheduled_tip_utc", "home_team_id", "away_team_id",
        "neutral_site", "top_down_home", "top_down_away", "model_margin", "model_total", "model_version"]
rows = []
for f in sorted(glob.glob(OPS + "/forecasts/*/*/game_pmfs.parquet")):
    import pyarrow.parquet as pq
    have = set(pq.read_schema(f).names)
    g = pd.read_parquet(f, columns=[c for c in COLS if c in have]); g["snap_file"] = f.split("/forecasts/")[1]
    rows.append(g)
G = pd.concat(rows, ignore_index=True)
G["pa"] = pd.to_datetime(G["prediction_as_of"], utc=True, format="mixed"); G["co"] = pd.to_datetime(G["cutoff_utc"], utc=True, format="mixed")
n_all = G["game_id"].nunique()
G = G[G["pa"] <= G["co"]].sort_values("pa")
L = G.groupby("game_id").tail(1).set_index("game_id")
st = json.load(open(PROD + "/state/CURRENT.json"))
db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
if not os.path.isabs(db): db = os.path.join(PROD, "state", db)
c = duckdb.connect(db, read_only=True)
S = c.execute("select canonical_game_id game_id, season, game_date_et, scheduled_tip_utc tip, neutral_site, conference_game, home_team_id, away_team_id, "
              "home_points, away_points, game_universe from flagship.games where season = 2027").df()
c.close()
S.to_parquet(f"{OUT}/ft_schedule_2027.parquet", index=False)
L = L.drop(columns=["home_team_id", "away_team_id", "neutral_site"], errors="ignore").join(
    S.set_index("game_id")[["game_date_et", "tip", "neutral_site", "conference_game", "home_team_id", "away_team_id", "home_points", "away_points", "game_universe"]], how="left")
cand, _ = MP.load_game_evals()
def mainline(mt, flip):
    x = cand[(cand["market_type"] == mt) & cand["fair_p"].notna()].copy()
    x = x[(x["fair_p"].astype(float) - 0.5).abs() < 0.06]
    v = x.groupby("game_id")["point"].median().astype(float)
    return -v if flip else v
L = L.join(mainline("SPREAD", True).rename("mkt_margin")).join(mainline("GAME_TOTAL", False).rename("mkt_total"))
tips = {g: t for g, t in zip(L.index, L["scheduled_tip_utc"].fillna(L["tip"].astype(str)))}
days = sorted({p.split("/")[-2] for p in glob.glob(OPS + "/game_quotes/*/")})
cl = MP.closing_quotes(days, tips)
if len(cl):
    for mt, flip, nm in (("SPREAD", True, "close_margin"), ("GAME_TOTAL", False, "close_total")):
        x = cl[(cl["market_type"] == mt) & ((cl["close_fair_p"] - 0.5).abs() < 0.06)]
        v = x.groupby("game_id")["point"].median().astype(float)
        L = L.join((-v if flip else v).rename(nm))
L = L.reset_index()
L.drop(columns=["pa", "co"]).to_parquet(f"{OUT}/ft_prod_2027.parquet", index=False)
print(json.dumps({"games_with_any_snapshot": int(n_all), "games_with_pre_cutoff_snapshot": int(len(L)),
                  "settled": int(L["home_points"].notna().sum()), "with_same_time_market": int(L["mkt_margin"].notna().sum()),
                  "with_close": int(L.get("close_margin", pd.Series(dtype=float)).notna().sum()),
                  "by_version": L["model_version"].value_counts().to_dict(), "schedule_games_2027": int(len(S)),
                  "schedule_settled": int(S["home_points"].notna().sum()), "universe": S["game_universe"].value_counts().to_dict(),
                  "first_snapshot": str(G["pa"].min()), "last": str(G["pa"].max())}, default=str))
