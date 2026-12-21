"""CBB-PUBLIC-LEDGER-1 (prod/public_ledger.py) and its isolation inside web_publish.main."""
import json

from cbb_platform.prod import public_ledger as PL, web_publish as WP


def _pay(prop_side="Jalen OVER 2.5", odds=118, game_side="Away +3", extra_prop=True):
    m = lambda side, ms, ln, odds: {"model_side": ms, "side": side, "line": ln, "model_probability": 0.56,  # noqa: E731
                                    "push_probability": 0.0, "devigged_probability": 0.49, "edge": 0.07, "ev": 0.08,
                                    "market_best": {"book": "Bovada", "odds": odds, "exp": 1797892976},
                                    "featured": {"book": "Bovada", "odds": odds, "valid_until": "2026-12-21T22:42:56Z"},
                                    "featured_status": "AFFILIATE"}
    quoted = [{"g": 0, "player": "Jalen", "team": "A", "stat": "AST", "market": m("OVER", prop_side, 2.5, odds)},
              {"g": 0, "player": "Neg", "team": "A", "stat": "PTS", "market": m("UNDER", None, 9.5, -110)},
              {"g": 0, "player": "Model only", "team": "A", "stat": "PTS", "market": None}]
    if not extra_prop:
        quoted = quoted[1:]
    return {"slate_date": "2026-12-21", "generated_at": "2026-12-21T20:00:00Z",
            "games": [{"matchup": "B @ A", "tip_et": "2026-12-21 19:00", "cutoff_utc": "2026-12-21T23:00:00+00:00",
                       "markets": [{**m("AWAY", game_side, 3.0, -105), "market": "Spread"},
                                   {**m("HOME", None, -3.0, -115), "market": "Spread"}]}],
            "props": {"games": [["B @ A 2026-12-21", "2026-12-21 19:00", "2026-12-21T23:00:00+00:00"]],
                      "quoted": quoted, "model_only": {"rows": [], "stats": []}}}


def test_only_model_sides_are_selections():
    s = PL.selections(_pay())
    assert [(r["kind"], r["model_side"]) for r in s] == [("GAME", "Away +3"), ("PROP", "Jalen OVER 2.5")]
    assert s[1]["matchup"] == "B @ A 2026-12-21" and s[1]["cutoff_utc"] == "2026-12-21T23:00:00+00:00"


def test_first_visible_change_reversal_and_retry_dedupe(tmp_path):
    ops = tmp_path / "ops"

    def pub(v, pay, at):
        d = tmp_path / "web" / "releases" / v
        d.mkdir(parents=True, exist_ok=True)
        (d / "cbb_public_v2.json").write_text(json.dumps(pay))
        return PL.record(ops, d, v, at)

    r1 = pub("v1", _pay(), "2026-12-21T20:05:00+00:00")
    assert r1["events"] == {"FIRST_VISIBLE": 2}
    assert pub("v1", _pay(), "2026-12-21T20:05:00+00:00")["events"] == {}            # retry of the same version
    assert pub("v2", _pay(), "2026-12-21T20:15:00+00:00")["events"] == {}            # unchanged content
    assert pub("v3", _pay(odds=125), "2026-12-21T20:25:00+00:00")["events"] == {"OFFER_CHANGED": 1}
    assert pub("v4", _pay(extra_prop=False), "2026-12-21T20:35:00+00:00")["events"] == {"NOT_VISIBLE": 1}
    r5 = pub("v5", _pay(odds=125), "2026-12-21T20:45:00+00:00")
    assert r5["events"] == {"OFFER_CHANGED": 1}
    ev = PL.read(ops / "publish" / PL.FILE)
    assert [e["event"] for e in ev] == ["FIRST_VISIBLE", "FIRST_VISIBLE", "OFFER_CHANGED", "NOT_VISIBLE",
                                        "OFFER_CHANGED"]
    assert ev[-1]["reappeared"] is True
    assert len({(e["event"], e["selection_key"], e["offer_key"], e["version"]) for e in ev}) == len(ev)
    assert all(e["bundle_sha256"] and e["published_at"] for e in ev)


def test_torn_trailing_line_is_skipped_and_sealed(tmp_path):
    ops = tmp_path / "ops"
    d = tmp_path / "rel" / "v1"
    d.mkdir(parents=True)
    (d / "cbb_public_v2.json").write_text(json.dumps(_pay()))
    (ops / "publish").mkdir(parents=True)
    (ops / "publish" / PL.FILE).write_text('{"event": "FIRST_VIS')                    # crash mid-write
    assert PL.record(ops, d, "v1", "2026-12-21T20:05:00+00:00")["events"] == {"FIRST_VISIBLE": 2}
    assert len(PL.read(ops / "publish" / PL.FILE)) == 2


def test_after_cutoff_absence_is_not_a_reversal(tmp_path):
    prior = PL.events([], _pay(), "v1", "s", "2026-12-21T20:05:00+00:00")
    later = PL.events(prior, _pay(extra_prop=False), "v2", "s", "2026-12-21T23:05:00+00:00")
    assert later == []                                     # past the 23:00Z cutoff: removal is expected, not reversal


def test_ledger_failure_never_reaches_publication(tmp_path):
    out = WP.ledger({"active_version": "missing", "at": "2026-12-21T20:05:00+00:00"}, tmp_path, tmp_path / "web")
    assert out["status"] == "ERROR" and "FileNotFoundError" in out["error"]


def test_main_records_ledger_only_after_published(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(WP, "enabled", lambda: True)
    monkeypatch.setattr(WP, "_receipt", lambda rec, ops: calls.append(("receipt", rec)))
    monkeypatch.setattr(WP, "ledger", lambda rec, ops: calls.append(("ledger", rec["status"])) or {"status": "X"})
    monkeypatch.setattr(WP, "publish", lambda: {"status": "PUBLISHED", "active_version": "v1", "at": "t"})
    assert WP.main(["publish"]) == 0
    assert calls[0] == ("ledger", "PUBLISHED") and calls[1][1]["public_ledger"] == {"status": "X"}
    calls.clear()
    monkeypatch.setattr(WP, "publish", lambda: {"status": "REFUSED", "reason": "NO_QA_ACTIVATED_SET"})
    assert WP.main(["publish"]) == 1
    assert [c[0] for c in calls] == ["receipt"]            # a refusal never writes the ledger
    calls.clear()
    monkeypatch.setattr(WP, "ledger", lambda rec, ops: {"status": "ERROR", "error": "boom"})
    monkeypatch.setattr(WP, "publish", lambda: {"status": "PUBLISHED", "active_version": "v1", "at": "t"})
    assert WP.main(["publish"]) == 0                       # ledger error: publication exit code unchanged
