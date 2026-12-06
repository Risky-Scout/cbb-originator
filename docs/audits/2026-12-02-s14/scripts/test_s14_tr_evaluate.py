"""Synthetic tests for s14_tr_evaluate.py (no real TR data). Run from the repo root:
    PYTHONPATH=. .venv/bin/python -B -m pytest -q -p no:cacheprovider docs/audits/2026-12-02-s14/scripts/test_s14_tr_evaluate.py
"""
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE), str(ROOT)]
import s14_tr_evaluate as EV  # noqa: E402

EV.S12_T = ROOT / "docs/audits/2026-12-01-s12/gsp/s12_t.py"
EV.COLLECTOR = HERE / "s14_tr_shadow.py"
T0 = EV.T0
STARTUP = sorted(EV.STARTUP_IDS)


def ts(s):
    return pd.Timestamp(s, tz="UTC") if not isinstance(s, pd.Timestamp) else s


# ------------------------------------------------------------------------------------------------ pure rules
@pytest.mark.parametrize("hm,exp", [("10:24", False), ("10:25", True), ("11:25", True), ("11:26", False), ("00:05", False),
                                    ("14:05", False), ("14:25", True), ("23:25", True), ("23:26", False), ("12:54", False),
                                    ("12:55", True), ("20:25", True), ("19:00", False)])
def test_production_windows(hm, exp):
    assert EV.in_production_window(ts(f"2026-12-17 {hm}")) is exp


def _elig(n_final, extra=()):
    rows = [{"game_id": f"G-{i:04d}", "tip": T0 + pd.Timedelta(hours=1 + i), "final": i < n_final} for i in range(n_final + 20)]
    rows += list(extra)
    return pd.DataFrame(rows)


def test_cohort_needs_600_finals():
    c = EV.cohort(_elig(599), {}, T0 + pd.Timedelta(days=60))
    assert not c["fixed"] and c["reason"] == "FEWER_THAN_600_FINALS" and c["finals"] == 599


def test_cohort_first_600_in_tip_then_id_order():
    e = _elig(620)
    tie = T0 + pd.Timedelta(hours=600)                       # same tip as G-0599: id order decides
    e = pd.concat([e, pd.DataFrame([{"game_id": "G-0000a", "tip": tie, "final": True}])]).sample(frac=1, random_state=1)
    c = EV.cohort(e, {}, T0 + pd.Timedelta(days=60))
    assert c["fixed"] and len(c["pop"]) == 600
    assert c["pop"][0] == "G-0000" and c["pop"][-1] == "G-0000a" and "G-0599" not in c["pop"]   # tie broken by game_id


def test_cohort_waits_for_earlier_nonfinal_then_cancelled_excluded_then_stale_is_i7():
    late = {"game_id": "G-late", "tip": T0 + pd.Timedelta(hours=300), "final": False}
    e = _elig(600, [late])
    t_soon = T0 + pd.Timedelta(hours=600) + pd.Timedelta(hours=1)
    c = EV.cohort(e, {}, ts(late["tip"]) + pd.Timedelta(hours=10))
    assert not c["fixed"] and c["waiting"] == ["G-late"]
    c = EV.cohort(e, {"G-late": ("cancelled", True)}, t_soon)
    assert c["fixed"] and c["excluded_not_played"] == ["G-late"] and not c["i7"]
    c = EV.cohort(e, {"G-late": ("scheduled", False)}, t_soon)
    assert c["fixed"] and c["excluded_not_played"] == ["G-late"]
    c = EV.cohort(e, {"G-late": ("scheduled", True)}, ts(late["tip"]) + pd.Timedelta(hours=73))
    assert c["fixed"] and c["i7"] == ["G-late"]


def test_decision_mapping():
    assert EV.decide(False, "PASS", {}) == "REJECTED_RETAIN_INCUMBENT"
    assert EV.decide(False, "PASS", {"I1": ["x"]}) == "REJECTED_RETAIN_INCUMBENT"
    assert EV.decide(True, "FAIL", {}) == "INCONCLUSIVE_RETAIN_INCUMBENT"
    assert EV.decide(True, "UNVERIFIABLE", {}) == "INCONCLUSIVE_RETAIN_INCUMBENT"
    assert EV.decide(True, "PASS", {"I3": ["x"]}) == "BLOCKED_RETAIN_INCUMBENT"
    assert EV.decide(True, "PASS", {}) == "PASSED_ELIGIBLE_FOR_INTEGRATION_REVIEW"


def test_dse_total():
    x = EV.dse_total([140.0], [150.0], [80], [70])          # y 150: tr exact, inc off by 10
    assert x.tolist() == [-100.0]


@pytest.fixture(scope="module")
def boot():
    return EV.load_boot()                                    # the frozen s12_t.boot (sha verified)


