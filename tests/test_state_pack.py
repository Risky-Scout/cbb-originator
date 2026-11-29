"""S10 storage: lossless packing of old state versions (storage_retention STATE_VERSION_PACK + prod.state.increment_path).
Every point-in-time version stays exactly reconstructible (sha256 of the promoted file), CURRENT and recent versions are
never packed, and readers (eligibility.state_versions / state_asof, production_board) see the identical database."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

from cbb_platform.prod import state as ST, storage_retention as SR
from cbb_platform.walkforward import eligibility as EL


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _version(root: Path, name: str, created: datetime, n: int) -> Path:
    d = root / "versions" / name
    d.mkdir(parents=True)
    con = duckdb.connect(str(d / "increment.duckdb"))
    con.execute("CREATE SCHEMA flagship")
    con.execute(f"CREATE TABLE flagship.games AS SELECT 'G' || i::VARCHAR AS canonical_game_id, i AS home_points "
                f"FROM range({n}) t(i)")
    con.close()
    man = {"state_version": name, "created_at": created.isoformat(), "source_cutoff": created.isoformat(),
           "increment_sha256": _sha(d / "increment.duckdb")}
    (d / "state_manifest.json").write_text(json.dumps(man))
    return d


@pytest.fixture
def store(tmp_path):
    base = tmp_path / "cbb"
    root = base / "prod" / "state"
    now = datetime(2026, 11, 29, 20, tzinfo=timezone.utc)
    old = [_version(root, f"S2026111{i}T000000Z-v{i}", now - timedelta(days=10 - i), 50 + i) for i in range(3)]
    recent = _version(root, "S20261128T000000Z-recent", now - timedelta(days=1), 70)
    cur = _version(root, "S20261101T000000Z-current", now - timedelta(days=28), 80)
    (root / "CURRENT.json").write_text(json.dumps({"state_version": cur.name}))
    return SR.Paths(base), root, now, old, recent, cur


def test_pack_is_byte_exact_and_spares_current_and_recent(store):
    P, root, now, old, recent, cur = store
    want = {d.name: json.loads((d / "state_manifest.json").read_text())["increment_sha256"] for d in old}
    before = {v["state_version"]: v["increment_db"] for v in EL.state_versions(root)}
    rows_before = {k: duckdb.connect(str(p), read_only=True).execute("SELECT count(*) FROM flagship.games").fetchone()[0]
                   for k, p in before.items()}
    r = SR.run(P, apply=True, now=now)
    assert "STATE_VERSION_PACK" in r["by_rule"]
    for d in old:
        assert not (d / "increment.duckdb").exists() and (d / ST.PACKED).exists()
    for d in (recent, cur):
        assert (d / "increment.duckdb").exists() and not (d / ST.PACKED).exists()
    vs = EL.state_versions(root)
    assert "increment_db" not in dict.keys(vs[0])                     # listing never decompresses
    for v in vs:
        p = v["increment_db"]
        if v["state_version"] in want:
            assert _sha(p) == want[v["state_version"]] and ST.MATERIALIZED in p.parts
        c = duckdb.connect(str(p), read_only=True)
        assert c.execute("SELECT count(*) FROM flagship.games").fetchone()[0] == rows_before[v["state_version"]]
        c.close()
    assert ST.current(root)["increment_db"] == cur / "increment.duckdb"
    assert EL.state_asof(root, now - timedelta(days=8, hours=12))["state_version"] == old[1].name


def _v(root, name):
    return next(v for v in EL.state_versions(root) if v["state_version"] == name)


def test_materialized_copies_are_cleaned_and_recreated(store):
    P, root, now, old, *_ = store
    SR.run(P, apply=True, now=now)
    p = _v(root, old[0].name)["increment_db"]
    assert p.exists()
    import os
    t = (now - timedelta(hours=3)).timestamp()
    for q in (p, p.parent):
        os.utime(q, (t, t))
    SR.run(P, apply=True, now=now)
    assert not p.parent.exists()
    assert _sha(_v(root, old[0].name)["increment_db"]) == json.loads(
        (old[0] / "state_manifest.json").read_text())["increment_sha256"]


def test_corrupt_pack_is_refused_never_served(store):
    P, root, now, old, *_ = store
    SR.run(P, apply=True, now=now)
    import lzma
    (old[0] / ST.PACKED).write_bytes(lzma.compress(b"not the promoted bytes"))
    with pytest.raises(ST.StateUpdateFailed):
        _v(root, old[0].name)["increment_db"]


def test_changed_original_is_not_packed(store):
    P, root, now, old, *_ = store
    with open(old[0] / "increment.duckdb", "ab") as f:
        f.write(b"x")
    with pytest.raises(ST.StateUpdateFailed):
        ST.pack_version(old[0], json.loads((old[0] / "state_manifest.json").read_text()))
    assert (old[0] / "increment.duckdb").exists() and not (old[0] / ST.PACKED).exists()


def test_guard_exemption_is_limited_to_the_two_state_rules(store):
    P, root, *_ = store
    with pytest.raises(RuntimeError):
        SR._guard(P, root / "CURRENT.json", "prod/state/*")
    with pytest.raises(RuntimeError):                                 # exempt, but the pattern still binds
        SR._guard(P, root / "CURRENT.json", SR.ALLOWED["STATE_VERSION_PACK"], exempt=True)
    assert set(SR.PROTECTED_EXEMPT) == {"STATE_VERSION_PACK", "STATE_MATERIALIZED"}
