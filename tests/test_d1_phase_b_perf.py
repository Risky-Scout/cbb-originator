"""D-1 (2026-12-03): the vectorized pmf_evidence.from_run and game_quotes.closing return frames identical to the former
row-wise implementations (kept verbatim below as references)."""
import json

import numpy as np
import pandas as pd

from cbb_platform.prod import engine as ENG, game_quotes as GQ, pmf_evidence as PE


def _from_run_reference(run_dir, run_id, prediction_as_of, model_version, game_ids=None, engine_id=None):
    src = run_dir / "market_pmfs.parquet"
    mp = pd.read_parquet(src)
    if game_ids is not None:
        mp = mp[mp["game_id"].isin(set(game_ids))]
    aso = PE._iso(prediction_as_of)
    eid = ENG.attribute(engine_id, aso)
    out = []
    for r in mp.sort_values(["game_id", "player_id", "market"]).itertuples(index=False):
        pmf = np.asarray(r.pmf, dtype=float)
        PE.check(pmf, "")
        gl = getattr(r, "game_label", None)
        pl = getattr(r, "player_label", None)
        out.append(pd.DataFrame({"prediction_receipt_id": PE.receipt_id(run_id, r.game_id, r.player_id, r.market),
                                 "game_id": r.game_id, "player_id": r.player_id, "team_id": r.team_id, "stat": r.market,
                                 "prediction_as_of": aso, "model_version": model_version, "engine_id": eid,
                                 "outcome": np.arange(len(pmf), dtype=np.int64), "probability": pmf,
                                 "mean": float(r.projection), "run_id": run_id, "method": r.method,
                                 "game_label": gl if isinstance(gl, str) else r.game_id,
                                 "player_label": pl if isinstance(pl, str) else r.player_id}))
    return pd.concat(out, ignore_index=True)[PE.COLUMNS] if out else pd.DataFrame(columns=PE.COLUMNS)


def _market_pmfs(seed=7, games=5, players=6):
    rng = np.random.default_rng(seed)
    rows = []
    for g in range(games):
        for p in range(players):
            for m in ("PTS", "REB", "AST", "PRA", "FG3M"):
                k = int(rng.integers(3, 40))
                v = rng.random(k); v /= v.sum()
                rows.append({"game_id": f"G-{g:03d}", "player_id": f"P-{g}-{p}", "team_id": f"T-{g}-{p % 2}", "market": m,
                             "pmf": v, "projection": float(rng.random() * 20), "method": "SIM" if m != "FG3M" else "ANALYTIC",
                             "game_label": (f"A @ B {g}" if g % 2 else None), "player_label": (f"Player {p}" if p % 3 else None)})
    df = pd.DataFrame(rows)
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)          # unsorted input


def test_from_run_identical_to_reference(tmp_path):
    _market_pmfs().to_parquet(tmp_path / "market_pmfs.parquet", index=False)
    (tmp_path / "run_summary.json").write_text(json.dumps({"model_identity": {"engine_id": "E#1"}}))
    args = (tmp_path, "R-1", "2026-12-02T18:03:07Z", "MV1")
    for gids in (None, ["G-001", "G-003"]):
        new = PE.from_run(*args, game_ids=gids, engine_id="E#1")
        ref = _from_run_reference(*args, game_ids=gids, engine_id="E#1")
        pd.testing.assert_frame_equal(new, ref, check_dtype=True)
        assert new.equals(ref)


def test_from_run_empty_selection(tmp_path):
    _market_pmfs().to_parquet(tmp_path / "market_pmfs.parquet", index=False)
    out = PE.from_run(tmp_path, "R-1", "2026-12-02T18:03:07Z", "MV1", game_ids=["G-none"], engine_id="E#1")
    assert list(out.columns) == PE.COLUMNS and not len(out)


def test_from_run_still_refuses_bad_pmf(tmp_path):
    d = _market_pmfs()
    d.at[3, "pmf"] = np.array([0.5, 0.6])
    d.to_parquet(tmp_path / "market_pmfs.parquet", index=False)
    try:
        PE.from_run(tmp_path, "R-1", "2026-12-02T18:03:07Z", "MV1", engine_id="E#1")
    except PE.PMFEvidenceError:
        return
    raise AssertionError("an invalid PMF must be refused")


