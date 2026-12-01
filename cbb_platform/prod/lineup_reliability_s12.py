"""S12 prospective RotoWire projected-lineup reliability (P1 activation evidence; read-only).

For every completed game that production forecast with RotoWire lineup evidence, take the LAST forecast snapshot of
that game (ops/forecasts/<D>/<snapshot>/forecast_players.parquet; the evidence exactly as consumed before tip), keep
team-games whose consumed lineup is complete (5 players with rw_lineup_role PROJECTED_DEPTH_CHART and
rw_lineup_coverage COMPLETE), and score each projected slot against the CBBD box `starter` flag in the current state
increment (flagship.player_game_outcomes). Slot reliability r = correct / slots; r_q05 = one-sided 95% Wilson lower bound.

P1 activation rule (PROTOCOL_S12.json): team_games >= MIN_TEAM_GAMES and the 95% Wilson lower bound of r >= the
smallest reliability at which P1 passed both seasons. Until then P1 stays SHADOW.
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

MIN_TEAM_GAMES = 200
Z95 = 1.6448536269514722


def wilson_lower(k: int, n: int, z: float = Z95) -> float:
    if n <= 0:
        return 0.0
    p = k / n
    return float((p + z * z / (2 * n) - z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n))


def last_snapshots(forecasts_root: Path, through: str | None = None) -> pd.DataFrame:
    root = Path(forecasts_root)
    idx = root / "index.jsonl"
    if not idx.exists():
        return pd.DataFrame()
    recs = [json.loads(l) for l in idx.read_text().splitlines() if l.strip()]
    rows = []
    for r in recs:
        if r.get("status") != "FORECAST" or (through and r.get("slate_date", "") > through):
            continue
        for g in r.get("games") or []:
            rows.append({"game_id": g, "slate_date": r["slate_date"], "snapshot_id": r["snapshot_id"],
                         "executed_at": r.get("executed_at") or r.get("prediction_as_of")})
    if not rows:
        return pd.DataFrame()
    s = pd.DataFrame(rows).sort_values("executed_at").drop_duplicates("game_id", keep="last")
    out = []
    for (day, sid), gp in s.groupby(["slate_date", "snapshot_id"]):
        f = root / day / sid / "forecast_players.parquet"
        if not f.exists():
            continue
        cols = ["game_id", "team_id", "player_id", "rw_lineup_role", "rw_lineup_coverage"]
        p = pd.read_parquet(f)
        if not set(cols) <= set(p.columns):
            continue
        out.append(p.loc[p["game_id"].isin(gp["game_id"]), cols])
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def measure(forecasts_root: Path, increment_db: Path, through: str | None = None) -> dict:
    ev = last_snapshots(forecasts_root, through)
    res = {"team_games": 0, "slots": 0, "correct": 0, "r_hat": None, "r_q05": None, "min_team_games": MIN_TEAM_GAMES}
    if ev.empty:
        return res
    pj = ev[(ev["rw_lineup_role"] == "PROJECTED_DEPTH_CHART") & (ev["rw_lineup_coverage"] == "COMPLETE")]
    n5 = pj.groupby(["game_id", "team_id"])["player_id"].transform("nunique")
    pj = pj[n5 == 5]
    if pj.empty:
        return res
    con = duckdb.connect(str(increment_db), read_only=True)
    try:
        box = con.execute("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, "
                          "coalesce(starter, false) starter from flagship.player_game_outcomes").df()
    finally:
        con.close()
    done = box.groupby(["game_id", "team_id"])["starter"].transform("sum") == 5
    box = box[done]
    m = pj.merge(box[["game_id", "team_id"]].drop_duplicates(), on=["game_id", "team_id"])
    m = m.merge(box, on=["game_id", "team_id", "player_id"], how="left")
    m["starter"] = m["starter"].fillna(False).astype(bool)
    k, n = int(m["starter"].sum()), int(len(m))
    res.update(team_games=int(m[["game_id", "team_id"]].drop_duplicates().shape[0]), slots=n, correct=k,
               r_hat=(k / n) if n else None, r_q05=wilson_lower(k, n) if n else None,
               exact_five=float((m.groupby(["game_id", "team_id"])["starter"].sum() == 5).mean()) if n else None)
    return res


def gate(rel: dict, r_min: float | None) -> str:
    if r_min is None:
        return "SHADOW_NO_PASSING_RELIABILITY"
    if rel.get("team_games", 0) < MIN_TEAM_GAMES:
        return "SHADOW_ACCUMULATING"
    return "ACTIVE" if (rel.get("r_q05") or 0.0) >= r_min else "SHADOW_RELIABILITY_BELOW_THRESHOLD"


if __name__ == "__main__":
    import sys
    from cbb_platform.prod import config as PC, state as ST
    cur = ST.current(PC.STATE_ROOT)
    out = measure(Path(PC.PROD_ROOT) / "ops" / "forecasts", cur["increment_db"], sys.argv[1] if len(sys.argv) > 1 else None)
    print(json.dumps(out, indent=1))
