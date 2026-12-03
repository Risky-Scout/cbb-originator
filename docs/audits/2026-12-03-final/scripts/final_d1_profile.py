"""Defect D-1 read-only profile (Droplet, /var/lib/sports-models mounted read-only; outputs to D1_OUT under the QA root).
    final_d1_profile.py exports DAY NOW_ISO    cProfile of prod.exports.daily (GX.freeze patched out: write-once ops files)
    final_d1_profile.py pmfev SNAPSHOT_DIR      from_run + write timing on the market_pmfs reconstructed from a snapshot
"""
import cProfile, io, json, os, pstats, sys, time
from pathlib import Path
import numpy as np, pandas as pd

OUT = Path(os.environ["D1_OUT"]); OUT.mkdir(parents=True, exist_ok=True)
PROD = Path("/var/lib/sports-models/cbb-originator/prod")


def prof(fn, tag):
    pr = cProfile.Profile(); t = time.time(); pr.enable(); r = fn(); pr.disable(); sec = time.time() - t
    s = io.StringIO(); st = pstats.Stats(pr, stream=s); st.sort_stats("cumulative").print_stats(60)
    s2 = io.StringIO(); pstats.Stats(pr, stream=s2).sort_stats("tottime").print_stats(30)
    (OUT / f"{tag}_cum.txt").write_text(s.getvalue()); (OUT / f"{tag}_tot.txt").write_text(s2.getvalue())
    pr.dump_stats(str(OUT / f"{tag}.pstats"))
    return r, sec


def exports(day, now):
    from cbb_platform.prod import exports as EX, game_exports as GX, history_extract as HX
    GX.freeze = lambda *a, **k: {"status": "PROFILE_SKIPPED"}
    hdb = HX.resolve()
    r, sec = prof(lambda: EX.daily(day, ops_root=PROD / "ops", runs_root=PROD / "runs", out_root=OUT / "exports",
                                   history_db=hdb, state_root=PROD / "state", now=pd.Timestamp(now)), "exports")
    brief = {k: (v if isinstance(v, (int, float, str, type(None))) else str(type(v))) for k, v in (r or {}).items()}
    json.dump({"day": day, "now": now, "sec": round(sec, 1), "brief": brief}, open(OUT / "exports_summary.json", "w"), indent=1, default=str)
    print(json.dumps({"exports_sec": round(sec, 1)}))


def pmfev(sdir, ngames="20"):
    """Old (release) vs candidate (D1_CAND/pmf_evidence.py) from_run on the market_pmfs reconstructed from a snapshot's
    compact PMFs, restricted to the first NGAMES games (the 1,400M research cap; production runs at MemoryMax 3200M)."""
    import importlib.util
    from cbb_platform.prod import pmf_evidence as PE
    spec = importlib.util.spec_from_file_location("pe_cand", os.environ["D1_CAND"] + "/pmf_evidence.py")
    PC2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(PC2)
    sdir = Path(sdir); c = PE.read_compact(sdir / PE.FILE)
    games = sorted(c.game_id.unique())[: int(ngames)]; c = c[c.game_id.isin(games)].reset_index(drop=True)
    mp = pd.DataFrame({"game_id": c.game_id, "player_id": c.player_id, "team_id": c.team_id, "market": c.stat,
                       "pmf": [np.r_[np.zeros(int(m)), np.asarray(v, float)] for m, v in zip(c.support_min, c.probabilities)],
                       "projection": c["mean"], "method": c.method, "game_label": c.game_label, "player_label": c.player_label})
    run_id, aso, mv, eid = c.run_id.iloc[0], c.prediction_as_of.iloc[0], c.model_version.iloc[0], c.engine_id.iloc[0]
    rd = OUT / "fake_run"; rd.mkdir(exist_ok=True); mp.to_parquet(rd / "market_pmfs.parquet", index=False); del c
    t = time.time(); old = PE.from_run(rd, run_id, aso, mv, None, engine_id=eid); s_old = time.time() - t
    t = time.time(); w = PE.write(OUT / "pe_old.parquet", old); s_w = time.time() - t
    t = time.time(); new = PC2.from_run(rd, run_id, aso, mv, None, engine_id=eid); s_new = time.time() - t
    ident = bool(new.equals(old)); dt = {k: (str(old[k].dtype), str(new[k].dtype)) for k in old.columns if old[k].dtype != new[k].dtype}
    print(json.dumps({"games": len(games), "pmfs": len(mp), "long_rows": len(old), "from_run_old_sec": round(s_old, 2),
                      "from_run_new_sec": round(s_new, 2), "write_sec": round(s_w, 2), "identical": ident, "dtype_diff": dt,
                      "old_mem_mb": round(old.memory_usage(deep=True).sum() / 1e6)}))


def comp(which, day, now):
    """One season-growing export component in its own process (memory-bounded), cProfiled; outputs under D1_OUT."""
    from cbb_platform.prod import exports as EX, history_extract as HX, market_exports as MX
    EX.MX = MX
    at = pd.Timestamp(now); out_dir = OUT / "exports" / day; out_dir.mkdir(parents=True, exist_ok=True)
    ops, st = PROD / "ops", PROD / "state"
    if which == "perf":
        fn = lambda: EX._performance(day, ops, out_dir, at)                                   # noqa: E731
    elif which == "gperf":
        from cbb_platform.prod import game_exports as GX
        names = EX.team_names(HX.resolve(), st)
        fn = lambda: GX.game_performance(day, ops, out_dir, lambda ids: EX._finals(st, ids), names,   # noqa: E731
                                         conf_of=lambda ids: EX._conference_flags(st, ids))
    elif which == "ggrades":
        names = EX.team_names(HX.resolve(), st); prior = EX.MX.prior_day(day)
        fn = lambda: EX.game_grades(prior, ops, st, names)                                    # noqa: E731
    elif which == "grades":
        prior = EX.MX.prior_day(day)
        fn = lambda: EX.MX.grades_tables(*EX.MX.graded_rows(ops, prior, at)[:1], prior, EX.MX.graded_rows(ops, prior, at)[1])  # noqa: E731
    r, sec = prof(fn, f"comp_{which}")
    json.dump(r, open(OUT / f"comp_{which}_result.json", "w"), sort_keys=True, default=str)
    if isinstance(r, (list, tuple)):
        import hashlib
        dig = []
        for x in r:
            if isinstance(x, pd.DataFrame):
                dig.append({"shape": list(x.shape), "cols": [str(c) for c in x.columns], "dtypes": [str(t) for t in x.dtypes],
                            "sha": hashlib.sha256(pd.util.hash_pandas_object(x.astype(str), index=True).values.tobytes()).hexdigest()})
            else:
                dig.append({"repr_sha": hashlib.sha256(repr(x).encode()).hexdigest()})
        json.dump(dig, open(OUT / f"comp_{which}_digest.json", "w"), indent=1)
    print(json.dumps({"component": which, "sec": round(sec, 1),
                      "status": (r or {}).get("status") if isinstance(r, dict) else type(r).__name__}, default=str))


if __name__ == "__main__":
    {"exports": lambda: exports(sys.argv[2], sys.argv[3]), "pmfev": lambda: pmfev(*sys.argv[2:4]), "comp": lambda: comp(*sys.argv[2:5])}[sys.argv[1]]()
