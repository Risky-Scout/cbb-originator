"""RESEARCH ONLY (CBB-GSP-20261130): one games frame 2014..2027 + closing lines, shared by every challenger.

games.parquet: ratings.games_frame columns + per-side four-factor box (fgm, fga, 3pm, ftm, fta, orb, drb, tov) and
point-in-time rest (days since the team's previous scheduled game of ANY universe, known from the schedule).
2014..2026 from the lockbox canonical DB; 2027 from the mirrored CURRENT production state (read-only copy).
lines.parquet: CBBD closing lines (2024, 2025, 2027; Draft Kings preferred) keyed by canonical game id.
"""
import glob
import sys
from pathlib import Path
import json
import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import duckdb
import numpy as np
import pandas as pd

from cbb_platform import config as C
from cbb_platform.game import ratings as GR

OUT = Path(os.environ.get("GSP_OUT", "work"))
LOCK = C.PROJECT_ROOT / "data/lockbox_2025_26/canonical/cbb.duckdb"
L25 = Path(os.environ.get("GSP_LINES", str(C.PROJECT_ROOT / "data/qa/large/game_20261125")))
BOX = ["fgm", "fga", "three_pm", "ftm", "fta", "orb", "drb", "tov_total"]


def frame(con, games_tbl, where, sched_sql):
    hb = ", ".join(f"h.{c} h_{c}" for c in BOX)
    ab = ", ".join(f"a.{c} a_{c}" for c in BOX)
    df = con.execute(f"""
        select g.canonical_game_id game_id, g.season, g.game_date_et, g.scheduled_tip_utc tip_utc,
               g.home_team_id home, g.away_team_id away, coalesce(g.neutral_site, false) neutral, g.conference_game,
               g.home_points home_pts, g.away_points away_pts, coalesce(h.overtime_count, 0) ot,
               g.home_conference_id home_conf, g.away_conference_id away_conf,
               h.fga hfga, h.orb horb, h.tov_total htov, h.fta hfta, a.fga afga, a.orb aorb, a.tov_total atov, a.fta afta,
               {hb}, {ab}, greatest(h.historical_knowable_at, a.historical_knowable_at) knowable_at
        from {games_tbl} g
        join flagship.team_game_outcomes h on h.canonical_game_id = g.canonical_game_id and h.canonical_team_id = g.home_team_id
        join flagship.team_game_outcomes a on a.canonical_game_id = g.canonical_game_id and a.canonical_team_id = g.away_team_id
        where g.game_universe = 'DI_VS_DI' and g.home_points is not null and g.away_points is not null {where}
        order by g.scheduled_tip_utc, g.canonical_game_id""").df()
    sched = con.execute(sched_sql).df()
    return GR.frame_from_box(df), sched


def rest(g, sched):
    """Days since each team's previous scheduled game (any universe), from the schedule (known in advance)."""
    s = sched.dropna(subset=["d"]).copy()
    s["d"] = pd.to_datetime(s["d"])
    long = pd.concat([s[["gid", "d", "home"]].rename(columns={"home": "team"}),
                      s[["gid", "d", "away"]].rename(columns={"away": "team"})]).drop_duplicates(["gid", "team"])
    long = long.sort_values(["team", "d", "gid"])
    long["prev"] = long.groupby("team")["d"].shift()
    long["rest"] = (long["d"] - long["prev"]).dt.days
    r = long.set_index(["gid", "team"])["rest"]
    g["rest_h"] = [r.get((a, b), np.nan) for a, b in zip(g["game_id"], g["home"])]
    g["rest_a"] = [r.get((a, b), np.nan) for a, b in zip(g["game_id"], g["away"])]
    return g


def lines(season, idmap):
    raw = json.load(open(L25 / f"lines_{season}.json"))
    out = []
    for g in raw:
        ls = sorted(g.get("lines") or [], key=lambda l: l.get("provider") != "Draft Kings")
        if not ls:
            continue
        sp = next((l for l in ls if l.get("spread") is not None), {})
        tt = next((l for l in ls if l.get("overUnder") is not None), {})
        ml = next((l for l in ls if l.get("homeMoneyline") and l.get("awayMoneyline")), {})
        out.append({"cbbd": str(g["gameId"]), "spread": sp.get("spread"), "total": tt.get("overUnder"),
                    "hml": ml.get("homeMoneyline"), "aml": ml.get("awayMoneyline"), "provider": sp.get("provider")})
    df = pd.DataFrame(out)
    df["game_id"] = df.cbbd.map(idmap)
    return df.dropna(subset=["game_id"])


if __name__ == "__main__":
    # S12 reconstruction of the pruned GSP frame (identical SQL / rest / lines logic to GSP gsp_frame.py):
    #   hist (Mac, lockbox read-only): seasons 2014-2026 + CBBD close 2024/2025  -> games_hist.parquet, lines_hist.parquet
    #   live (Droplet, production CURRENT increment read-only): season 2027 + close 2027 -> games_2027.parquet, lines_2027.parquet
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "hist":
        con = duckdb.connect(str(LOCK), read_only=True)
        con.execute("SET threads=1")
        h, sh = frame(con, "flagship.played_games", "and g.season between 2014 and 2026",
                      "select canonical_game_id gid, game_date_et d, home_team_id home, away_team_id away from core.games where season between 2013 and 2026")
        idm = dict(con.execute("select provider_game_key, canonical_game_id from metadata.game_id_map where provider='CBBD'").fetchall())
        con.close()
        g = rest(h, sh)
        g.to_parquet(OUT / "games_hist.parquet")
        LN = pd.concat([lines(2024, idm), lines(2025, idm)], ignore_index=True).drop_duplicates("game_id")
        LN.to_parquet(OUT / "lines_hist.parquet")
        print(g.groupby("season").size().to_dict(), "lines", len(LN))
    else:
        inc = sys.argv[2]
        c2 = duckdb.connect(inc, read_only=True)
        c2.execute("SET TimeZone = 'UTC'")
        l, sl = frame(c2, "flagship.games", "and g.season = 2027",
                      "select canonical_game_id gid, game_date_et d, home_team_id home, away_team_id away from flagship.games where season = 2027")
        idm27 = {str(k).removeprefix("id="): v for k, v in
                 c2.execute("select source_record_key, canonical_game_id from flagship.games where season = 2027").fetchall()}
        c2.close()
        g = rest(l, sl)
        g.to_parquet(OUT / "games_2027.parquet")
        lines(2027, idm27).drop_duplicates("game_id").to_parquet(OUT / "lines_2027.parquet")
        print("2027", len(g))
