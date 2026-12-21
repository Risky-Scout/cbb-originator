"""Retention QA rule: a qa/<tree> referenced by an installed systemd unit is never deleted (2026-12-16 01:45Z the
rule removed qa/s12-20261201 while four enabled research timers still depended on it)."""
import os
from datetime import datetime, timedelta, timezone

from cbb_platform.prod import storage_retention as SR


def _old(p, days):
    t = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    for root, dirs, files in os.walk(p):
        for n in dirs + files:
            os.utime(os.path.join(root, n), (t, t))
    os.utime(p, (t, t))


def test_unit_referenced_qa_tree_is_kept(tmp_path, monkeypatch):
    b = tmp_path / "base"
    for name in ("s12-20261201", "old-unreferenced", "s12-20261201-extra"):
        (b / "qa" / name / "scripts").mkdir(parents=True)
        (b / "qa" / name / "scripts" / "x.py").write_text("x")
        _old(b / "qa" / name, 30)
    units = tmp_path / "units"
    units.mkdir()
    (units / "cbb-final-p4r-shadow.service").write_text(
        f"[Service]\nWorkingDirectory={b}/qa/s12-20261201\nEnvironment=PYTHONPATH={b}/qa/s12-20261201/scripts\n")
    (units / "unrelated.timer").write_text("[Timer]\nOnCalendar=daily\n")
    monkeypatch.setattr(SR, "UNIT_DIRS", (units,))
    P = SR.Paths(b, b / "prod", b / "staging" / "tmp" / "duckdb")
    planned = sorted(os.path.basename(i["path"]) for i in SR.plan_qa(P, datetime.now(timezone.utc)))
    assert planned == ["old-unreferenced", "s12-20261201-extra"]        # a name prefix is not a reference


def test_retain_marker_and_age_rules_unchanged(tmp_path, monkeypatch):
    b = tmp_path / "base"
    (b / "qa" / "marked").mkdir(parents=True)
    (b / "qa" / "marked" / "RETAIN.json").write_text("{}")
    (b / "qa" / "fresh").mkdir(parents=True)
    (b / "qa" / "fresh" / "f").write_text("x")
    _old(b / "qa" / "marked", 30)
    monkeypatch.setattr(SR, "UNIT_DIRS", (tmp_path / "none",))
    P = SR.Paths(b, b / "prod", b / "staging" / "tmp" / "duckdb")
    assert SR.plan_qa(P, datetime.now(timezone.utc)) == []
