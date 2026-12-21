"""CBB-PUBLIC-LEDGER-1 (prod/public_ledger.py) and its isolation inside the real publisher (web_publish.publish / main).

Release requirements (owner directive 2026-12-21): publication followed by a ledger-write failure; recovery through an
UNCHANGED retry; exactly-once recording; original publication timestamps; original executable prices; duplicate
prevention; missing / corrupted receipt handling; disk exhaustion and write failures; rollback and withdrawal; a failed
analytical record never withdraws or changes a valid website."""
import errno
import hashlib
import json
import os

import pandas as pd
import pytest

from cbb_platform.prod import exports as EX, public_contract as PUB, public_ledger as PL, public_pages as PG
from cbb_platform.prod import web_publish as WP
from tests import test_web_publish as TW

NOW = TW.NOW                                              # 2026-12-09T20:00Z; tips 19:00 / 21:00 ET -> cutoffs open


def _stage(tmp_path, gen, odds=-105, sides=True):
    tips = ["2026-12-09 19:00", "2026-12-09 21:00"]
    games = [TW._game(f"A{i} @ H{i}", t) for i, t in enumerate(tips)]
    props = [TW._prop(f"A{i} @ H{i}", t) for i, t in enumerate(tips)]
    pay = PUB.payload(games, props, pd.Timestamp(gen).isoformat(), TW.DAY)
    p2 = TW._pages(gen, TW.DAY, tips)
    for g in p2["games"]:
        for m in g["markets"]:
            m["model_side"] = "H -2.5" if sides else None
            m["market_best"]["odds"] = odds
    for q in p2["props"]["quoted"]:
        q["market"]["model_side"] = "P OVER 11.5" if sides else None
        q["market"]["market_best"] = {**q["market"]["market_best"], "odds": odds}
    PG.validate(p2)
    files = {"cbb_public_v1.json": json.dumps(pay, sort_keys=True), "index.html": PUB.render_html(pay), **PG.files(p2),
             "qa_receipt.json": json.dumps({"WIZARDOFODDS_ROW_QA": "PASS", "generated_at": pay["generated_at"],
                                            "pages_v2": {"PAGES_ROW_QA": "PASS"}})}
    exp = tmp_path / "exports"
    EX.activate_public(exp / TW.DAY, files, pay["generated_at"])
    return exp


