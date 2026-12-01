"""Golden-output equivalence of the production scoring path (repository stabilization gate, 2026-10-24).

A small, deterministic, CI-safe replay: the labeled synthetic FIXTURE history + 2026-27 increment + fixture quotes
(cbb_platform/prod/fixtures.py; never live data) -> run.daily on the frozen e1353e5 artifacts, 20,000 draws per game,
every path a temporary root. The golden file was written ONCE from the unchanged code at ca00d6a, before any cleanup:

    tests/fixtures/golden/prod_equivalence_v1.json

It pins: frozen model identity + artifact sha256, model inputs (P(play), minutes, all 7 stat means / dispersions), the
JM1 joint bank of every scored game (sha256 of the draws), every PREDICTION record (base-stat pmf projections, combo
projections from the same draws, quoted-line probabilities / push / fair price / edge) and the priced board.

Tolerance: on the platform that wrote the golden file the comparison is exact (bank sha256 equal, floats atol 1e-12).
On another platform (e.g. the Ubuntu CI runner) BLAS / libm last-bit differences are possible, so bank sha256 is not
required and floats use the documented tolerance below. Any other difference is a model change: STOP and revert.

    .venv/bin/python -m tests.test_prod_golden_equivalence --write    (refuses to overwrite an existing golden file)
"""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import config as PC, fixtures as FX, loader as LD, run as RN, state as ST

GOLDEN = Path(__file__).parent / "fixtures" / "golden" / "prod_equivalence_v1.json"
EXACT_ATOL = 1e-12
CROSS_PLATFORM_ATOL = {"inputs": 1e-9, "pmf": 1e-9, "draws": 2e-3}   # draws: combo projections from integer bank draws
INPUT_COLS = ["p_play", "min_mu", "min_sigma"] + [f"{s}_{k}" for s in PC.BASE_STATS for k in ("mu", "phi")]
PRED_NUM = ("projection", "p_play", "probability", "push_probability", "p_nonpush", "fair_decimal", "edge", "pmf_q75")
BOARD_NUM = ("Projection", "Line", "WinChance", "PushProbability", "FairPrice", "BestOdds", "Edge")


def _platform() -> str:
    return f"{sys.platform}-{platform.machine()}"


def _num(x):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else float(x)


def capture(work: Path) -> dict:
    """Run the production path on the fixture slate and return its comparable outputs (no run ids, no wall clock)."""
    work.mkdir(parents=True, exist_ok=True)
    hist = FX.synthetic_history(work / "history.duckdb")
    rows, meta = FX.increment_rows(hist)
    ST.update(rows, FX.SOURCE_CUTOFF, FX.FIXTURE_PROVIDER, meta["preseason_evidence"], work / "state",
              created_at=FX.SOURCE_CUTOFF + pd.Timedelta(minutes=5))
    q = FX.quotes_files(hist, meta, work / "quotes")
    r = RN.daily(FX.AS_OF, q, availability=FX.availability(meta), state_root=work / "state", history_db=hist,
                 ledger_path=work / "ledger.jsonl", run_root=work / "runs", sims=PC.SIMS, sync_log=work / "sync.jsonl",
                 odds_cache_root=work / "odds_cache", odds_collections=None, odds_ledger=work / "odds.jsonl",
                 odds_record=work / "odds_record.json")
    run_dir = next((work / "runs").iterdir())
    ident = LD.verify()
    mi = pd.read_parquet(run_dir / "model_inputs.parquet").sort_values(["game_id", "team_id", "player_id"])
    preds = []
    for line in open(work / "ledger.jsonl"):
        rec = json.loads(line)
        if rec["record_type"] != "PREDICTION":
            continue
        b = rec["body"]
        preds.append({"key": f"{b['game_id']}|{b['player_id']}|{b['market']}|{b['line']}|{b['side']}|{b['sportsbook']}",
                      "method": b["distribution_method"], "eligibility_state": b["eligibility_state"],
                      "bank_sha256": b["bank_sha256"], "model_version": b["model_version"],
                      **{k: _num(b[k]) for k in PRED_NUM}})
    board = pd.read_csv(run_dir / "board.csv").sort_values(["Game", "Player", "Bet", "Line"])
    return {
        "platform": _platform(),
        "identity": {k: ident[k] for k in ("model_version", "architecture", "jm1_final_version", "frozen_commit",
                                           "production_season", "training_through", "artifact_sha256")},
        "readiness_state": r["readiness_state"], "game_reasons": r["game_reasons"],
        "banks": {g: {"bank_sha256": v["bank_sha256"], "priced_players": v["priced_players"],
                      "corr_min_eig": v["corr_min_eig"]} for g, v in sorted(r["banks"].items())},
        "model_inputs": [{"key": f"{x.game_id}|{x.player_id}", **{c: _num(getattr(x, c)) for c in INPUT_COLS}}
                         for x in mi.itertuples(index=False)],
        "predictions": sorted(preds, key=lambda p: p["key"]),
        "board": [{"key": f"{x['Game']}|{x['Player']}|{x['Bet']}|{x['Sportsbook']}", "ModelVersion": x["ModelVersion"],
                   **{c: _num(x[c]) for c in BOARD_NUM}} for x in board.to_dict("records")],
    }


