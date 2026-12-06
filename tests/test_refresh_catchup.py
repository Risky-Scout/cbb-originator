"""INC-20261206 refresh catch-up: a refresh queues every eligible pre-cutoff game WITHOUT an actually saved forecast (nearest
cutoff first), then the saved games whose availability changed, and works the queue off in bounded passes, each its own
snapshot, starting a further pass only while it fits the forecast budget."""
from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from cbb_platform.prod import lifecycle as L

DAY = date(2026, 12, 6)


def _life(tmp_path, recs=()):
    f = tmp_path / "forecasts"
    f.mkdir(exist_ok=True)
    (f / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return SimpleNamespace(forecasts=lambda *p: tmp_path.joinpath("forecasts", *p), state_root=tmp_path / "state",
                           now=lambda: pd.Timestamp("2026-12-06T15:00:00Z"))


def _save(tmp_path, sid, player_games, game_games=None):
    d = tmp_path / "forecasts" / DAY.isoformat() / sid
    d.mkdir(parents=True)
    pd.DataFrame({"game_id": player_games}).to_parquet(d / "pmfs.parquet")
    if game_games is not None:
        pd.DataFrame({"game_id": game_games}).to_parquet(d / "game_pmfs.parquet")


def _idx(sid, games, status="FORECAST"):
    return {"slate_date": DAY.isoformat(), "snapshot_id": sid, "status": status, "games": games}


@pytest.fixture(autouse=True)
def _shadow(monkeypatch):
    monkeypatch.setenv("CBB_GAME_MODEL", "SHADOW")


def test_saved_requires_index_line_and_both_saved_files(tmp_path):
    _save(tmp_path, "F1", ["G-a", "G-b", "G-c"], ["G-a", "G-c"])      # G-b: player PMFs but no game PMF
    _save(tmp_path, "F2", ["G-d"], ["G-d"])                           # partial: never indexed
    _save(tmp_path, "F3", ["G-e"], ["G-e"])                           # indexed NO_FORECAST_DUE
    life = _life(tmp_path, [_idx("F1", ["G-a", "G-b", "G-c", "G-x"]), _idx("F3", ["G-e"], "NO_FORECAST_DUE")])
    # G-x requested by F1 but absent from its saved files -> not saved
    assert L.saved_forecast_games(life, DAY) == {"G-a", "G-c"}


def test_saved_skips_snapshot_whose_files_are_missing(tmp_path):
    life = _life(tmp_path, [_idx("F9", ["G-a"])])                    # index line, directory gone
    assert L.saved_forecast_games(life, DAY) == set()


def test_game_layer_off_needs_only_player_pmfs(tmp_path, monkeypatch):
    monkeypatch.setenv("CBB_GAME_MODEL", "OFF")
    _save(tmp_path, "F1", ["G-a"])
    assert L.saved_forecast_games(_life(tmp_path, [_idx("F1", ["G-a"])]), DAY) == {"G-a"}


def _slate(ids_cut):
    return pd.DataFrame({"canonical_game_id": [g for g, _ in ids_cut],
                         "cutoff": [pd.Timestamp(c) for _, c in ids_cut]})


def _plan_env(monkeypatch, games, affected, rw="ENABLED"):
    monkeypatch.setattr(L.ST, "current", lambda root: {"x": 1})
    monkeypatch.setattr(L, "slate", lambda st, day, now: games)
    monkeypatch.setattr(L, "rotowire_state", lambda life: rw)
    monkeypatch.setattr(L, "availability_changes",
                        lambda life, g, now: (list(affected), {a: ["P1"] for a in affected}))


def test_plan_queues_missing_first_then_changed_saved_each_by_cutoff(tmp_path, monkeypatch):
    games = _slate([("G-1", "2026-12-06T16:00Z"), ("G-2", "2026-12-06T17:00Z"), ("G-3", "2026-12-06T18:00Z"),
                    ("G-4", "2026-12-06T19:00Z")])
    _save(tmp_path, "F1", ["G-1", "G-3"], ["G-1", "G-3"])
    life = _life(tmp_path, [_idx("F1", ["G-1", "G-3"])])
    _plan_env(monkeypatch, games, affected=["G-3", "G-1", "G-4"])
    p = L.refresh_plan(life, life.now())
    assert p["missing"] == ["G-2", "G-4"]
    assert p["reforecast"] == ["G-1", "G-3"]                          # changed AND saved; G-4 already in missing
    assert p["queue"] == ["G-2", "G-4", "G-1", "G-3"]


def test_plan_without_availability_source_still_queues_missing(tmp_path, monkeypatch):
    games = _slate([("G-1", "2026-12-06T16:00Z"), ("G-2", "2026-12-06T17:00Z")])
    _plan_env(monkeypatch, games, affected=["G-1"], rw="DISABLED")
    p = L.refresh_plan(_life(tmp_path), pd.Timestamp("2026-12-06T15:00Z"))
    assert p["queue"] == ["G-1", "G-2"] and p["reforecast"] == []


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _run(monkeypatch, tmp_path, queue, pass_cost, batch=None, budget=None, status="FORECAST"):
    if batch is not None:
        monkeypatch.setenv(L.REFRESH_BATCH_ENV, str(batch))
    if budget is not None:
        monkeypatch.setenv(L.REFRESH_BUDGET_ENV, str(budget))
    clock = _Clock()
    monkeypatch.setattr(L, "refresh_plan", lambda life, now: {"queue": list(queue), "missing": list(queue),
                                                              "reforecast": [], "changed": {}, "rotowire": "ENABLED"})
    calls = []

    def fake_forecast(life, window, planned=None, plan_info=None, **kw):
        calls.append((list(planned), dict(plan_info)))
        clock.t += pass_cost(len(planned))
        return {"status": status if planned else "NO_FORECAST_DUE", "snapshot_id": f"F{len(calls)}", "games": list(planned),
                "games_forecast": len(planned), "players_forecast": 30 * len(planned), "pmfs_persisted": 1,
                "window": window}
    monkeypatch.setattr(L, "forecast", fake_forecast)
    return L.refresh_forecasts(_life(tmp_path), "10:00", clock=clock), calls


def test_passes_are_bounded_ordered_and_stop_at_budget(tmp_path, monkeypatch):
    q = [f"G-{i:02d}" for i in range(60)]
    rr, calls = _run(monkeypatch, tmp_path, q, lambda n: 234 + 15.9 * n, batch=24, budget=1200)
    # pass 1: 24 games, 615.6 s; pass 2: (1200 - 615.6 - 300) // 18 = 15 games, 472.5 s; then < 1 game fits
    assert [c[0] for c in calls] == [q[:24], q[24:39]]
    assert rr["deferred"] == q[39:] and rr["elapsed_sec"] <= 1200
    assert [c[1]["pass"] for c in calls] == [1, 2]
    m = L.merge_passes(rr)
    assert m["status"] == "FORECAST" and m["games_forecast"] == 39 and m["snapshot_ids"] == ["F1", "F2"]
    assert m["catchup"]["deferred"] == q[39:] and m["snapshot_id"] == "F2"


def test_slow_first_pass_prevents_a_second(tmp_path, monkeypatch):
    rr, calls = _run(monkeypatch, tmp_path, [f"G-{i}" for i in range(30)], lambda n: 900, batch=24, budget=1200)
    assert len(calls) == 1 and len(rr["deferred"]) == 6               # 300 s left < the 300 s fixed cost of any pass


def test_slower_than_estimated_passes_shrink_the_next(tmp_path, monkeypatch):
    # every pass costs 1.5x the estimate: pass 1 = 1098 s of a 2400 s budget; pass 2 = (1302 / 1.5 - 300) // 18 = 31
    rr, calls = _run(monkeypatch, tmp_path, [f"G-{i}" for i in range(80)], lambda n: 1.5 * (300 + 18 * n), batch=24,
                     budget=2400)
    assert [len(c[0]) for c in calls] == [24, 24] and rr["elapsed_sec"] <= 2400


def test_first_pass_always_runs_and_empty_queue_records_one_snapshot(tmp_path, monkeypatch):
    rr, calls = _run(monkeypatch, tmp_path, [], lambda n: 10)
    assert calls == [([], calls[0][1])] and rr["passes"][0]["status"] == "NO_FORECAST_DUE"
    assert L.merge_passes(rr)["status"] == "NO_FORECAST_DUE"


def test_blocked_pass_stops_the_refresh(tmp_path, monkeypatch):
    rr, calls = _run(monkeypatch, tmp_path, [f"G-{i}" for i in range(50)], lambda n: 10, batch=10, status="BLOCKED")
    assert len(calls) == 1 and len(rr["deferred"]) == 40


def test_missed_morning_20261206_shape_covers_the_slate_in_two_passes(tmp_path, monkeypatch):
    """12-06: the morning saved nothing; at the 10:00 ET refresh all 34 slate games lacked a saved forecast. With the
    measured cost (234 s + 15.9 s/game) the default plan saves the 24 nearest cutoffs in pass 1 (~10 min) and the other
    10 in pass 2 (~6.5 min), inside the 1200 s forecast budget."""
    q = [f"G-{i:02d}" for i in range(34)]
    rr, calls = _run(monkeypatch, tmp_path, q, lambda n: 234 + 15.9 * n)
    assert [len(c[0]) for c in calls] == [24, 10] and rr["deferred"] == []
    assert rr["elapsed_sec"] <= L.REFRESH_BUDGET_SEC


def test_merged_game_forecast_sums_passes_and_keeps_the_worst_status():
    m = L._merge_game_forecast([{"status": "COMPLETE", "games_due": 24, "game_pmfs": 24, "failed": 0},
                                {"status": "PARTIAL", "games_due": 10, "game_pmfs": 9, "failed": 1}])
    assert (m["status"], m["games_due"], m["game_pmfs"], m["failed"]) == ("PARTIAL", 34, 33, 1) and len(m["passes"]) == 2
    assert L._merge_game_forecast([{"status": "COMPLETE", "games_due": 3}]) == {"status": "COMPLETE", "games_due": 3}