@pytest.fixture()
def site(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
    monkeypatch.setenv(WP.MODE_ENV, "FULL")
    monkeypatch.setattr(WP, "redistribution_confirmed", lambda: True)
    web = tmp_path / "www" / "cbb"
    web.mkdir(parents=True)
    os.chmod(web, 0o755)
    ops = tmp_path / "ops"
    monkeypatch.setattr(WP.PC, "OPS_ROOT", ops)
    monkeypatch.setattr(WP, "WEB_ROOT", web)
    return web, ops


_REAL_PUBLISH = WP.publish


def _main(monkeypatch, exp, web, at):
    """One real publisher pass through main() (receipt + ledger), at a fixed clock."""
    monkeypatch.setattr(WP, "publish", lambda: _REAL_PUBLISH(pd.Timestamp(at), export_root=exp, web_root=web))
    return WP.main(["publish"])


def _ledger(ops):
    return PL.read(ops / "publish" / PL.FILE)


def _receipts(ops):
    out = []
    p = ops / "publish" / WP.RECEIPTS
    for x in (p.read_text().splitlines() if p.exists() else []):
        try:
            out.append(json.loads(x))
        except ValueError:
            pass
    return out


def _live_bytes(web):
    return (web / "current" / PG.DATA_FILE).read_bytes()


def _boom(exc):
    def f(*a, **k):
        raise exc
    return f


def test_only_model_sides_are_selections():
    p = TW._pages(NOW - pd.Timedelta(minutes=5), TW.DAY, ["2026-12-09 19:00"])
    p["props"]["quoted"] = []
    assert PL.selections(p) == []                                              # model_side None everywhere
    p["games"][0]["markets"][0]["model_side"] = "H -2.5"
    s = PL.selections(p)
    assert [(r["kind"], r["model_side"], r["market_best_odds"]) for r in s] == [("GAME", "H -2.5", -105)]


def test_publication_then_ledger_failure_then_unchanged_retry_recovers_exactly_once(site, tmp_path, monkeypatch):
    web, ops = site
    exp = _stage(tmp_path, NOW - pd.Timedelta(minutes=5))
    real = PL.record_live
    monkeypatch.setattr(PL, "record_live", _boom(OSError(errno.ENOSPC, "No space")))
    assert _main(monkeypatch, exp, web, NOW) == 0                              # publication exit code unchanged
    live = os.readlink(web / "current")
    r0 = _receipts(ops)[-1]
    assert r0["status"] == "PUBLISHED" and r0["public_ledger"]["status"] == "ERROR"
    assert "No space" in r0["public_ledger"]["error"] and _ledger(ops) == []
    before = _live_bytes(web)

    monkeypatch.setattr(PL, "record_live", real)                               # disk freed; next 10-min tick
    assert _main(monkeypatch, exp, web, NOW + pd.Timedelta(minutes=10)) == 0
    assert os.readlink(web / "current") == live and _live_bytes(web) == before  # website untouched throughout
    r1 = _receipts(ops)[-1]
    assert r1["status"] == "UNCHANGED" and r1["public_ledger"]["status"] == "RECORDED"
    ev = _ledger(ops)
    first = [e for e in ev if e["event"] == "FIRST_VISIBLE"]
    assert len(first) == 4 and ev[-1]["event"] == "VERSION_RECORDED"
    assert {e["published_at"] for e in ev} == {r0["at"]}                       # ORIGINAL publication time
    assert {e["published_at_source"] for e in ev} == {"PUBLISH_RECEIPT"}
    assert all(e["recorded_at"] != e["published_at"] for e in ev)
    assert {e["market_best_odds"] for e in first} == {-105}                    # prices of the published file
    assert {e["bundle_sha256"] for e in ev} == {hashlib.sha256(before).hexdigest()}

    n = len(_ledger(ops))
    for k in range(3):                                                         # later UNCHANGED ticks: no duplicates
        assert _main(monkeypatch, exp, web, NOW + pd.Timedelta(minutes=12 + 4 * k)) == 0
    assert len(_ledger(ops)) == n
    assert sum(r["status"] == "UNCHANGED" for r in _receipts(ops)) == 1         # the recovery receipt only, no spam


def test_new_version_records_only_changes_with_new_prices_and_its_own_time(site, tmp_path, monkeypatch):
    web, ops = site
    assert _main(monkeypatch, _stage(tmp_path, NOW - pd.Timedelta(minutes=5)), web, NOW) == 0
    t1 = NOW + pd.Timedelta(minutes=10)
    assert _main(monkeypatch, _stage(tmp_path, t1 - pd.Timedelta(minutes=2), odds=110), web, t1) == 0
    ev = _ledger(ops)
    changed = [e for e in ev if e["event"] == "OFFER_CHANGED"]
    assert len(changed) == 4 and {e["market_best_odds"] for e in changed} == {110}
    assert {e["published_at"] for e in changed} == {t1.isoformat()}
    assert {e["published_at_source"] for e in changed} == {"THIS_PASS"}
    assert {e["market_best_odds"] for e in ev if e["event"] == "FIRST_VISIBLE"} == {-105}   # never re-priced
    assert sum(e["event"] == "VERSION_RECORDED" for e in ev) == 2


def test_missed_version_is_recorded_before_its_successor_in_order(site, tmp_path, monkeypatch):
    web, ops = site
    real = PL.record_live
    monkeypatch.setattr(PL, "record_live", _boom(PermissionError("read-only")))
    assert _main(monkeypatch, _stage(tmp_path, NOW - pd.Timedelta(minutes=5)), web, NOW) == 0
    monkeypatch.setattr(PL, "record_live", real)
    t1 = NOW + pd.Timedelta(minutes=10)
    assert _main(monkeypatch, _stage(tmp_path, t1 - pd.Timedelta(minutes=2), odds=110), web, t1) == 0
    ev = _ledger(ops)
    marks = [e for e in ev if e["event"] == "VERSION_RECORDED"]
    assert [m["published_at_source"] for m in marks] == ["PUBLISH_RECEIPT", "THIS_PASS"]
    kinds = [e["event"] for e in ev]
    assert kinds.count("FIRST_VISIBLE") == 4 and kinds.count("OFFER_CHANGED") == 4
    assert kinds.index("OFFER_CHANGED") > max(i for i, k in enumerate(kinds) if k == "FIRST_VISIBLE")


def test_partial_append_is_completed_without_duplicates(site, tmp_path, monkeypatch):
    web, ops = site
    exp = _stage(tmp_path, NOW - pd.Timedelta(minutes=5))
    assert _main(monkeypatch, exp, web, NOW) == 0
    p = ops / "publish" / PL.FILE
    lines = p.read_bytes().splitlines(keepends=True)
    assert len(lines) == 5
    p.write_bytes(b"".join(lines[:2]) + lines[2][:17])                         # crash: 2 lines + a torn third
    assert _main(monkeypatch, exp, web, NOW + pd.Timedelta(minutes=10)) == 0  # index size mismatch -> full re-read
    ev = _ledger(ops)
    keys = [(e["event"], e.get("selection_key"), e.get("offer_key")) for e in ev]
    assert len(keys) == len(set(keys)) == 5 and ev[-1]["event"] == "VERSION_RECORDED"
    assert [e["event"] for e in ev].count("FIRST_VISIBLE") == 4


def test_corrupted_ledger_line_and_corrupted_or_missing_receipts(site, tmp_path, monkeypatch):
    web, ops = site
    (ops / "publish").mkdir(parents=True)
    (ops / "publish" / PL.FILE).write_bytes(b'{"not json\n')                    # corrupted line
    (ops / "publish" / WP.RECEIPTS).write_bytes(b"garbage\n")                   # corrupted receipt line
    exp = _stage(tmp_path, NOW - pd.Timedelta(minutes=5))
    assert _main(monkeypatch, exp, web, NOW) == 0
    r = _receipts(ops)[-1]
    assert r["public_ledger"]["status"] == "RECORDED" and r["public_ledger"]["skipped_lines"] == 1
    # missing receipts: an unrecorded retained version falls back to its directory time, and says so
    for f in (WP.RECEIPTS, PL.FILE, PL.INDEX):
        (ops / "publish" / f).unlink()
    assert _main(monkeypatch, exp, web, NOW + pd.Timedelta(minutes=10)) == 0
    assert {e["published_at_source"] for e in _ledger(ops)} == {"VERSION_DIR_MTIME"}


def test_disk_full_on_append_keeps_website_and_next_pass_records(site, tmp_path, monkeypatch):
    web, ops = site
    exp = _stage(tmp_path, NOW - pd.Timedelta(minutes=5))
    real_open = open

    def full(path, mode="r", *a, **k):
        if str(path).endswith(PL.FILE) and "a" in mode:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, mode, *a, **k)

    monkeypatch.setattr("builtins.open", full)
    assert _main(monkeypatch, exp, web, NOW) == 0
    monkeypatch.setattr("builtins.open", real_open)
    assert _receipts(ops)[-1]["public_ledger"]["status"] == "ERROR"
    live = _live_bytes(web)
    assert _main(monkeypatch, exp, web, NOW + pd.Timedelta(minutes=10)) == 0
    assert _live_bytes(web) == live
    assert [e["event"] for e in _ledger(ops)].count("VERSION_RECORDED") == 1


