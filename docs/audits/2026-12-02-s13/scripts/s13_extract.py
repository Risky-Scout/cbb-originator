"""S13 compact extractions from the Mac lockbox (read-only; PROTOCOL_S13.json). Only aggregated tables leave the Mac.

    s13_extract.py shots   -> OUT/t3_shots.parquet   team-game x shot_range (rim/jumper/three_pointer) attempts/makes/points, 2021-2025
    s13_extract.py stints  -> OUT/t2r_stints.parquet  maximal identical 10-player runs (VALID_5V5), 2024-2025
    s13_extract.py box     -> OUT/t5_box_hist.parquet player-game GS offensive / defensive components, 2021-2023
"""
import os
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[4]
LOCK = ROOT / "data/lockbox_2025_26/canonical/cbb.duckdb"
OUT = Path(os.environ.get("S13_OUT", ROOT / "data/qa/s13")); OUT.mkdir(parents=True, exist_ok=True)

GS_OFF = ("coalesce(points,0) + 0.4*coalesce(fgm,0) - 0.7*coalesce(fga,0) - 0.4*(coalesce(fta,0)-coalesce(ftm,0)) "
          "+ 0.7*coalesce(orb,0) + 0.7*coalesce(ast,0) - coalesce(tov,0)")
GS_DEF = "0.3*coalesce(drb,0) + coalesce(stl,0) + 0.7*coalesce(blk,0) - 0.4*coalesce(pf,0)"


def con():
    c = duckdb.connect(str(LOCK), read_only=True)
    c.execute("set threads=1; set memory_limit='1500MB'; set preserve_insertion_order=false")
    (OUT / "duck_tmp").mkdir(exist_ok=True); c.execute(f"set temp_directory='{OUT / 'duck_tmp'}'")
    return c


def shots():
    c = con()
    d = c.execute("""
        select canonical_game_id game_id, canonical_team_id team_id, season, shot_range,
               count(*)::int att, sum(made::int)::int mk,
               sum(case when made then (case when shot_range='three_pointer' then 3 else 2 end) else 0 end)::int pts
        from fact.shots
        where season between 2021 and 2025 and shot_range in ('rim','jumper','three_pointer') and canonical_team_id is not null
        group by all""").df()
    d.to_parquet(OUT / "t3_shots.parquet", index=False)
    print("t3_shots", len(d), d.groupby("season").game_id.nunique().to_dict())


def stints(chunk=600):
    import pandas as pd
    c = con()
    gids = [r[0] for r in c.execute("select distinct canonical_game_id from fact.plays where season in (2024, 2025) "
                                    "and on_floor_quality = 'VALID_5V5' order by 1").fetchall()]
    parts = []
    for k in range(0, len(gids), chunk):
        c.execute("create or replace temp table ch as select unnest(?::varchar[]) g", [gids[k:k + chunk]])
        c.execute("""
            create or replace temp table pl as
            select canonical_game_id g, season, play_sequence sq, source_play_id pid, period, seconds_remaining sr,
                   home_score hs, away_score aws
            from fact.plays where canonical_game_id in (select g from ch) and on_floor_quality = 'VALID_5V5'""")
        c.execute("""
            create or replace temp table fl as
            select canonical_game_id g, source_play_id pid,
                   list_sort(list(canonical_player_id) filter (where side='HOME')) h5,
                   list_sort(list(canonical_player_id) filter (where side='AWAY')) a5
            from fact.play_on_floor where canonical_game_id in (select g from ch)
            group by 1, 2""")
        d = c.execute("""
            with p as (
              select pl.*, fl.h5, fl.a5,
                     case when period <= 2 then (period-1)*1200 + (1200-sr) else 2400 + (period-3)*300 + (300-sr) end el
              from pl join fl using (g, pid)
              where len(fl.h5) = 5 and len(fl.a5) = 5),
            q as (
              select *, lag(h5) over w ph5, lag(a5) over w pa5, lag(el) over w pel, lag(hs) over w phs, lag(aws) over w pas
              from p window w as (partition by g order by sq)),
            r as (
              select *, sum(case when ph5 is distinct from h5 or pa5 is distinct from a5 then 1 else 0 end)
                        over (partition by g order by sq) sid
              from q)
            select g game_id, season, sid stint, any_value(h5) h5, any_value(a5) a5,
                   greatest(sum(coalesce(el - pel, 0)), 0)::double as seconds,
                   sum(coalesce(hs - phs, 0))::int as home_pts, sum(coalesce(aws - pas, 0))::int as away_pts
            from r group by 1, 2, 3""").df()
        parts.append(d[d.seconds > 0])
        print("chunk", k // chunk, len(parts[-1]), flush=True)
    d = pd.concat(parts, ignore_index=True)
    d.to_parquet(OUT / "t2r_stints.parquet", index=False)
    print("t2r_stints", len(d), d.groupby("season").game_id.nunique().to_dict(), "sec/game", round(d.groupby("game_id").seconds.sum().median(), 1))


def box():
    c = con()
    d = c.execute(f"""
        select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, season,
               coalesce(minutes,0)::float as mins, ({GS_OFF})::float as gs_off, ({GS_DEF})::float as gs_def
        from fact.player_games where season between 2021 and 2023 and canonical_player_id is not null""").df().rename(columns={"mins": "minutes"})
    d.to_parquet(OUT / "t5_box_hist.parquet", index=False)
    print("t5_box_hist", len(d), d.groupby("season").size().to_dict())


if __name__ == "__main__":
    {"shots": shots, "stints": stints, "box": box}[sys.argv[1]]()
