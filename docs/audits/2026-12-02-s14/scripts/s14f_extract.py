"""S14-FINAL WU5-C compact read-only lockbox extract (PROTOCOL_S14F_PLAYER.json; owner authorization 2026-12-02).

    s14f_extract.py hist                 -> OUT/f5_box_2023_2026.parquet: per player-game box (minutes, points, fga, 3pa,
                                            3pm, fta, ftm) + tip / knowable_at, seasons 2023-2026, and range attempts / makes
                                            (RIM, JUMPER, THREE) from fact.shots for 2023-2025
    s14f_extract.py map2026 ACQ.parquet  -> OUT/f5_shots_2026.parquet: acquired CBBD summaries mapped to canonical ids
                                            + OUT/f5_coverage_2026.json
Read-only connection, threads 1, memory 800 MB. The frozen database is never written.
"""
import json
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
LOCK = ROOT / "data/lockbox_2025_26/canonical/cbb.duckdb"
OUT = Path(os.environ.get("S14_OUT", ROOT / "data/qa/s14f")); OUT.mkdir(parents=True, exist_ok=True)
R = ("RIM", "JUMPER", "THREE")


def con():
    c = duckdb.connect(str(LOCK), read_only=True)
    c.execute("set threads=1; set memory_limit='800MB'; set preserve_insertion_order=false")
    return c


def hist():
    c = con()
    piv = ", ".join(f"sum(case when rg = '{r}' then 1 else 0 end)::int a_{r}, sum(case when rg = '{r}' and made then 1 else 0 end)::int m_{r}" for r in R)
    q = f"""
    with s as (select canonical_game_id, shooter_player_id player_id,
                 case shot_range when 'rim' then 'RIM' when 'jumper' then 'JUMPER' when 'three_pointer' then 'THREE' end rg, made
               from fact.shots where season between 2023 and 2025 and shot_range in ('rim', 'jumper', 'three_pointer') and shooter_player_id is not null),
         a as (select canonical_game_id, player_id, {piv} from s group by 1, 2)
    select p.canonical_game_id game_id, p.canonical_team_id team_id, p.canonical_player_id player_id, p.season,
           g.scheduled_tip_utc tip, p.historical_knowable_at knowable_at, p.minutes, p.points, p.fga, p.three_pa, p.three_pm, p.fta, p.ftm,
           {", ".join(f"a.a_{r}, a.m_{r}" for r in R)}
    from fact.player_games p join core.games g using (canonical_game_id)
    left join a on a.canonical_game_id = p.canonical_game_id and a.player_id = p.canonical_player_id
    where p.season between 2023 and 2026 and g.game_universe = 'DI_VS_DI' and p.canonical_player_id is not null"""
    d = c.execute(q).df()
    d.to_parquet(OUT / "f5_box_2023_2026.parquet", index=False)
    print(d.groupby("season").agg(rows=("player_id", "size"), with_ranges=("a_RIM", lambda v: float(v.notna().mean()))).to_string(), flush=True)


def map2026(acq):
    c = con(); a = pd.read_parquet(acq)
    gm = c.execute("select provider_game_key cbbd_game_id, canonical_game_id game_id from metadata.game_id_map where provider = 'CBBD'").df()
    pm = c.execute("""select regexp_extract(source_record_key, 'game_id=([0-9]+)', 1) cbbd_game_id,
                             regexp_extract(source_record_key, 'athleteId_record=([0-9]+)', 1) athlete_id,
                             canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, fga, three_pa, fta
                      from fact.player_games where season = 2026""").df()
    x = a.merge(pm, on=["cbbd_game_id", "athlete_id"], how="left")
    cov = {"acq_rows": len(a), "acq_games": int(a.cbbd_game_id.nunique()), "mapped_rows_share": float(x.player_id.notna().mean())}
    g26 = c.execute("select canonical_game_id from core.games where season = 2026 and game_universe = 'DI_VS_DI' and home_points is not null").df()
    mg = set(gm[gm.cbbd_game_id.isin(a.cbbd_game_id)].game_id)
    cov["di_games_2026"] = len(g26); cov["di_games_with_shots_share"] = float(g26.canonical_game_id.isin(mg).mean())
    m = x[x.player_id.notna()].copy()
    fga = m[[f"a_{r}" for r in R]].sum(1)
    cov["fga_exact_share"] = float((fga == m.fga).mean()); cov["three_pa_exact_share"] = float((m.a_THREE == m.three_pa).mean())
    cov["fta_exact_share"] = float((m.a_FT == m.fta).mean())
    m[["game_id", "team_id", "player_id"] + [f"{p}_{r}" for r in R for p in ("a", "m")]].to_parquet(OUT / "f5_shots_2026.parquet", index=False)
    json.dump(cov, open(OUT / "f5_coverage_2026.json", "w"), indent=1); print(cov, flush=True)


if __name__ == "__main__":
    {"hist": hist, "map2026": lambda: map2026(sys.argv[2])}[sys.argv[1]]()