def test_gate_uses_frozen_boot_and_rule(boot):
    days = np.repeat([f"2026-12-{d:02d}" for d in range(3, 23)], 30)
    rng = np.random.default_rng(0)
    assert EV.gate(boot, days, rng.normal(-5, 20, len(days)))["pass"] is True
    assert EV.gate(boot, days, rng.normal(+5, 20, len(days)))["pass"] is False
    g = EV.gate(boot, days, rng.normal(-0.3, 30, len(days)))  # point <= 0 but interval covers 0
    assert g["d"] <= 0 and g["hi"] >= 0 and g["pass"] is False
    assert g["n"] == len(days)


def _pred(g, tip, inc=140.0, tr=141.0, **kw):
    return {"game_id": g, "scheduled_tip_utc": tip.isoformat(), "predicted_at": (tip - pd.Timedelta(hours=2)).isoformat(),
            "inc_total": inc, "tr_total": tr, "incumbent_reproduced": True, "challenger_id": EV.CHALLENGER_ID, **kw}


def test_ledger_integrity_blockers():
    tip = T0 + pd.Timedelta(hours=5)
    pop = ["G-a", "G-b", "G-c", "G-d", STARTUP[0], "G-e"]
    preds = [_pred("G-a", tip), _pred("G-a", tip), _pred("G-b", tip, incumbent_reproduced=False),
             _pred("G-c", tip, predicted_at=tip.isoformat()), _pred("G-d", tip, challenger_id="other")]
    outs = [{"game_id": g, "home_pts": 70, "away_pts": 70} for g in ("G-a", "G-b", "G-c", "G-d")]
    scores = {"G-a": (70, 70), "G-b": (70, 70), "G-c": (70, 70), "G-d": (71, 70)}
    d, bl, missing = EV.ledger_integrity(preds, outs, pop, scores)
    assert bl["I2"] == {"duplicate": ["G-a"], "predicted_at_not_before_tip": ["G-c"]}
    assert set(bl["I1"]) == {"G-c", "G-e"}                  # the startup miss is documented, not a blocker
    assert bl["I3"] == ["G-b"] and bl["I4"] == ["G-d"] and bl["I6"] == {"challenger_id": ["G-d"]}
    assert sorted(d.game_id) == ["G-a", "G-b", "G-d"] and STARTUP[0] in missing


