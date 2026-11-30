"""S10 Checkpoint B / B1: hash-free role rank for the walk-forward TRAINING history.

The production Stage 3 SQL (stage3/player_state.py) now computes role_l5_minutes_rank as the AVERAGE rank of tied
blocks of key = coalesce(pr_l5_min_per_app * pr_l5_appearances, 0) within (game_example_id, canonical_team_id), with no
identifier tiebreak. The frozen through-2025-26 history stores (lockbox features.duckdb / the CANDIDATE minimal DB) are
immutable and carry the incumbent id-tiebroken rank. Training on those and scoring on hash-free ranks would be a
train/serve mismatch, so the history frames are re-ranked here, from the SAME key over the SAME full pregame universe
(every feat.player_features row of the partition, not only the scored rows), with the SAME SQL expression.

Idempotent: applied to a frame that already carries the hash-free rank it changes nothing. Before replacing, each row's
stored value must equal either the incumbent id-tiebroken rank or the hash-free rank recomputed here (anything else is a
provenance error, raised)."""
from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ID = "CBB_ROLE_RANK_HASH_FREE_AVERAGE_V1"
ENABLED = True                          # False = the frozen incumbent rank (id tiebreak); tests pin the incumbent path with it
KEY = "coalesce(pr_l5_min_per_app * pr_l5_appearances, 0)"
PART = "game_example_id, canonical_team_id"
HASH_FREE_SQL = (f"(rank() OVER (PARTITION BY {PART} ORDER BY {KEY} DESC) "
                 f"+ (count(*) OVER (PARTITION BY {PART}, {KEY}) - 1) / 2.0)::DOUBLE")
INCUMBENT_SQL = f"rank() OVER (PARTITION BY {PART} ORDER BY {KEY} DESC, canonical_player_id)::DOUBLE"


class RoleRankProvenanceError(ValueError):
    pass


# The CANDIDATE minimal history DB (walkforward.history_source; the Droplet's production history) projects
# feat.player_features WITHOUT the rank inputs (game_example_id, pr_l5_appearances), so its ranks cannot be recomputed in
# place. They are computed ONCE from the full frozen lockbox features store (same SQL, same partition, same universe) into
# this sealed sidecar, stored next to the candidate DB and pinned by sha256. Built by build_sidecar(PV.LB_FEATURES, out):
# 3,229,691 rows = every minimal-DB row, and rank_inc equals the minimal DB's stored rank on every row (S10 2026-11-30).
SIDECAR_NAME = "cbb_history_role_rank_hf_v1.parquet"
SIDECAR_SHA256 = "251dbae1f9594a281dd5b4123255040f3e4f6f9aceee4e4455dbf39cbb99426d"
INPUT_COLUMNS = ("game_example_id", "canonical_team_id", "canonical_player_id", "pr_l5_min_per_app", "pr_l5_appearances")


def sidecar_path() -> Path:
    from cbb_platform.walkforward import history_source as HS
    return HS.candidate_path().parent / SIDECAR_NAME


def _sha256(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verify_sidecar(path: Path | None = None) -> Path:
    """The sealed sidecar, or RoleRankProvenanceError (absent / bytes differ from SIDECAR_SHA256)."""
    p = Path(path or sidecar_path())
    if not p.is_file():
        raise RoleRankProvenanceError(f"role-rank sidecar {p} is absent")
    got = _sha256(p)
    if got != SIDECAR_SHA256:
        raise RoleRankProvenanceError(f"role-rank sidecar {p} sha256 {got[:16]} != pinned {SIDECAR_SHA256[:16]}")
    return p


def _has_inputs(con) -> bool:
    cols = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'feat' "
                                      "AND table_name = 'player_features'").fetchall()}
    return set(INPUT_COLUMNS) <= cols


def build_sidecar(features_db: Path, out: Path) -> dict:
    """Write the sidecar from a features store that carries the rank inputs (the frozen lockbox), every season."""
    con = duckdb.connect(str(features_db), read_only=True)
    try:
        if not _has_inputs(con):
            raise RoleRankProvenanceError(f"{features_db} lacks the rank inputs {INPUT_COLUMNS}")
        con.execute(f"""COPY (SELECT player_game_example_id, season::SMALLINT AS season, {HASH_FREE_SQL} AS rank_hf,
                        {INCUMBENT_SQL} AS rank_inc FROM feat.player_features ORDER BY player_game_example_id)
                        TO '{out}' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 262144)""")
    finally:
        con.close()
    return {"path": str(out), "sha256": _sha256(Path(out))}


def ranks(features_db: Path, seasons) -> pd.DataFrame:
    """player_game_example_id -> (rank_hf, rank_inc) over the full feat.player_features universe of the seasons: computed
    in the store when it carries the rank inputs, else read from the sealed sidecar (sha256-verified)."""
    lo, hi = int(min(seasons)), int(max(seasons))
    con = duckdb.connect(str(features_db), read_only=True)
    try:
        if _has_inputs(con):
            df = con.execute(f"""SELECT player_game_example_id, {HASH_FREE_SQL} AS rank_hf, {INCUMBENT_SQL} AS rank_inc
                FROM feat.player_features WHERE season BETWEEN {lo} AND {hi}""").df()
        else:
            p = verify_sidecar()
            df = con.execute(f"""SELECT player_game_example_id, rank_hf, rank_inc FROM read_parquet('{p}')
                WHERE season BETWEEN {lo} AND {hi}""").df()
    finally:
        con.close()
    return df.set_index("player_game_example_id")


def apply(df: pd.DataFrame, rk: pd.DataFrame) -> pd.DataFrame:
    """Replace role_l5_minutes_rank in place-order (rows / columns / dtypes unchanged) with the hash-free rank."""
    if not ENABLED or "role_l5_minutes_rank" not in df or df.empty:
        return df
    r = rk.reindex(df["player_game_example_id"].to_numpy())
    if r["rank_hf"].isna().any():
        raise RoleRankProvenanceError("a training row has no rank partition in the features store")
    cur = df["role_l5_minutes_rank"].to_numpy(float)
    ok = np.isclose(cur, r["rank_inc"].to_numpy(), atol=0) | np.isclose(cur, r["rank_hf"].to_numpy(), atol=0)
    if not ok.all():
        raise RoleRankProvenanceError(f"{int((~ok).sum())} rows carry a rank that is neither incumbent nor hash-free")
    out = df.copy()
    out["role_l5_minutes_rank"] = r["rank_hf"].to_numpy().astype(df["role_l5_minutes_rank"].dtype, copy=False)
    return out


def rerank_table(con) -> int:
    """Serve path: replace feat.player_features.role_l5_minutes_rank with the hash-free rank over the same partition, after
    the frozen Stage 3 build (columns, dtypes and row order unchanged). Returns the number of rows whose rank changed."""
    if not ENABLED:
        return 0
    n = con.execute(f"""SELECT count(*) FROM (SELECT role_l5_minutes_rank AS a, {HASH_FREE_SQL} AS b FROM feat.player_features)
                        WHERE a IS DISTINCT FROM b""").fetchone()[0]
    con.execute(f"""CREATE OR REPLACE TABLE feat.player_features AS
                    SELECT * REPLACE ({HASH_FREE_SQL} AS role_l5_minutes_rank) FROM feat.player_features ORDER BY rowid""")
    return int(n)
