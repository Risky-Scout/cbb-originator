"""GTD_SHADOW_GATE_V1: prospective evaluation of the frozen GTD participation shift (read-only).

Pre-declared in docs/governance/GTD_SHADOW_GATE_V1.json (2026-12-12T05:30:00Z) before any row of its population existed.
For every completed game whose LAST forecast snapshot executed at or after T0, the GTD rows of that snapshot
(ops/forecasts/<D>/<snapshot>/forecast_players.parquet: the evidence exactly as priced before tip) are scored:

    incumbent  p  = priced p_play                           (inputs.STATUS_LOGIT_DELTA = {}: no GTD shift)
    shadow     p' = sigmoid(logit(p_play_base) + DELTA)     (DELTA = inputs.SHADOW_STATUS_LOGIT_DELTA['GTD'], frozen)
    outcome    y  = 1 if the player has a box row with minutes > 0 in flagship.player_game_outcomes, else 0

Differences (shadow - incumbent) of Bernoulli log loss and Brier, with game-clustered CR1 SEs. The decision is taken
ONCE, at the first evaluation that meets the sample requirement, and written once to <out>/decision.json. Nothing here
changes a price: promotion needs a release and explicit owner approval.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from cbb_platform.prod import selection_replay as SR

GATE_ID = "GTD_SHADOW_GATE_V1"
T0 = "2026-12-12T05:30:00Z"
STATUS = "GTD"
DELTA = -0.86                      # == inputs.SHADOW_STATUS_LOGIT_DELTA["GTD"] (test-pinned)
MIN_ROWS, MIN_GAMES = 200, 100
Z95 = 1.959963984540054
EPS = 1e-6
REPORT_STATUSES = ("QUESTIONABLE", "DOUBTFUL")
COLS = ["game_id", "team_id", "player_id", "p_play", "p_play_base", "availability_status", "player_suppression"]
ACCUMULATING, PASS, FAIL = "ACCUMULATING", "GATES_PASS_AWAITING_OWNER", "FAIL_RETAIN_INCUMBENT"


def gate_definition() -> dict:
    return {"gate_id": GATE_ID, "t0": T0, "status": STATUS, "delta": DELTA, "min_rows": MIN_ROWS,
            "min_games": MIN_GAMES, "z": Z95, "log_loss_upper_below_zero": True, "brier_mean_below_zero": True,
            "single_look": True}


def last_snapshot_rows(forecasts_root: Path, t0: str = T0) -> pd.DataFrame:
    """The rows of each game's LAST pre-cutoff FORECAST snapshot, for games whose last such snapshot executed at or
    after t0."""
    root = Path(forecasts_root)
    idx = root / "index.jsonl"
    if not idx.exists():
        return pd.DataFrame(columns=COLS + ["snapshot_id", "executed_at"])
    rows = []
    for line in idx.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("status") != "FORECAST":
            continue
        at, cut = r.get("executed_at") or r.get("prediction_as_of"), r.get("cutoffs") or {}
        for g in r.get("games") or []:
            # Fail closed: only a snapshot that executed strictly before the game's own prediction cutoff is evidence
            # as priced before tip (a post-cutoff or cutoff-less row, e.g. a later reconstruction, never counts).
            if not at or not cut.get(g) or pd.Timestamp(at) >= pd.Timestamp(cut[g]):
                continue
            rows.append({"game_id": g, "slate_date": r.get("slate_date"), "snapshot_id": r.get("snapshot_id"),
                         "executed_at": at})
    if not rows:
        return pd.DataFrame(columns=COLS + ["snapshot_id", "executed_at"])
    s = pd.DataFrame(rows)
    s["_t"] = pd.to_datetime(s["executed_at"], utc=True, format="ISO8601")
    s = s.sort_values("_t", kind="mergesort").drop_duplicates("game_id", keep="last")
    s = s[s["_t"] >= pd.Timestamp(t0)]
    out = []
    for (day, sid), gp in s.groupby(["slate_date", "snapshot_id"], sort=True):
        f = root / str(day) / str(sid) / "forecast_players.parquet"
        if not f.exists():
            continue
        p = pd.read_parquet(f)
        if not set(COLS) <= set(p.columns):
            continue
        p = p.loc[p["game_id"].isin(gp["game_id"]), COLS].copy()
        p["snapshot_id"], p["executed_at"] = sid, gp["executed_at"].iloc[0]
        out.append(p)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=COLS + ["snapshot_id", "executed_at"])


def box_outcomes(increment_db: Path, game_ids) -> pd.DataFrame:
    """Box rows of the given games: game_id, team_id, player_id, minutes."""
    ids = sorted({str(g) for g in game_ids})
    if not ids:
        return pd.DataFrame(columns=["game_id", "team_id", "player_id", "minutes"])
    con = duckdb.connect(str(increment_db), read_only=True)
    try:
        return con.execute("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, "
                           'coalesce("minutes", 0) AS "minutes" from'
                           " flagship.player_game_outcomes "
                           "where canonical_game_id in (select unnest(?))", [ids]).df()
    finally:
        con.close()


def shadow_p(p_base: np.ndarray, delta: float = DELTA) -> np.ndarray:
    pb = np.clip(np.asarray(p_base, float), EPS, 1 - EPS)
    return 1.0 / (1.0 + np.exp(-(np.log(pb / (1 - pb)) + delta)))


def label(rows: pd.DataFrame, box: pd.DataFrame) -> pd.DataFrame:
    """Rows of completed games (both teams >= 5 box rows) with y = played (minutes > 0)."""
    if rows.empty or box.empty:
        return rows.iloc[0:0].assign(y=pd.Series(dtype=float))
    per = box.groupby(["game_id", "team_id"]).size().reset_index(name="n")
    done = per[per["n"] >= 5].groupby("game_id").size()
    done = set(done[done >= 2].index)
    r = rows[rows["game_id"].isin(done)].copy()
    played = box[box["minutes"] > 0][["game_id", "player_id"]].drop_duplicates().assign(_p=1.0)
    r = r.merge(played, on=["game_id", "player_id"], how="left")
    r["y"] = r.pop("_p").fillna(0.0)
    return r


def population(labelled: pd.DataFrame) -> pd.DataFrame:
    r = labelled
    pb, p = r["p_play_base"].astype(float), r["p_play"].astype(float)
    keep = (r["availability_status"] == STATUS) & (r["player_suppression"].fillna("") == "") & np.isfinite(pb) \
        & (pb > 0) & (pb < 1) & np.isfinite(p) & (p < 1)
    return r[keep].copy()


def _ll(p, y):
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def score(pop: pd.DataFrame) -> dict:
    n, games = int(len(pop)), int(pop["game_id"].nunique()) if len(pop) else 0
    res = {"rows": n, "games": games, "played_rate": None, "mean_p_incumbent": None, "mean_p_shadow": None,
           "log_loss_diff": None, "log_loss_diff_se": None, "log_loss_diff_ci95": None,
           "brier_diff": None, "brier_diff_se": None, "brier_diff_ci95": None}
    if not n:
        return res
    y = pop["y"].to_numpy(float)
    p0 = np.clip(pop["p_play"].to_numpy(float), EPS, 1 - EPS)
    p1 = shadow_p(pop["p_play_base"].to_numpy(float))
    g = pop["game_id"].astype(str).tolist()
    dl = (_ll(p1, y) - _ll(p0, y)).tolist()
    db = ((p1 - y) ** 2 - (p0 - y) ** 2).tolist()
    for k, v in (("log_loss", dl), ("brier", db)):
        m, se = float(np.mean(v)), SR.cluster_se(v, g)
        res[f"{k}_diff"], res[f"{k}_diff_se"] = m, se
        res[f"{k}_diff_ci95"] = None if se is None else [m - Z95 * se, m + Z95 * se]
    res.update(played_rate=float(y.mean()), mean_p_incumbent=float(p0.mean()), mean_p_shadow=float(p1.mean()))
    return res


def decide(s: dict) -> tuple[str, dict]:
    gates = {"sample": s["rows"] >= MIN_ROWS and s["games"] >= MIN_GAMES,
             "log_loss": bool(s["log_loss_diff_ci95"] is not None and s["log_loss_diff_ci95"][1] < 0),
             "brier": bool(s["brier_diff"] is not None and s["brier_diff"] < 0)}
    if not gates["sample"]:
        return ACCUMULATING, gates
    return (PASS if gates["log_loss"] and gates["brier"] else FAIL), gates


def report_counts(labelled: pd.DataFrame) -> dict:
    out = {}
    for st in REPORT_STATUSES:
        r = labelled[(labelled["availability_status"] == st) & (labelled["player_suppression"].fillna("") == "")]
        out[st] = {"rows": int(len(r)), "played_rate": float(r["y"].mean()) if len(r) else None}
    return out


def _write(p: Path, obj) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str))
    os.replace(tmp, p)


def evaluate(forecasts_root: Path, increment_db: Path, out: Path | None = None, now=None) -> dict:
    """One read-only evaluation. With out: writes out/latest.json, and out/decision.json ONCE (first sample-met look)."""
    rows = last_snapshot_rows(forecasts_root)
    box = box_outcomes(increment_db, rows["game_id"].unique()) if len(rows) else pd.DataFrame()
    lab = label(rows, box)
    s = score(population(lab))
    status, gates = decide(s)
    rep = {"gate_id": GATE_ID, "gate_definition": gate_definition(), "evaluated_at": str(now or pd.Timestamp.now(tz="UTC")),
           "games_with_last_snapshot_after_t0": int(rows["game_id"].nunique()) if len(rows) else 0,
           "completed_games": int(lab["game_id"].nunique()) if len(lab) else 0, **s, "gates": gates,
           "status": status, "reporting_only_statuses": report_counts(lab) if len(lab) else {}}
    if out is not None:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        dp = out / "decision.json"
        if dp.exists():
            rep["decision"] = json.loads(dp.read_text())
            rep["status"] = rep["decision"]["status"]
        elif status != ACCUMULATING:
            _write(dp, {**rep, "decided_at": rep["evaluated_at"]})
            rep["decision"] = json.loads(dp.read_text())
        _write(out / "latest.json", rep)
    return rep


if __name__ == "__main__":
    import sys
    from cbb_platform.prod import config as PC, state as ST
    cur = ST.current(PC.STATE_ROOT)
    r = evaluate(Path(PC.PROD_ROOT) / "ops" / "forecasts", cur["increment_db"], Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    print(json.dumps(r, indent=1, default=str))
