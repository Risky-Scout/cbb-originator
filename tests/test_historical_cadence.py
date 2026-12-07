"""FINAL-PUB 2026-12-07: forecasts before historical reporting. A 10-minute quote wake (historical="when_due") rebuilds
the cumulative Performance / Game Performance workbooks only when a dated workbook is missing, the promoted state
changed or the last rebuild is older than the interval; the morning EXPORTS stage / refreshes (historical="always")
always rebuild."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cbb_platform.prod import exports as EX, lifecycle as L
from tests.test_prod_best_offer import CUT, _forecast
from tests.test_prod_exports import build_tree

DAY = "2026-11-04"


@pytest.fixture(autouse=True)
def _game_off(monkeypatch):
    monkeypatch.setenv("CBB_GAME_MODEL", "OFF")
    monkeypatch.delenv(EX.HIST_ENV, raising=False)


def _tree(tmp_path):
    tree = build_tree(tmp_path / "t", [], [])
    _forecast(tree["ops_root"], "F1", "2026-11-04T20:00:00+00:00", "G1", CUT.isoformat(), 11.0)
    return tree


def _daily(tree, now, historical, state_root=None):
    return EX.daily(DAY, ops_root=tree["ops_root"], runs_root=tree["runs_root"], out_root=tree["out_root"],
                    history_db=None, state_root=state_root, labels=("TEST",), now=now, historical=historical)


def _count_perf(monkeypatch):
    calls = []
    real = EX._performance

    def spy(*a, **k):
        calls.append(a[0])
        return real(*a, **k)
    monkeypatch.setattr(EX, "_performance", spy)
    return calls


def test_quote_wake_reuses_the_last_rebuild_within_the_interval(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count_perf(monkeypatch)
    t0 = pd.Timestamp("2026-11-05T06:00Z")
    r1 = _daily(tree, t0.isoformat(), "when_due")
    assert r1["historical"] == {"status": "RECOMPUTED", "reason": "NO_RECEIPT"} and r1["performance"]["status"] == "WRITTEN"
    rc = json.loads((Path(tree["out_root"]) / DAY / EX.HIST_RECEIPT).read_text())
    assert rc["at"] == t0.isoformat() and rc["performance"]["status"] == "WRITTEN"
    r2 = _daily(tree, (t0 + pd.Timedelta(minutes=10)).isoformat(), "when_due")
    assert len(calls) == 1                                                # not rebuilt
    assert r2["historical"]["status"] == "REUSED" and r2["historical"]["reason"] == "UNCHANGED_WITHIN_INTERVAL"
    assert r2["performance"]["status"] == "WRITTEN" and r2["performance"]["reused"] is True
    assert r2["performance"]["recomputed_at"] == t0.isoformat()
    assert r2["boards"]["status"] == r1["boards"]["status"] and r2["grades"]["status"] == "WRITTEN"   # rest unchanged
    r3 = _daily(tree, (t0 + pd.Timedelta(minutes=61)).isoformat(), "when_due")
    assert len(calls) == 2 and r3["historical"] == {"status": "RECOMPUTED", "reason": "INTERVAL_ELAPSED"}


def test_always_rebuilds_and_interval_is_configurable(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count_perf(monkeypatch)
    t0 = pd.Timestamp("2026-11-05T06:00Z")
    _daily(tree, t0.isoformat(), "always")
    assert _daily(tree, (t0 + pd.Timedelta(minutes=1)).isoformat(), "always")["historical"]["reason"] == "ALWAYS"
    assert len(calls) == 2
    monkeypatch.setenv(EX.HIST_ENV, "120")
    assert _daily(tree, (t0 + pd.Timedelta(minutes=2)).isoformat(), "when_due")["historical"]["status"] == "REUSED"
    assert _daily(tree, (t0 + pd.Timedelta(minutes=4)).isoformat(), "when_due")["historical"]["status"] == "RECOMPUTED"


def test_missing_workbook_or_new_state_forces_a_rebuild(tmp_path, monkeypatch):
    tree, calls = _tree(tmp_path), _count_perf(monkeypatch)
    sr = tmp_path / "state"
    sr.mkdir()
    (sr / "CURRENT.json").write_text(json.dumps({"state_version": "S1"}))
    t0 = pd.Timestamp("2026-11-05T06:00Z")
    _daily(tree, t0.isoformat(), "when_due", state_root=sr)
    (sr / "CURRENT.json").write_text(json.dumps({"state_version": "S2"}))     # new finals promoted
    r = _daily(tree, (t0 + pd.Timedelta(minutes=10)).isoformat(), "when_due", state_root=sr)
    assert r["historical"]["reason"] == "STATE_CHANGED" and len(calls) == 2
    (Path(tree["out_root"]) / DAY / EX.file_names(DAY)["performance"]).unlink()
    r = _daily(tree, (t0 + pd.Timedelta(minutes=20)).isoformat(), "when_due", state_root=sr)
    assert r["historical"]["reason"] == "PERFORMANCE_MISSING" and len(calls) == 3


def test_failed_last_rebuild_or_game_workbook_missing_is_due(tmp_path, monkeypatch):
    out = tmp_path / "x"
    out.mkdir()
    at = pd.Timestamp("2026-11-05T06:00Z")
    (out / EX.file_names(DAY)["performance"]).write_bytes(b"x")
    rc = {"at": at.isoformat(), "state_version": None, "performance": {"status": "ABORTED_INTEGRITY"}}
    (out / EX.HIST_RECEIPT).write_text(json.dumps(rc))
    assert EX.historical_due(out, DAY, None, at)[:2] == (True, "PERFORMANCE_MISSING")
    rc["performance"] = {"status": "WRITTEN"}
    (out / EX.HIST_RECEIPT).write_text(json.dumps(rc))
    assert EX.historical_due(out, DAY, None, at + pd.Timedelta(minutes=5))[:2] == (False, "UNCHANGED_WITHIN_INTERVAL")
    assert EX.historical_due(out, DAY, None, at - pd.Timedelta(minutes=5))[:2] == (True, "INTERVAL_ELAPSED")   # clock skew
    monkeypatch.setenv("CBB_GAME_MODEL", "SHADOW")
    assert EX.historical_due(out, DAY, None, at + pd.Timedelta(minutes=5))[:2] == (True, "GAME_PERFORMANCE_MISSING")


def test_only_the_quote_wake_uses_when_due(tmp_path, monkeypatch):
    from cbb_platform.prod import quote_refresh as QR
    seen = []
    monkeypatch.setattr(QR, "run", lambda ctx, dry_run=False: {"requests": 0, "credits": 0, "receipts": 0})
    monkeypatch.setattr(L, "game_quotes_capture", lambda life, day: None)
    monkeypatch.setattr(L, "writer_priority_waiter", lambda life: None)
    monkeypatch.setattr(L, "health", lambda *a, **k: None)
    monkeypatch.setattr(L, "exports_for", lambda life, day, historical="always": seen.append(historical) or {})
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path, clock=lambda: pd.Timestamp("2026-11-05T18:00Z"),
                  history_db=Path("/nonexistent"))
    L.quotes(life)
    assert seen == ["when_due"]
