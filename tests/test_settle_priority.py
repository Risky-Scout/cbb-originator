"""Settlement vs the time-sensitive availability refresh (2026-12-12 18:00 ET incident).

The 23:00Z quote tick held the CBB writer lock ~21 min: settling 16 games re-read and re-verified every day's reprice
receipts (~1 GB) once PER GAME; the 18:00 availability refresh waited 13 min and deferred. Proven here:
  - one pass over the receipt files, identical rows per game (no settlement content change);
  - settlement yields while a live availability refresh waits, and a later tick settles each game exactly once;
  - a stale or dead marker never blocks settlement.
"""
from __future__ import annotations

import json
import os

import pandas as pd

from cbb_platform.prod import lifecycle as LC, ops_store as OS, quote_refresh as QR, shadow_tick as TK


def _receipts(tmp_path, monkeypatch):
    days = {"2026-12-10": ["G1", "G2", "G3"], "2026-12-11": ["G2", "G4"], "2026-12-12": ["G1", "G2"]}
    frames, calls = {}, []
    for d, games in days.items():
        f = tmp_path / "ops" / "quotes" / d / QR.REFRESH_FILE
        f.parent.mkdir(parents=True)
        f.write_text("")
        frames[str(f)] = pd.DataFrame({"game_id": games, "record_id": [f"{d}-{g}" for g in games],
                                       "player_id": "P", "market": "PTS", "line": 10.5, "side": "OVER",
                                       "p_side_nonpush": 0.5, "projection": 11.0})
    monkeypatch.setattr(QR, "_bodies", lambda p: (calls.append(str(p)), frames[str(p)].copy())[1])
    return tmp_path / "ops", calls, len(days)


def test_receipts_for_games_is_one_pass_and_row_identical(tmp_path, monkeypatch):
    ops, calls, n_files = _receipts(tmp_path, monkeypatch)
    games = ["G1", "G2", "G5"]
    want = {}
    for g in games:
        want[g] = QR.receipts_for_game(ops, g)
    calls.clear()
    got = QR.receipts_for_games(ops, games)
    assert len(calls) == n_files                                  # each file read (and verified) once, not per game
    for g in games:
        pd.testing.assert_frame_equal(got[g].reset_index(drop=True), want[g].reset_index(drop=True))
    assert list(got["G2"]["record_id"]) == ["2026-12-10-G2", "2026-12-11-G2", "2026-12-12-G2"]   # file order kept
    assert got["G5"].empty


def _ctx(tmp_path):
    (tmp_path / "prod").mkdir(exist_ok=True)
    return TK.Ctx(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: pd.Timestamp("2026-12-13T05Z"))


def _registry(ctx, games):
    reg = ctx.ops("registry", "games.jsonl")
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text("".join(json.dumps({"game_id": g, "status": "PREDICTED", "target_cutoff": "2026-12-12T23:00Z",
                                       "tick_id": f"K-{g}", "run_id": None, "recorded_at": None}) + "\n"
                           for g in games))


def test_settlement_reads_receipts_once_and_settles_every_side(tmp_path, monkeypatch):
    ops, calls, n_files = _receipts(tmp_path, monkeypatch)
    ctx = _ctx(tmp_path)
    _registry(ctx, ["G1", "G2", "G3"])
    monkeypatch.setattr(TK, "availability_waiting", lambda c: None)
    p = {"settle": [("G1", "VOID_GAME_NOT_PLAYED"), ("G2", "VOID_GAME_NOT_PLAYED"), ("G3", "VOID_GAME_NOT_PLAYED")]}
    tick, tdir = {"tick_id": "K1"}, tmp_path / "ops" / "ticks" / "K1"
    calls.clear()
    assert TK.settle_or_defer(ctx, p, {"manifest": {"state_version": "S"}}, tick, tdir) is True
    assert len(calls) == n_files
    sides = pd.read_parquet(tdir / "side_settlements.parquet")
    assert sorted(sides["record_id"]) == sorted(["2026-12-10-G1", "2026-12-12-G1", "2026-12-10-G2", "2026-12-11-G2",
                                                 "2026-12-12-G2", "2026-12-10-G3"])
    assert set(sides["result"]) == {"NO_ACTION"}                  # a game not played never scores a side
    assert tick["settlement"]["games"] == 3


def test_settlement_yields_to_a_waiting_refresh_then_settles_exactly_once(tmp_path, monkeypatch):
    ops, calls, _ = _receipts(tmp_path, monkeypatch)
    ctx = _ctx(tmp_path)
    _registry(ctx, ["G1", "G2"])
    locks = tmp_path / "locks"
    locks.mkdir()
    marker = locks / LC.WRITER_PRIORITY
    marker.write_text(f"pid={os.getpid()}\nrefresh_id=R-test\nwindow=18:00\n")      # a live waiting refresh
    monkeypatch.delenv("CBB_LOCK_DIR", raising=False)
    st = {"manifest": {"state_version": "S"}}

    def plan():                                                   # plan(): the not-yet-settled predicted games
        done = TK.settled_games(ctx)
        return {"settle": [(g, "VOID_GAME_NOT_PLAYED") for g in ("G1", "G2") if g not in done]}

    t1 = {"tick_id": "K1"}
    assert TK.settle_or_defer(ctx, plan(), st, t1, tmp_path / "ops" / "ticks" / "K1") is False
    assert t1["settlement_deferred"] == {"games": 2, "refresh_id": "R-test", "window": "18:00"}
    assert not (tmp_path / "ops" / "ticks" / "K1").exists() and TK.settled_games(ctx) == set()
    assert calls == []                                            # no receipt read while the refresh waits

    marker.unlink()                                               # the refresh took the lock, ran and finished
    t2 = {"tick_id": "K2"}
    assert TK.settle_or_defer(ctx, plan(), st, t2, tmp_path / "ops" / "ticks" / "K2") is True
    assert TK.settled_games(ctx) == {"G1", "G2"}
    assert plan()["settle"] == []                                 # a third tick has nothing left: exactly once
    assert len(OS.read_jsonl(ctx.ops("registry", "settlements.jsonl"))) == 2   # one summary per game, no duplicate


def test_stale_or_dead_marker_never_blocks_settlement(tmp_path):
    locks = tmp_path / "locks"
    locks.mkdir()
    (tmp_path / "prod").mkdir()
    m = locks / LC.WRITER_PRIORITY
    m.write_text("pid=999999999\nrefresh_id=R\n")                 # dead process
    assert LC.priority_waiter_at(tmp_path / "prod") is None
    m.write_text(f"pid={os.getpid()}\nrefresh_id=R\n")
    old = m.stat().st_mtime - LC.WRITER_PRIORITY_MAX_AGE_SEC - 5
    os.utime(m, (old, old))                                       # older than the refresh unit budget
    assert LC.priority_waiter_at(tmp_path / "prod") is None
    m.touch()
    assert LC.priority_waiter_at(tmp_path / "prod")["refresh_id"] == "R"