def _close(a, b, atol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= atol


def compare(got: dict, gold: dict) -> list[str]:
    same = got["platform"] == gold["platform"]
    tol = {k: EXACT_ATOL for k in CROSS_PLATFORM_ATOL} if same else CROSS_PLATFORM_ATOL
    bad = []
    for k in ("identity", "readiness_state", "game_reasons"):
        if got[k] != gold[k]:
            bad.append(k)
    if sorted(got["banks"]) != sorted(gold["banks"]):
        bad.append("banks: scored game set")
    for g, v in gold["banks"].items():
        w = got["banks"].get(g, {})
        if w.get("priced_players") != v["priced_players"] or not _close(w.get("corr_min_eig"), v["corr_min_eig"], tol["inputs"]):
            bad.append(f"banks[{g}]")
        if same and w.get("bank_sha256") != v["bank_sha256"]:
            bad.append(f"banks[{g}].bank_sha256")
    for part, cols, kind in (("model_inputs", INPUT_COLS, "inputs"), ("board", BOARD_NUM, None),
                             ("predictions", PRED_NUM, None)):
        gk, wk = [r["key"] for r in gold[part]], [r["key"] for r in got[part]]
        if gk != wk:
            bad.append(f"{part}: key set / order")
            continue
        for gr, wr in zip(gold[part], got[part]):
            for c in cols:
                t = tol[kind] if kind else tol["draws" if wr.get("method") == "BANK_DRAWS" or part == "board" else "pmf"]
                if not _close(wr[c], gr[c], t):
                    bad.append(f"{part}[{gr['key']}].{c}: {wr[c]} != {gr[c]}")
            for c in ("method", "eligibility_state", "model_version", "ModelVersion"):
                if c in gr and wr[c] != gr[c]:
                    bad.append(f"{part}[{gr['key']}].{c}")
            if same and "bank_sha256" in gr and wr["bank_sha256"] != gr["bank_sha256"]:
                bad.append(f"{part}[{gr['key']}].bank_sha256")
    return bad


def capture_incumbent(work: Path) -> dict:
    """The frozen-champion path: the 2026-11-22 rate_a2 and 2026-11-24 PTS compound promotions disabled (its stats keep the incumbent rate). The
    golden file pins this path exactly; the promotion's own effect is pinned by test_rate_a2_changes_only_its_stats."""
    from cbb_platform.prod import (context_adj as CX, dev_trend as DV, minutes_b1 as MB1, minutes_state as MS2, preseason_prior as PI,
                                   pts_compound as PTC, rate_a2 as RA2, tov_trend as TT)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(PI, "ENABLED", False)                   # 2026-11-26 PI2 preseason information state off
        mp.setattr(MS2, "ENABLED", False)                  # 2026-11-26 PS2 state-calibrated minutes draw off
        mp.setattr(MB1, "ENABLED", False)                  # S10 B1 minutes law off
        from cbb_platform.prod import inputs as IN, roster_coverage as RCV
        from cbb_platform.walkforward import role_rank as RRK
        mp.setattr(RRK, "ENABLED", False)                  # S10 B1 hash-free role rank off (frozen id-tiebreak rank)
        mp.setattr(RCV, "ENABLED", False)                  # S10 B1 ROSTER_COVERAGE_RISK disposition off
        mp.setattr(IN, "STATUS_LOGIT_DELTA", {})           # S10 B1 GTD logit shift off
        mp.setattr(IN, "CONFIRMED_UNAVAILABLE_ZERO", False)  # S11 owner amendment section 7 off (pinned below)
        from cbb_platform.prod import replacement_s12 as RS12
        mp.setattr(RS12, "ENABLED", False)                 # S12 R_RD replacement minutes off (pinned below)
        from cbb_platform.prod import dispersion_d5 as D5S
        mp.setattr(D5S, "ENABLED", False)                  # S10 Gate 5 D5 dispersion multiplier off
        mp.setattr(CX, "ENABLED", False)                   # 2026-11-25 OT1 + OC2 context off
        mp.setattr(DV, "ENABLED", False)                   # 2026-11-25 DV1 returning development off
        mp.setattr(RA2, "PARAMS", {})
        mp.setattr(PTC, "PHI_N", None)                     # 2026-11-24 P2 PTS family off: incumbent NB
        mp.setattr(TT, "ENABLED", False)                   # 2026-11-24 T1 TOV season trend off
        return capture(work)


@pytest.fixture(scope="module")
def captured(tmp_path_factory):
    return capture_incumbent(tmp_path_factory.mktemp("golden"))


@pytest.fixture(scope="module")
def captured_a2(tmp_path_factory):
    """Full production of the PRE-S10 promotions (RA2 / T1 / DV1 / PI2 / PTSC1 ...) with the S10 components off: these
    tests isolate those promotions; the S10 components are pinned by their own tests."""
    from tests.conftest import s10_incumbent
    with s10_incumbent():
        return capture(tmp_path_factory.mktemp("golden_a2"))


def test_golden_file_present_and_pinned_to_the_frozen_champion():
    gold = json.loads(GOLDEN.read_text())
    assert gold["identity"]["artifact_sha256"] == {k: v[1] for k, v in PC.ARTIFACTS.items()}
    assert gold["identity"]["frozen_commit"] == PC.FROZEN_COMMIT and gold["identity"]["model_version"] == PC.PRODUCTION_VERSION
    assert len(gold["banks"]) == 2 and len(gold["predictions"]) > 500 and len(gold["board"]) > 0
    assert {p["method"] for p in gold["predictions"]} >= {"BANK_MIXTURE_PMF", "BANK_DRAWS"}   # base stats + combos


def test_production_outputs_equal_the_golden_file(captured):
    bad = compare(captured, json.loads(GOLDEN.read_text()))
    assert not bad, f"{len(bad)} differences (a model change; STOP and revert): {bad[:20]}"


def test_capture_is_deterministic(captured, tmp_path):
    assert compare(capture_incumbent(tmp_path / "again"), captured) == []


def test_rate_a2_changes_only_its_stats(captured, captured_a2):
    """Promotion 2026-11-22 (prod.rate_a2): every model input equals the incumbent except the AST / FG3M / STL means."""
    from cbb_platform.prod import dev_trend as DV, rate_a2 as RA2, tov_trend as TT
    assert [r["key"] for r in captured_a2["model_inputs"]] == [r["key"] for r in captured["model_inputs"]]
    changed = {f"{s}_mu" for s in RA2.PARAMS} | ({"TOV_mu"} if TT.enabled() else set())      # + T1 (2026-11-24)
    changed |= {f"{s}_mu" for s in DV.DELTA} if DV.enabled() else set()                     # + DV1 (2026-11-25)
    from cbb_platform.prod import preseason_prior as PI
    changed |= {f"{s}_mu" for s in PI.STATS} if PI.enabled() else set()                    # + PI2 (2026-11-26)
    moved = set()
    for a, b in zip(captured_a2["model_inputs"], captured["model_inputs"]):
        for c in INPUT_COLS:
            if c in changed:
                if not _close(a[c], b[c], 1e-12):
                    moved.add(c)
            else:
                assert _close(a[c], b[c], 1e-12), (a["key"], c)
    assert moved == changed
    assert captured_a2["identity"] == captured["identity"] and captured_a2["game_reasons"] == captured["game_reasons"]


@pytest.fixture(scope="module")
def captured_a2_nop2(tmp_path_factory):
    from cbb_platform.prod import pts_compound as PTC
    from tests.conftest import s10_incumbent
    with pytest.MonkeyPatch.context() as mp, s10_incumbent():
        mp.setattr(PTC, "PHI_N", None)
        return capture(tmp_path_factory.mktemp("golden_a2_nop2"))


def test_pts_compound_changes_only_pts_and_its_combos(captured_a2, captured_a2_nop2):
    """Promotion 2026-11-24 (prod.pts_compound): model inputs identical; every prediction of a market that does not
    contain PTS is identical; PTS / PRA / PR / PA predictions move (shape) while the PTS projection is preserved."""
    on, off = captured_a2, captured_a2_nop2
    assert on["model_inputs"] == off["model_inputs"] and on["game_reasons"] == off["game_reasons"]
    po, pf = {p["key"]: p for p in on["predictions"]}, {p["key"]: p for p in off["predictions"]}
    assert po.keys() == pf.keys()
    moved = set()
    for k, a in po.items():
        mkt = k.split("|")[2]
        b = pf[k]
        if mkt in ("PTS", "PRA", "PR", "PA"):
            if any(not _close(a[c], b[c], 1e-12) for c in PRED_NUM):
                moved.add(mkt)
        else:
            assert all(_close(a[c], b[c], 1e-12) for c in PRED_NUM), (k, mkt)
    assert moved >= {"PTS"}
    for k, a in po.items():
        if k.split("|")[2] == "PTS" and "projection" in a:
            assert _close(a["projection"], pf[k]["projection"], 1e-6), k


if __name__ == "__main__":
    if "--write" not in sys.argv:
        sys.exit("usage: python -m tests.test_prod_golden_equivalence --write")
    if GOLDEN.exists():
        sys.exit(f"refusing to overwrite {GOLDEN}: the golden file is written once, from unchanged code")
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        out = capture(Path(d))
    GOLDEN.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(f"wrote {GOLDEN}: {len(out['predictions'])} predictions, {len(out['board'])} board rows, banks {list(out['banks'])}")


def test_s11_confirmed_unavailable_zero_changes_only_unavailable_p_play_and_minutes(tmp_path_factory):
    """S11 (owner amendment 2026-11-30 section 7): with CONFIRMED_UNAVAILABLE_ZERO on (everything else as the frozen
    champion path), the ONLY differences from the golden file are p_play / min_mu of confirmed-unavailable players -> 0."""
    from cbb_platform.prod import inputs as IN
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(IN, "CONFIRMED_UNAVAILABLE_ZERO", True)
        import tests.test_prod_golden_equivalence as me
        real = me.capture
        def cap(work):
            with pytest.MonkeyPatch.context() as m2:
                m2.setattr(IN, "CONFIRMED_UNAVAILABLE_ZERO", True)
                return real(work)
        mp.setattr(me, "capture", cap)
        got = capture_incumbent(tmp_path_factory.mktemp("golden_s11"))
    bad = compare(got, json.loads(GOLDEN.read_text()))
    assert bad, "the fixture has confirmed-unavailable players: section 7 must change them"
    for b in bad:
        assert b.endswith(("].p_play: 0.0 != " + b.split("!= ")[-1], )) or "].min_mu: 0.0 != " in b, b
        assert b.split("].")[1].split(":")[0] in ("p_play", "min_mu"), b


def test_s12_replacement_changes_only_minutes_of_teammates_of_confirmed_absences(tmp_path_factory):
    """S12 R_RD on top of S11: relative to the S11 run, model inputs differ only in min_mu / p_play (teammates of a
    confirmed-unavailable rotation player); the confirmed-unavailable rows stay at zero."""
    from cbb_platform.prod import inputs as IN, replacement_s12 as RS12
    import tests.test_prod_golden_equivalence as me
    real = me.capture
    runs = {}
    for tag, on in (("s11", False), ("s12", True)):
        with pytest.MonkeyPatch.context() as mp:
            def cap(work, on=on):
                with pytest.MonkeyPatch.context() as m2:
                    m2.setattr(IN, "CONFIRMED_UNAVAILABLE_ZERO", True)
                    m2.setattr(RS12, "ENABLED", on)
                    return real(work)
            mp.setattr(me, "capture", cap)
            runs[tag] = capture_incumbent(tmp_path_factory.mktemp(f"golden_{tag}"))
    a, b = runs["s11"]["model_inputs"], runs["s12"]["model_inputs"]
    assert [r["key"] for r in a] == [r["key"] for r in b]
    changed = set()
    for ra, rb in zip(a, b):
        for c in INPUT_COLS:
            if not _close(rb[c], ra[c], EXACT_ATOL):
                assert c in ("min_mu", "p_play"), (ra["key"], c)
                changed.add(ra["key"])
                if c == "min_mu":
                    assert rb[c] >= ra[c] - 1e-9                    # redistribution only adds minutes
    for rb in b:
        if rb.get("p_play") == 0.0 and rb["key"] in changed:
            raise AssertionError(f"a zeroed row was changed: {rb['key']}")
