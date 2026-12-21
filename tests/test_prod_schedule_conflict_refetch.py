"""Cross-window CBBD schedule conflicts (incidents 2026-12-19, games 373314 / 376271): each schedule window is cached on
its own TTL, so one snapshot can join a fresh copy of one window with an hours-old copy of another. A game the provider
changed in between appears twice with different records. The live sync re-fetches the windows holding that game together
once and rebuilds; a disagreement that survives the coherent re-fetch still fails closed. Fake CBBD HTTP; no network."""
import copy

import pytest

from cbb_platform.prod import cbbd_acquire as A, cbbd_feed as F, feed_fixtures as FF, fixtures as FX, sync as SY

NOV, DEC = "2026-11-01", "2026-12-01"


def _key(start):
    return next(A.request_key(ep, p) for ep, p in SY.plan_schedule() if p["startDateRange"] == start)


def _kw(tmp_path):
    hist = FX.synthetic_history(tmp_path / "history.duckdb")
    return dict(history_db=hist, state_root=tmp_path / "state", cache_root=tmp_path / "cache",
                ledger_path=tmp_path / "ledger.jsonl", sync_log=tmp_path / "sync.jsonl", work_root=tmp_path / "work",
                credential=lambda: FF.DUMMY_CREDENTIAL, provider_kind="LIVE")


def _live_schedule(kw, n0):
    return [e["params"]["startDateRange"] for e in A.ledger(kw["ledger_path"])[n0:]
            if e["endpoint"] == "games" and e["status"] in ("FETCHED", "FETCHED_UNCHANGED")]


def _moved(bodies, gid, new_start, keep_in_nov=False):
    """The provider moves game `gid` into the December window (373314: tip 2027-01-01T02:00Z -> 2026-12-31T22:00Z)."""
    b = copy.deepcopy(bodies)
    g = next(x for x in b[_key(NOV)] if x["id"] == gid)
    g2 = {**g, "startDate": new_start}
    if not keep_in_nov:
        b[_key(NOV)] = [x for x in b[_key(NOV)] if x["id"] != gid]
    b[_key(DEC)] = [g2]
    return b


def test_conflict_detector_names_every_window_holding_the_game():
    g = {"id": 1, "startDate": "a"}
    same = {NOV: [g], DEC: [dict(g)]}
    assert F.schedule_conflicts(same) == {}                                  # identical overlap copies: no conflict
    assert F.schedule_conflicts({NOV: [g], DEC: [{**g, "startDate": "b"}], "2027-01-01": [dict(g)]}) == \
        {1: [NOV, DEC, "2027-01-01"]}


def test_rescheduled_game_across_window_edge_refetches_both_windows_once_and_promotes(tmp_path):
    kw = _kw(tmp_path)
    bodies = FF.payloads("before")
    http = FF.FakeCBBD(bodies)
    assert SY.run(clock=FF.clock_at("2026-11-10T06:00Z"), http_get=http, **kw)["status"] in ("PROMOTED", "UNCHANGED")
    gid = FF.GAMES["A"][0]
    http.bodies = _moved(bodies, gid, "2026-12-02T22:00:00.000Z")
    n0 = len(A.ledger(kw["ledger_path"]))
    # 4 h later, inside the 6 h TTL: only the December window is forced (as refresh_schedule_windows does); the November
    # copy from 06:00Z is reused and still lists the game at its old tip
    rec = SY.run(clock=FF.clock_at("2026-11-10T10:00Z"), http_get=http, refresh_schedule_windows=[DEC], **kw)
    assert rec["status"] in ("PROMOTED", "UNCHANGED"), rec.get("error")
    assert rec["schedule_conflict_refetch"] == {"games": [gid], "windows": [NOV, DEC]}
    assert sorted(_live_schedule(kw, n0)) == [NOV, DEC, DEC]                # the forced fetch + one coherent re-fetch of each


def test_genuine_disagreement_after_the_refetch_still_fails_closed(tmp_path):
    kw = _kw(tmp_path)
    bodies = FF.payloads("before")
    http = FF.FakeCBBD(bodies)
    SY.run(clock=FF.clock_at("2026-11-10T06:00Z"), http_get=http, **kw)
    gid = FF.GAMES["A"][0]
    http.bodies = _moved(bodies, gid, "2026-12-02T22:00:00.000Z", keep_in_nov=True)   # provider serves both, different
    n0 = len(A.ledger(kw["ledger_path"]))
    rec = SY.run(clock=FF.clock_at("2026-11-10T10:00Z"), http_get=http, refresh_schedule_windows=[DEC], **kw)
    assert rec["status"] == "FAILED" and rec["reason"] == "PROVIDER_FAILURE"
    assert f"conflicting CBBD schedule records for game {gid}" in rec["error"]
    assert sorted(_live_schedule(kw, n0)) == [NOV, DEC, DEC]                # exactly one re-fetch round, no loop


def test_replay_with_explicit_cutoff_never_refetches(tmp_path):
    kw = _kw(tmp_path)
    bodies = FF.payloads("before")
    http = FF.FakeCBBD(bodies)
    SY.run(clock=FF.clock_at("2026-11-10T06:00Z"), http_get=http, **kw)
    gid = FF.GAMES["A"][0]
    http.bodies = _moved(bodies, gid, "2026-12-02T22:00:00.000Z")
    SY.run(clock=FF.clock_at("2026-11-10T10:00Z"), http_get=http, refresh_schedule_windows=[DEC], stages=("schedule",),
           **kw)  # caches December at 10:00Z (conflict resolved live)
    n0 = len(A.ledger(kw["ledger_path"]))
    calls = len(http.calls)
    rec = SY.run(as_of="2026-11-10T10:00:00.000001Z", clock=FF.clock_at("2026-11-10T10:30Z"), http_get=http,
                 stages=(), **kw)
    assert len(http.calls) == calls and _live_schedule(kw, n0) == []
    assert "schedule_conflict_refetch" not in rec