# ------------------------------------------------------------------------------------------------ end to end (synthetic tree)
def _world(tmp, n_final=610, n_startup=3, unsettled=0, effect=-6.0, seed=3):
    rng = np.random.default_rng(seed)
    prod, wu0, out = tmp / "prod", tmp / "wu0", tmp / "tr_eval"
    sv = "S20261218T000000Z-synthetic"
    (prod / "state" / "versions" / sv).mkdir(parents=True); wu0.mkdir(); out.mkdir()
    (prod / "state" / "CURRENT.json").write_text(json.dumps({"state_version": sv}))
    games, preds, outs = [], [], []
    ids = STARTUP[:n_startup] + [f"G-{i:04d}" for i in range(n_final + 10 - n_startup)]
    for i, g in enumerate(ids):
        tip = T0 + pd.Timedelta(minutes=60 + i * 48)
        fin = i < n_final
        y = float(rng.normal(145, 15))
        h, a = (int(round(y / 2 + 3)), int(round(y / 2 - 3))) if fin else (None, None)
        games.append((g, 2027, "DI_VS_DI", tip.to_pydatetime(), str(tip.tz_convert("America/New_York").date()), h, a))
        if g in EV.STARTUP_IDS:
            continue
        inc = (h + a if fin else 145) + float(rng.normal(0, 14))
        tr = inc - 0.5 * (inc - (h + a if fin else 145)) if effect < 0 else inc + 0.5 * (inc - (h + a if fin else 145))
        preds.append(_pred(g, tip, inc=inc, tr=tr))
        if fin and not (590 <= i < 590 + unsettled):          # unsettled games inside the first 600
            outs.append({"game_id": g, "home_pts": h, "away_pts": a})
    c = duckdb.connect(str(prod / "state" / "versions" / sv / "increment.duckdb"))
    c.execute("create schema flagship; create schema metadata")
    c.execute("create table flagship.games (canonical_game_id varchar, season int, game_universe varchar, scheduled_tip_utc timestamptz, game_date_et date, home_points int, away_points int)")
    c.executemany("insert into flagship.games values (?,?,?,?,?,?,?)", games)
    c.execute("create table metadata.prod_schedule (canonical_game_id varchar, status varchar, listed_in_latest_schedule boolean)")
    c.executemany("insert into metadata.prod_schedule values (?,?,?)", [(g[0], "final" if g[5] is not None else "scheduled", True) for g in games])
    c.close()
    (wu0 / "predictions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in preds))
    (wu0 / "outcomes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in outs))
    return prod, wu0, out


@pytest.fixture
def world(tmp_path, monkeypatch):
    def make(**kw):
        prod, wu0, out = _world(tmp_path, **kw)
        monkeypatch.setattr(EV, "PROD", prod); monkeypatch.setattr(EV, "WU0", wu0); monkeypatch.setattr(EV, "OUTD", out)
        monkeypatch.setattr(EV, "busy", lambda: False)
        return out
    return make


T_RUN = ts("2026-12-30 00:05")


def _stub_recon(good=True, tr_shift=-3.0, raise_=False):
    def f(ids, tips):
        if raise_:
            raise RuntimeError("state version unreadable")
        rows = [{"game_id": g, "source": "RECONSTRUCTED", "incumbent_reproduced": good, "inc_total": 150.0,
                 "tr_total": 150.0 + tr_shift, "production_snapshot_id": "F-syn", "state_version": "S-syn",
                 "production_prediction_as_of": "x", "scheduled_tip_utc": tips[g].isoformat()} for g in ids]
        return rows, {"verified": good, "all_reproduced": good, "no_snapshot": []}
    return f


def test_not_ready_counts_only_and_no_metric(world, monkeypatch):
    out = world(n_final=599)
    monkeypatch.setattr(EV, "reconstruct", lambda *a: pytest.fail("reconstruction must not run before the trigger"))
    monkeypatch.setattr(EV, "gate", lambda *a: pytest.fail("no metric before the trigger"))
    assert EV.run(T_RUN) == "NOT_READY"
    r = json.loads((out / "runs.jsonl").read_text().splitlines()[-1])
    assert r["reason"] == "FEWER_THAN_600_FINALS" and r["finals"] == 599 and "dseT" not in json.dumps(r)
    assert not (out / "decision.json").exists()


def test_not_ready_until_live_predictions_settle(world, monkeypatch):
    out = world(unsettled=2)
    monkeypatch.setattr(EV, "gate", lambda *a: pytest.fail("no metric before the trigger"))
    assert EV.run(T_RUN) == "NOT_READY"
    r = json.loads((out / "runs.jsonl").read_text().splitlines()[-1])
    assert r["reason"] == "LIVE_PREDICTIONS_NOT_SETTLED" and r["live_unsettled_in_pop"] == 2


def test_deferred_in_production_window(world):
    world()
    assert EV.run(ts("2026-12-30 23:10")) == "DEFERRED"


def test_pass_end_to_end_once_only(world, monkeypatch):
    out = world()
    monkeypatch.setattr(EV, "reconstruct", _stub_recon())
    assert EV.run(T_RUN) == "PASSED_ELIGIBLE_FOR_INTEGRATION_REVIEW"
    dec = json.loads((out / "decision.json").read_text())
    assert dec["live_test"]["n_pairs"] == 597 and dec["reconstruction_check"]["n_reconstructed"] == 3
    assert dec["live_test"]["pass"] and dec["reconstruction_check"]["status"] == "PASS" and dec["integrity_blockers"] == {}
    ev = json.loads((out / "evaluation.json").read_text())
    assert len(ev["population_ids"]) == 600 and {r["source"] for r in ev["reconstructed_rows"]} == {"RECONSTRUCTED"}
    assert {r["source"] for r in ev["live_rows"]} == {"LIVE"}
    before = (out / "decision.json").read_bytes()
    assert EV.run(T_RUN) == "ALREADY_DECIDED" and (out / "decision.json").read_bytes() == before


def test_live_fail_retains(world, monkeypatch):
    world(effect=+6.0)
    monkeypatch.setattr(EV, "reconstruct", _stub_recon())
    assert EV.run(T_RUN) == "REJECTED_RETAIN_INCUMBENT"


def test_reconstruction_unverifiable_or_failing_is_inconclusive(world, monkeypatch, tmp_path):
    world()
    monkeypatch.setattr(EV, "reconstruct", _stub_recon(raise_=True))
    assert EV.run(T_RUN) == "INCONCLUSIVE_RETAIN_INCUMBENT"


def test_reconstruction_not_reproduced_is_inconclusive(world, monkeypatch):
    world()
    monkeypatch.setattr(EV, "reconstruct", _stub_recon(good=False))
    assert EV.run(T_RUN) == "INCONCLUSIVE_RETAIN_INCUMBENT"


def test_reconstruction_failing_gate_is_inconclusive(world, monkeypatch):
    out = world(n_startup=3)
    monkeypatch.setattr(EV, "reconstruct", _stub_recon(tr_shift=+400.0))   # huge labeled reconstructed losses
    assert EV.run(T_RUN) == "INCONCLUSIVE_RETAIN_INCUMBENT"
    dec = json.loads((out / "decision.json").read_text())
    assert dec["live_test"]["pass"] and dec["reconstruction_check"]["status"] == "FAIL"


def test_post_startup_missing_blocks_confirmation(world, monkeypatch):
    out = world()
    p = EV.WU0 / "predictions.jsonl"
    rows = [json.loads(l) for l in p.read_text().splitlines()]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows if r["game_id"] != "G-0100"))
    o = EV.WU0 / "outcomes.jsonl"
    o.write_text("".join(l + "\n" for l in o.read_text().splitlines() if "G-0100" not in l))
    monkeypatch.setattr(EV, "reconstruct", _stub_recon())
    assert EV.run(T_RUN) == "BLOCKED_RETAIN_INCUMBENT"
    assert json.loads((out / "decision.json").read_text())["integrity_blockers"]["I1"] == ["G-0100"]