def test_rollback_and_withdrawal_are_recorded_as_visibility_changes(site, tmp_path, monkeypatch):
    web, ops = site
    assert _main(monkeypatch, _stage(tmp_path, NOW - pd.Timedelta(minutes=5)), web, NOW) == 0
    t1 = NOW + pd.Timedelta(minutes=10)
    assert _main(monkeypatch, _stage(tmp_path, t1 - pd.Timedelta(minutes=2), odds=110), web, t1) == 0
    real_rb, real_wd = WP.rollback, WP.withdraw
    monkeypatch.setattr(WP, "rollback", lambda: real_rb(web))
    monkeypatch.setattr(WP, "withdraw", lambda: {**real_wd(web), "at": (NOW + pd.Timedelta(minutes=20)).isoformat()})
    assert WP.main(["rollback"]) == 0
    ev = _ledger(ops)
    assert ev[-1]["kind_of_state"] == "LIVE_TRANSITION"
    assert [e["market_best_odds"] for e in ev if e["event"] == "OFFER_CHANGED"][-4:] == [-105] * 4
    n = len(ev)
    assert WP.main(["withdraw"]) == 0
    ev = _ledger(ops)
    assert [e["event"] for e in ev[n:]] == ["NOT_VISIBLE"] * 4 + ["VERSION_RECORDED"]
    assert ev[-1]["live_version"] == PL.UNAVAILABLE


