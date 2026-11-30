"""S10 Checkpoint B / B1: the production role_l5_minutes_rank is the hash-free AVERAGE rank, applied AFTER the frozen Stage 3
build by walkforward.role_rank.rerank_table (serve) and role_rank.apply (train); cbb_platform/stage3 stays frozen.
Permanent invariants: (1) the SQL expression equals rotation_s9.role_rank_hash_free; (2) it is invariant to any permutation
/ relabelling of player identifiers and row order; (3) no identifier tiebreak remains in the production SQL; (4) the serve
path re-ranks the built table (columns / row order unchanged) and is a no-op with role_rank.ENABLED False."""
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from cbb_platform.prod import rotation_s9 as R
from cbb_platform.walkforward import role_rank as RR


def _sql_expr():
    return RR.HASH_FREE_SQL


def _frame(seed=7, games=40):
    rng = np.random.default_rng(seed)
    rows = []
    for g in range(games):
        for t in range(2):
            n = rng.integers(6, 16)
            mpa = rng.choice([np.nan, 0.0, 5.0, 12.5, 20.0, 31.0], n)          # many exact ties + missing
            app = rng.choice([np.nan, 1.0, 3.0, 5.0], n)
            for i in range(n):
                rows.append({"game_example_id": f"G{g}", "canonical_team_id": f"T{g}_{t}", "canonical_player_id": f"P{g}_{t}_{i}",
                             "pr_l5_min_per_app": mpa[i], "pr_l5_appearances": app[i]})
    return pd.DataFrame(rows)


def _run(df):
    con = duckdb.connect()
    con.register("p", df)
    out = con.execute(f"SELECT canonical_player_id, {_sql_expr()} AS r FROM p").df()
    con.close()
    return out.set_index("canonical_player_id")["r"]


def test_no_identifier_tiebreak_in_production_rank():
    assert "canonical_player_id" not in RR.HASH_FREE_SQL and "canonical_player_id" in RR.INCUMBENT_SQL


def test_serve_rerank_table_replaces_only_the_rank(monkeypatch):
    df = _frame(seed=3, games=12)
    con = duckdb.connect()
    con.execute("CREATE SCHEMA feat")
    con.register("d", df.assign(x=np.arange(len(df))))
    con.execute(f"CREATE TABLE feat.player_features AS SELECT *, {RR.INCUMBENT_SQL} AS role_l5_minutes_rank FROM d ORDER BY x")
    before = con.execute("SELECT * FROM feat.player_features").df()
    monkeypatch.setattr(RR, "ENABLED", False)
    assert RR.rerank_table(con) == 0 and con.execute("SELECT * FROM feat.player_features").df().equals(before)
    monkeypatch.setattr(RR, "ENABLED", True)
    n = RR.rerank_table(con)
    after = con.execute("SELECT * FROM feat.player_features").df()
    con.close()
    assert list(after.columns) == list(before.columns) and after["x"].tolist() == before["x"].tolist()
    assert after.drop(columns="role_l5_minutes_rank").equals(before.drop(columns="role_l5_minutes_rank"))
    key = (df["pr_l5_min_per_app"] * df["pr_l5_appearances"]).fillna(0.0).to_numpy()
    ref = R.role_rank_hash_free(key, (df["game_example_id"] + "|" + df["canonical_team_id"]).to_numpy())
    assert np.array_equal(after["role_l5_minutes_rank"].to_numpy(), ref) and n == int((before["role_l5_minutes_rank"].to_numpy() != ref).sum()) > 0


def test_sql_equals_python_hash_free_rank():
    df = _frame()
    r = _run(df).loc[df["canonical_player_id"]].to_numpy()
    key = (df["pr_l5_min_per_app"] * df["pr_l5_appearances"]).fillna(0.0).to_numpy()
    ref = R.role_rank_hash_free(key, (df["game_example_id"] + "|" + df["canonical_team_id"]).to_numpy())
    assert np.array_equal(r, ref)


def test_identity_permutation_invariance():
    df = _frame(seed=11)
    base = _run(df).loc[df["canonical_player_id"]].to_numpy()
    rng = np.random.default_rng(3)
    for _ in range(5):
        perm = rng.permutation(len(df))
        relabel = {p: f"X{h:06d}" for p, h in zip(df["canonical_player_id"], rng.permutation(len(df)))}
        d2 = df.iloc[perm].assign(canonical_player_id=lambda x: x["canonical_player_id"].map(relabel))
        r2 = _run(d2)
        back = r2.loc[df["canonical_player_id"].map(relabel)].to_numpy()
        assert np.array_equal(back, base)


def test_rank_sums_and_tiers():
    df = _frame(seed=5)
    df["r"] = _run(df).loc[df["canonical_player_id"]].to_numpy()
    for _, g in df.groupby(["game_example_id", "canonical_team_id"]):
        n = len(g)
        assert abs(g["r"].sum() - n * (n + 1) / 2) < 1e-9            # average ranks preserve the rank sum
        assert g["r"].min() >= 1 and g["r"].max() <= n


