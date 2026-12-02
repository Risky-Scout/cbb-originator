"""S14 P5 compact extract from the Mac lockbox (read-only; PROTOCOL_S14_P5.json). One player-game table leaves the Mac.

    s14_extract.py  -> OUT/p5_pg.parquet : per player-game 2022-2025: ids, season, tip, knowable_at, minutes, points,
                                           three_pm, ftm, a_/m_ per zone (RIM, SHORT2, MID2, CORNER3, ABOVE3)
"""
import os
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[4]
LOCK = ROOT / "data/lockbox_2025_26/canonical/cbb.duckdb"
OUT = Path(os.environ.get("S14_OUT", ROOT / "data/qa/s14")); OUT.mkdir(parents=True, exist_ok=True)
ZONES = ("RIM", "SHORT2", "MID2", "CORNER3", "ABOVE3")

ZONE_SQL = """case
  when shot_range = 'rim' then 'RIM'
  when shot_range = 'jumper' and location_x is not null and location_y is not null
       and sqrt(power(least(location_x, 940 - location_x) - 52.5, 2) + power(location_y - 250, 2)) / 10 < 10 then 'SHORT2'
  when shot_range = 'jumper' then 'MID2'
  when shot_range = 'three_pointer' and least(location_x, 940 - location_x) <= 140 and abs(location_y - 250) >= 200 then 'CORNER3'
  when shot_range = 'three_pointer' then 'ABOVE3' end"""


def main():
    c = duckdb.connect(str(LOCK), read_only=True)
    c.execute("set threads=1; set memory_limit='1000MB'; set preserve_insertion_order=false")
    (OUT / "duck_tmp").mkdir(exist_ok=True); c.execute(f"set temp_directory='{OUT / 'duck_tmp'}'")
    piv = ", ".join(f"sum(case when z = '{z}' then 1 else 0 end)::int a_{z}, sum(case when z = '{z}' and made then 1 else 0 end)::int m_{z}"
                    for z in ZONES)
    d = c.execute(f"""
        with s as (
          select canonical_game_id g, canonical_team_id t, shooter_player_id p, made, {ZONE_SQL} z
          from fact.shots
          where season between 2022 and 2025 and shot_range in ('rim', 'jumper', 'three_pointer') and shooter_player_id is not null),
        z as (select g, t, p, {piv} from s group by 1, 2, 3)
        select pg.canonical_game_id game_id, pg.canonical_team_id team_id, pg.canonical_player_id player_id, pg.season,
               gm.scheduled_tip_utc tip, pg.historical_knowable_at knowable_at,
               coalesce(pg.minutes, 0)::float as mins, coalesce(pg.points, 0)::int as points,
               coalesce(pg.three_pm, 0)::int as three_pm, coalesce(pg.ftm, 0)::int as ftm,
               {", ".join(f"coalesce(z.a_{q}, 0)::int a_{q}, coalesce(z.m_{q}, 0)::int m_{q}" for q in ZONES)}
        from fact.player_games pg
        join flagship.games gm on gm.canonical_game_id = pg.canonical_game_id
        left join z on z.g = pg.canonical_game_id and z.t = pg.canonical_team_id and z.p = pg.canonical_player_id
        where pg.season between 2022 and 2025 and pg.canonical_player_id is not null""").df().rename(columns={"mins": "minutes"})
    d.to_parquet(OUT / "p5_pg.parquet", index=False)
    fga = d[[f"a_{q}" for q in ZONES]].sum(1)
    print("p5_pg", len(d), d.groupby("season").size().to_dict(), "fga", int(fga.sum()),
          "3pm box vs zones", int(d.three_pm.sum()), int(d.m_CORNER3.sum() + d.m_ABOVE3.sum()))


if __name__ == "__main__":
    main()