def test_after_cutoff_absence_is_not_a_reversal():
    st = PL.empty()
    p = TW._pages(NOW - pd.Timedelta(minutes=5), TW.DAY, ["2026-12-09 19:00"])
    p["props"]["quoted"] = []
    p["games"][0]["markets"][0]["model_side"] = "H -2.5"
    for e in PL.events(st, p, "v1", "v1", "s", NOW.isoformat(), NOW.isoformat(), "THIS_PASS", "PUBLISHED_VERSION"):
        PL.apply(st, e)
    p2 = json.loads(json.dumps(p))
    p2["games"][0]["markets"][0]["model_side"] = None
    late = "2026-12-10T01:00:00+00:00"                                         # after the 23:00Z cutoff
    ev = PL.events(st, p2, "v2", "v2", "s", late, late, "THIS_PASS", "PUBLISHED_VERSION")
    assert [e["event"] for e in ev] == ["VERSION_RECORDED"]


def test_refusal_never_touches_the_ledger_and_ledger_error_keeps_exit_codes(monkeypatch):
    calls = []
    monkeypatch.setattr(WP, "enabled", lambda: True)
    monkeypatch.setattr(WP, "_receipt", lambda rec, ops: calls.append(("receipt", rec)))
    monkeypatch.setattr(WP, "ledger", lambda rec, ops: calls.append(("ledger", rec["status"])) or {"status": "ERROR"})
    monkeypatch.setattr(WP, "publish", lambda: {"status": "REFUSED", "reason": "NO_QA_ACTIVATED_SET"})
    assert WP.main(["publish"]) == 1 and [c[0] for c in calls] == ["receipt"]
    calls.clear()
    monkeypatch.setattr(WP, "publish", lambda: {"status": "PUBLISHED", "active_version": "v1", "at": "t"})
    assert WP.main(["publish"]) == 0 and [c[0] for c in calls] == ["ledger", "receipt"]
    calls.clear()
    monkeypatch.setattr(WP, "publish", lambda: {"status": "UNCHANGED", "active_version": "v1", "at": "t"})
    assert WP.main(["publish"]) == 0 and [c[0] for c in calls] == ["ledger", "receipt"]   # the error is receipted


def test_ledger_never_writes_into_the_website(site, tmp_path, monkeypatch):
    web, ops = site
    assert _main(monkeypatch, _stage(tmp_path, NOW - pd.Timedelta(minutes=5)), web, NOW) == 0
    assert not {p.name for p in web.rglob("*")} & {PL.FILE, PL.INDEX, PL.LOCK}
    assert {p.name for p in (ops / "publish").iterdir()} == {WP.RECEIPTS, PL.FILE, PL.INDEX, PL.LOCK}
