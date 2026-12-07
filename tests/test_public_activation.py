"""FINAL-PUB 2026-12-07: the CBB_PUBLIC_DATA_CONTRACT_V1 files go live as one set (atomic symlink swap), only after
row-for-row QA passes; the previous set is kept for rollback."""
from __future__ import annotations

import json
import os

import pandas as pd

from cbb_platform.prod import exports as EX

T0 = "2026-12-07T20:40:12.595824+00:00"


def _files(tag):
    return {"cbb_public_v1.json": json.dumps({"v": tag}), "index.html": f"<!doctype html>{tag}",
            "qa_receipt.json": json.dumps({"WIZARDOFODDS_ROW_QA": "PASS", "tag": tag})}


def _live(out):
    d = out / EX.PUBLIC_DIR
    return {f: (d / f).read_text() for f in ("cbb_public_v1.json", "index.html", "qa_receipt.json")}


def test_activation_swaps_the_whole_set_and_keeps_previous(tmp_path):
    a = EX.activate_public(tmp_path, _files("A"), T0)
    assert a["activated"] and (tmp_path / EX.PUBLIC_DIR).is_symlink() and _live(tmp_path) == _files("A")
    b = EX.activate_public(tmp_path, _files("B"), pd.Timestamp(T0) + pd.Timedelta(minutes=10))
    assert b["previous_version"] == a["active_version"] and _live(tmp_path) == _files("B")
    c = EX.activate_public(tmp_path, _files("C"), pd.Timestamp(T0) + pd.Timedelta(minutes=20))
    names = sorted(p.name for p in EX._public_versions(tmp_path))
    assert names == sorted([b["active_version"], c["active_version"]])       # live + previous only
    for f in (tmp_path / EX.PUBLIC_DIR).iterdir():
        assert oct(f.stat().st_mode & 0o777) == "0o640"
    assert not list(tmp_path.glob("*.tmp"))


def test_identical_content_is_not_reactivated(tmp_path):
    a = EX.activate_public(tmp_path, _files("A"), T0)
    again = EX.activate_public(tmp_path, _files("A"), T0)
    assert again == {"active_version": a["active_version"], "activated": False}


def test_rollback_restores_previous_and_is_reversible(tmp_path):
    a = EX.activate_public(tmp_path, _files("A"), T0)
    b = EX.activate_public(tmp_path, _files("B"), pd.Timestamp(T0) + pd.Timedelta(minutes=10))
    r = EX.rollback_public(tmp_path)
    assert r == {"status": "ROLLED_BACK", "active_version": a["active_version"], "from_version": b["active_version"]}
    assert _live(tmp_path) == _files("A")
    assert EX.rollback_public(tmp_path)["active_version"] == b["active_version"]
    assert EX.rollback_public(tmp_path / "none")["status"] == "NO_PREVIOUS_VERSION"


def test_legacy_real_directory_is_adopted_once(tmp_path):
    d = tmp_path / EX.PUBLIC_DIR
    d.mkdir()
    for k, v in _files("OLD").items():
        (d / k).write_text(v)
    EX.activate_public(tmp_path, _files("NEW"), T0)
    assert d.is_symlink() and _live(tmp_path) == _files("NEW")
    assert EX.rollback_public(tmp_path)["status"] == "ROLLED_BACK" and _live(tmp_path) == _files("OLD")


def test_failed_row_qa_never_activates(tmp_path, monkeypatch):
    from cbb_platform.prod import public_contract as PUB
    EX.activate_public(tmp_path, _files("GOOD"), T0)
    monkeypatch.setattr(PUB, "qa_rows", lambda *a, **k: {"WIZARDOFODDS_ROW_QA": "FAIL", "mismatches": ["x"]})
    r = EX.public_contract(tmp_path, "2026-12-07", T0, [], None)
    assert r["status"] == "REJECTED_QA" and _live(tmp_path) == _files("GOOD")
    assert json.loads((tmp_path / EX.PUBLIC_REJECTED).read_text())["WIZARDOFODDS_ROW_QA"] == "FAIL"
    assert os.readlink(tmp_path / EX.PUBLIC_DIR).startswith("public.v")