def _closing_reference(q, tips):
    tip = q["game_id"].map(lambda g: pd.Timestamp(tips[g]) if g in tips else pd.NaT)
    x = q[(q["collector_received_at"] < tip) & (tip - q["collector_received_at"] <= pd.Timedelta(minutes=GQ.CLOSE_WINDOW_MIN))]
    x = x.assign(_pt=x["point"].fillna(-9999.0)).sort_values("collector_received_at")
    return x.drop_duplicates(["game_id", "book", "market_type", "side", "_pt"], keep="last").drop(columns="_pt")


def test_closing_identical_to_reference():
    rng = np.random.default_rng(3)
    t0 = pd.Timestamp("2026-12-02T23:00:00Z")
    n = 4000
    q = pd.DataFrame({"game_id": rng.choice([f"G-{i}" for i in range(12)], n),
                      "book": rng.choice(["b1", "b2", "b3"], n), "market_type": rng.choice(["SPREAD", "GAME_TOTAL", "MONEYLINE"], n),
                      "side": rng.choice(["HOME", "AWAY", "OVER", "UNDER"], n),
                      "point": np.where(rng.random(n) < 0.2, np.nan, rng.integers(-10, 150, n) / 2),
                      "collector_received_at": t0 + pd.to_timedelta(rng.integers(-600, 120, n), unit="m")})
    tips = {f"G-{i}": (t0 + pd.Timedelta(minutes=10 * i)).isoformat() for i in range(10)}      # G-10, G-11 have no tip
    pd.testing.assert_frame_equal(GQ.closing(q, tips), _closing_reference(q, tips))


def test_closing_when_no_quoted_game_has_a_tip():
    """INC-20261206: Grades of 2026-12-05 had quotes but no frozen game evaluation (tips = {}); closing raised TypeError
    (datetime64 vs float NaN) and aborted the whole export. No tip -> no closing quote, nothing raised."""
    t0 = pd.Timestamp("2026-12-05T23:00:00Z")
    q = pd.DataFrame({"game_id": ["G-1", "G-2"], "book": ["b1", "b1"], "market_type": ["SPREAD", "SPREAD"],
                      "side": ["HOME", "AWAY"], "point": [-3.5, 3.5], "collector_received_at": [t0, t0]})
    for tips in ({}, {"G-9": t0.isoformat()}):
        out = GQ.closing(q, tips)
        assert len(out) == 0 and list(out.columns) == list(q.columns)   # (the per-row reference raises here too)


def _actuals_reference(ops_root, game_ids):
    want = set(game_ids)
    out = {}
    if not want:
        return out
    from pathlib import Path
    for p in sorted(Path(ops_root, "ticks").glob("*/actuals.parquet")):
        a = pd.read_parquet(p)
        a = a[a["game_id"].isin(want)]
        for r in a.to_dict(orient="records"):
            out.setdefault((r["game_id"], r["player_id"]), r)
    return out


def test_actuals_identical_to_reference(tmp_path):
    from cbb_platform.prod import market_exports as MX
    rng = np.random.default_rng(11)
    for t in range(9):                                     # overlapping games across ticks, re-settled duplicates
        d = tmp_path / "ticks" / f"T{t:02d}"
        d.mkdir(parents=True)
        g = [f"G-{i}" for i in rng.choice(12, 3, replace=False)]
        rows = [{"game_id": gg, "player_id": f"P-{gg}-{k}", "participation": "PLAYED" if k % 4 else "DNP",
                 "minutes": float(rng.integers(0, 40)), "act_PTS": float(rng.integers(0, 30)), "tick": t}
                for gg in g for k in range(6)]
        pd.DataFrame(rows).to_parquet(d / "actuals.parquet", index=False)
    for want in ([], ["G-1"], ["G-0", "G-3", "G-7", "G-99"], [f"G-{i}" for i in range(12)]):
        assert MX.actuals(tmp_path, want) == _actuals_reference(tmp_path, want)
    # a rewritten file (new mtime/size) is re-indexed, never served from a stale cache
    p = tmp_path / "ticks" / "T00" / "actuals.parquet"
    pd.DataFrame([{"game_id": "G-50", "player_id": "P-x", "participation": "PLAYED", "minutes": 30.0, "act_PTS": 9.0,
                   "tick": 0, "pad": "x" * 40}]).to_parquet(p, index=False)
    assert MX.actuals(tmp_path, ["G-50"]) == _actuals_reference(tmp_path, ["G-50"])