# ---------------------------------------------------------------- walk-forward history re-rank (walkforward/role_rank)
def _db(tmp_path, df):
    import duckdb as _d
    p = tmp_path / "f.duckdb"
    con = _d.connect(str(p))
    con.execute("CREATE SCHEMA feat")
    df = df.assign(season=2025, player_game_example_id=df["canonical_player_id"])
    con.register("d", df)
    con.execute("CREATE TABLE feat.player_features AS SELECT * FROM d")
    con.close()
    return p, df


def test_history_rerank_matches_production_sql_and_is_idempotent(tmp_path):
    import pytest
    from cbb_platform.walkforward import role_rank as RR
    p, df = _db(tmp_path, _frame(seed=21))
    rk = RR.ranks(p, [2025])
    inc = df.assign(role_l5_minutes_rank=rk.loc[df["player_game_example_id"], "rank_inc"].to_numpy())
    once = RR.apply(inc, rk)
    assert np.array_equal(once["role_l5_minutes_rank"].to_numpy(), _run(df).loc[df["canonical_player_id"]].to_numpy())
    assert np.array_equal(RR.apply(once, rk)["role_l5_minutes_rank"].to_numpy(), once["role_l5_minutes_rank"].to_numpy())
    bad = inc.copy(); bad.loc[bad.index[0], "role_l5_minutes_rank"] = 99.5
    with pytest.raises(RR.RoleRankProvenanceError):
        RR.apply(bad, rk)


def test_walkforward_history_uses_hash_free_rank():
    s = (Path(__file__).resolve().parents[1] / "cbb_platform/walkforward/fit.py").read_text()
    assert s.count("RR.apply(") == 2


# ---------------------------------------------------------------- S10 dry-run defect: the CANDIDATE minimal history DB
def _stores(tmp_path):
    """A full store (lockbox shape) and a minimal projection of it WITHOUT the rank inputs (the Droplet history DB)."""
    df = _frame(seed=11, games=30)
    df["player_game_example_id"] = [f"X{i:05d}" for i in range(len(df))]
    df["season"] = np.where(df["game_example_id"].str[1:].astype(int) < 15, 2024, 2025)   # a game lies in one season
    full, mini = tmp_path / "full.duckdb", tmp_path / "mini.duckdb"
    c = duckdb.connect(str(full)); c.register("d", df); c.execute("CREATE SCHEMA feat")
    c.execute("CREATE TABLE feat.player_features AS SELECT * FROM d"); c.close()
    c = duckdb.connect(str(mini)); c.execute("CREATE SCHEMA feat")
    c.execute(f"ATTACH '{full}' AS f (READ_ONLY)")
    c.execute(f"""CREATE TABLE feat.player_features AS SELECT player_game_example_id, canonical_player_id, season,
                  {RR.INCUMBENT_SQL} AS role_l5_minutes_rank FROM f.feat.player_features"""); c.close()
    return full, mini


def test_minimal_history_db_reads_the_sealed_sidecar(tmp_path, monkeypatch):
    full, mini = _stores(tmp_path)
    side = tmp_path / RR.SIDECAR_NAME
    sha = RR.build_sidecar(full, side)["sha256"]
    monkeypatch.setattr(RR, "SIDECAR_SHA256", sha)
    monkeypatch.setattr(RR, "sidecar_path", lambda: side)
    want = RR.ranks(full, (2025,)).sort_index()
    got = RR.ranks(mini, (2025,)).sort_index()                       # failed in production: Binder Error game_example_id
    pd.testing.assert_frame_equal(got, want)
    frame = duckdb.connect(str(mini), read_only=True).execute(
        "SELECT * FROM feat.player_features WHERE season = 2025").df()
    out = RR.apply(frame, got)                                       # stored incumbent rank passes the provenance check
    assert (out["role_l5_minutes_rank"].to_numpy() == got.reindex(frame["player_game_example_id"])["rank_hf"].to_numpy()).all()


def test_sidecar_absent_or_altered_fails_closed(tmp_path, monkeypatch):
    full, mini = _stores(tmp_path)
    side = tmp_path / RR.SIDECAR_NAME
    monkeypatch.setattr(RR, "sidecar_path", lambda: side)
    import pytest
    with pytest.raises(RR.RoleRankProvenanceError, match="absent"):
        RR.ranks(mini, (2025,))
    RR.build_sidecar(full, side)
    monkeypatch.setattr(RR, "SIDECAR_SHA256", "0" * 64)
    with pytest.raises(RR.RoleRankProvenanceError, match="sha256"):
        RR.ranks(mini, (2025,))
    with pytest.raises(RR.RoleRankProvenanceError, match="lacks the rank inputs"):
        RR.build_sidecar(mini, tmp_path / "x.parquet")
