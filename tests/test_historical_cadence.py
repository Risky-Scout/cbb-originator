"""FINAL-READINESS 2026-12-09 (owner-approved reporting-efficiency correction): the cumulative Performance / Game
Performance workbooks are built by the morning chain only (PREP: previous day, EXPORTS: today; historical="always",
also the CLI `lifecycle exports`). Quote wakes, both availability-refresh paths and the ET-day rollover pass
historical="recovery": DEFERRED_TO_MORNING before today's morning EXPORTS passed, REUSED after it, and exactly ONE
recovery rebuild per day and reason when a dated workbook is missing or its last build failed."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cbb_platform.prod import exports as EX, lifecycle as L, morning_stages as MS
from tests.test_prod_best_offer import CUT, _forecast
from tests.test_prod_exports import build_tree

DAY = "2026-11-04"
T0 = pd.Timestamp("2026-11-05T06:00Z")


@pytest.fixture(autouse=True)
def _game_off(monkeypatch):
    monkeypatch.setenv("CBB_GAME_MODEL", "OFF")


def _tree(tmp_path):
    tree = build_tree(tmp_path / "t", [], [])
    _forecast(tree["ops_root"], "F1", "2026-11-04T20:00:00+00:00", "G1", CUT.isoformat(), 11.0)
    return tree


def _daily(tree, now, historical, morning_done=False):
    return EX.daily(DAY, ops_root=tree["ops_root"], runs_root=tree["runs_root"], out_root=tree["out_root"],
                    history_db=None, state_root=None, labels=("TEST",), now=pd.Timestamp(now).isoformat(),
                    historical=historical, morning_done=morning_done)


def _count(monkeypatch, name="_performance"):
    calls = []
    real = getattr(EX, name)

    def spy(*a, **k):
        calls.append(a[0])
        return real(*a, **k)
    monkeypatch.setattr(EX, name, spy)
    return calls


def _out(tree) -> Path:
    return Path(tree["out_root"]) / DAY


def _receipt(tree) -> dict:
    return json.loads((_out(tree) / EX.HIST_RECEIPT).read_text())


# 1 before the morning EXPORTS: nothing is rebuilt, no Performance file appears ------------------------------------
def test_before_morning_exports_defers_and_writes_no_performance(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count(monkeypatch)
    r = _daily(tree, T0, "recovery", morning_done=False)
    assert calls == [] and r["historical"]["status"] == "DEFERRED_TO_MORNING"
    assert "performance" not in r and not (_out(tree) / EX.file_names(DAY)["performance"]).exists()
    assert not (_out(tree) / EX.HIST_RECEIPT).exists()
    assert r["grades"]["status"] == "WRITTEN" and "boards" in r                      # the rest of the wake still runs


# 2 after the morning EXPORTS: state changes / hours elapsed never trigger a rebuild ----------------------------------
def test_after_morning_exports_reuses_regardless_of_time_or_state(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count(monkeypatch)
    m = _daily(tree, T0, "always")                                                   # the morning EXPORTS build
    assert m["historical"] == {"status": "RECOMPUTED", "reason": "ALWAYS"} and len(calls) == 1
    assert _receipt(tree)["performance"]["status"] == "WRITTEN"
    for dt in (10, 61, 600):                                                         # minutes; former INTERVAL_ELAPSED
        r = _daily(tree, T0 + pd.Timedelta(minutes=dt), "recovery", morning_done=True)
        assert r["historical"]["status"] == "REUSED" and r["historical"]["recomputed_at"] == T0.isoformat()
        assert r["performance"]["status"] == "WRITTEN" and r["performance"]["reused"] is True
        assert r["grades"]["status"] == "WRITTEN"
        hist = {"historical", "performance", "game_performance"}                     # 6: every other output unchanged
        assert set(r) - hist == set(m) - hist and {"boards", "distributions", "grades"} <= set(r)
        assert {k: (r[k] or {}).get("status") for k in set(r) - hist if isinstance(r[k], dict)} == \
               {k: (m[k] or {}).get("status") for k in set(m) - hist if isinstance(m[k], dict)}
    assert len(calls) == 1
    assert not hasattr(EX, "HIST_ENV") and not hasattr(EX, "historical_due")         # interval / state triggers gone


# 3 a missing / failed workbook: exactly one recovery rebuild per day and reason, never retried -----------------------
def test_missing_performance_recovers_once_and_is_not_retried(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count(monkeypatch)
    _daily(tree, T0, "always")
    (_out(tree) / EX.file_names(DAY)["performance"]).unlink()
    r = _daily(tree, T0 + pd.Timedelta(minutes=10), "recovery", morning_done=True)
    assert len(calls) == 2 and r["historical"]["status"] == "RECOVERED"
    assert r["historical"]["reason"] == "PERFORMANCE_MISSING" and r["performance"]["status"] == "WRITTEN"
    att = _receipt(tree)["recovery_attempts"]["PERFORMANCE_MISSING"]
    assert att["started_at"] == att["finished_at"] and att["result"] == {"performance": "WRITTEN"}
    (_out(tree) / EX.file_names(DAY)["performance"]).unlink()                        # fails again the same day
    r = _daily(tree, T0 + pd.Timedelta(minutes=20), "recovery", morning_done=True)
    assert len(calls) == 2 and r["historical"]["status"] == "RECOVERY_EXHAUSTED"     # no second attempt
    assert r["performance"]["status"] == "RECOVERY_EXHAUSTED" and r["performance"]["last_status"] == "WRITTEN"
    assert "PERFORMANCE_MISSING" in r["historical"]["recovery_attempts"]
    _daily(tree, T0 + pd.Timedelta(minutes=30), "always")                            # operator `lifecycle exports`
    assert len(calls) == 3 and "PERFORMANCE_MISSING" in _receipt(tree)["recovery_attempts"]   # bound kept for the day


def test_failed_game_performance_rebuilds_only_it_once(tmp_path, monkeypatch):
    from cbb_platform.prod import game_exports as GX
    tree, perf = _tree(tmp_path), _count(monkeypatch)
    monkeypatch.setattr(EX, "_game_mode", lambda: True)
    games = []

    def gp(date, ops_root, out_dir, *a, **k):
        games.append(date)
        raise RuntimeError("synthetic game performance failure")
    monkeypatch.setattr(GX, "game_performance", gp)
    m = _daily(tree, T0, "always")
    assert m["game_performance"]["status"] == "FAILED" and len(perf) == 1 and len(games) == 1
    r = _daily(tree, T0 + pd.Timedelta(minutes=10), "recovery", morning_done=True)
    assert r["historical"]["reason"] == "GAME_PERFORMANCE_MISSING" and r["historical"]["status"] == "RECOVERED"
    assert len(games) == 2 and len(perf) == 1                                        # player Performance not rebuilt
    assert r["performance"]["reused"] is True and r["game_performance"]["status"] == "FAILED"
    r = _daily(tree, T0 + pd.Timedelta(minutes=20), "recovery", morning_done=True)
    assert len(games) == 2 and r["historical"]["status"] == "RECOVERY_EXHAUSTED"
    assert r["game_performance"]["status"] == "RECOVERY_EXHAUSTED" and r["game_performance"]["last_status"] == "FAILED"


def test_attempt_is_recorded_before_the_build_so_a_crash_is_not_retried(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    _daily(tree, T0, "always")
    (_out(tree) / EX.file_names(DAY)["performance"]).unlink()

    def boom(*a, **k):
        raise MemoryError("synthetic crash mid-build")
    monkeypatch.setattr(EX, "_performance", boom)
    with pytest.raises(MemoryError):
        _daily(tree, T0 + pd.Timedelta(minutes=10), "recovery", morning_done=True)
    assert "started_at" in _receipt(tree)["recovery_attempts"]["PERFORMANCE_MISSING"]
    r = _daily(tree, T0 + pd.Timedelta(minutes=20), "recovery", morning_done=True)  # boom would raise if called
    assert r["historical"]["status"] == "RECOVERY_EXHAUSTED"


def test_no_receipt_after_morning_is_one_bounded_recovery(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count(monkeypatch)
    r = _daily(tree, T0, "recovery", morning_done=True)
    assert r["historical"] == {"status": "RECOVERED", "reason": "NO_RECEIPT",
                               "recovery_attempts": _receipt(tree)["recovery_attempts"]} and len(calls) == 1
    assert _daily(tree, T0 + pd.Timedelta(minutes=10), "recovery", morning_done=True)["historical"]["status"] == "REUSED"


def test_unknown_mode_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        _daily(_tree(tmp_path), T0, "when_due")


# 4-6 lifecycle wiring ------------------------------------------------------------------------------------------------
def _life(tmp_path, now="2026-11-05T18:00Z"):
    return L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path, clock=lambda: pd.Timestamp(now),
                  history_db=Path("/nonexistent"))


def test_quote_wake_and_both_refresh_paths_use_recovery(tmp_path, monkeypatch):
    from cbb_platform.prod import quote_refresh as QR
    seen = []
    monkeypatch.setattr(QR, "run", lambda ctx, dry_run=False: {"requests": 0, "credits": 0, "receipts": 0})
    monkeypatch.setattr(L, "game_quotes_capture", lambda life, day: None)
    monkeypatch.setattr(L, "writer_priority_waiter", lambda life: None)
    monkeypatch.setattr(L, "health", lambda *a, **k: None)
    monkeypatch.setattr(L, "exports_for", lambda life, day, historical="always": seen.append(historical) or {})
    monkeypatch.setattr(L, "refresh_forecasts", lambda life, window: {"status": "NOTHING_TO_DO"})
    monkeypatch.setattr(L, "merge_passes", lambda rec: rec)
    monkeypatch.setattr(L.PC, "rotowire_source", lambda: "API")
    monkeypatch.setattr(L, "check_receipt", lambda rcpt, window, now: 1.0)
    life = _life(tmp_path)
    L.quotes(life)
    L.refresh(life, "10:00")
    rc = tmp_path / "rcpt.json"
    rc.write_text(json.dumps({"WINDOW": "13:00", "STATUS": "COMPLETE", "FINISHED_AT": "2026-11-05T17:59:00Z"}))
    L.availability_publish(life, "13:00", rc)
    L.exports_now(life)                                                              # CLI: explicit request
    assert seen == ["recovery", "recovery", "recovery", "always"]


def test_exports_for_passes_todays_morning_exports_status(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(EX, "daily", lambda date, **k: seen.append((date, k["historical"], k["morning_done"])) or {})
    life = _life(tmp_path)
    day = L.et_date(life.now())
    L.exports_for(life, day, historical="recovery")
    with MS.locked(life.ops_root, day) as p:
        p["EXPORTS"]["STATUS"] = MS.PASS
    L.exports_for(life, day, historical="recovery")
    L.exports_for(life, day)                                                          # morning / CLI: always
    assert seen == [(day.isoformat(), "recovery", False), (day.isoformat(), "recovery", True),
                    (day.isoformat(), "always", False)]


def test_morning_prep_and_exports_still_rebuild_unconditionally():
    import inspect
    src = inspect.getsource(MS)
    assert "L._brief(L.exports_for(life, day - timedelta(days=1)))" in src            # PREP: previous day, always
    assert "out = L._brief(L.exports_for(life, day))" in src                          # EXPORTS: today, always
    ok, why = MS._export_ok({"boards": {"status": "WRITTEN"}, "grades": {"status": "WRITTEN"},
                             "performance": {"status": "WRITTEN"}})
    assert ok and why is None
    ok, why = MS._export_ok({"boards": {"status": "WRITTEN"}, "grades": {"status": "WRITTEN"}})
    assert not ok and "performance=PERFORMANCE_MISSING" in why                         # _export_ok unchanged
