"""S14 WU0 TR terminal evaluator (AMENDMENT_TR_TERMINAL_20261206.json, owner-approved 2026-12-06, recorded in 9255aba before
any TR performance value was computed). Research only: reads production state / forecasts and the WU0 ledgers read-only;
writes only TR_EVAL_DIR (default qa/s14-20261202/tr_eval).

    s14_tr_evaluate.py run        trigger run (Droplet timer): ALREADY_DECIDED / DEFERRED / NOT_READY (counts only, no
                                  metric) / evaluate once -> evaluation.json, decision.json (written once, never overwritten)
    s14_tr_evaluate.py preflight  reconstruction plumbing check for the startup misses: verification booleans and hashes
                                  only (no prediction values, no outcomes, no metric) -> preflight.json

Population (unchanged): first 600 eligible finals after T0 (s14_tr_shadow.audit: season 2027, DI_VS_DI, tip > T0, final,
ordered by tip, game_id). Live test: dseT on genuine pre-tip pairs, s12_t.boot (date blocks, 2000 reps, seed 20261130),
pass iff hi < 0 and d <= 0. Reconstruction check (labeled): live pairs + S13 point-in-time reconstructions of the documented
startup misses in the population, same statistic and rule.
"""
import hashlib
import json
import lzma
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROD = Path(os.environ.get("TR_PROD", "/var/lib/sports-models/cbb-originator/prod"))
WU0 = Path(os.environ.get("WU0_DIR", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/wu0"))
OUTD = Path(os.environ.get("TR_EVAL_DIR", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/tr_eval"))
S12_T = Path(os.environ.get("S12_T", "/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp/s12_t.py"))
COLLECTOR = Path(os.environ.get("TR_COLLECTOR", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/scripts/s14_tr_shadow.py"))
S12_T_SHA = "6eb40c9a7aa13dc1b8e64af52b62ca0268b20cba3bec25cf9fb1bd12e6a92145"
COLLECTOR_SHA = "d8c3bbac663eb06ae4bb3b016418386dda7fab1d52dba0961749ab0b10253952"
AMENDMENT = "S14-WU0-TR-TERMINAL-AMENDMENT-20261206@9255aba"
CHALLENGER_ID = f"S13-TR-nu8-p2@e921801/s12_t.py:{S12_T_SHA[:12]}"
T0 = pd.Timestamp("2026-12-02T00:55:54Z")
N_POP = 600
GRACE_H = 72
NOT_FINAL_STATUSES = {"canceled", "cancelled", "postponed"}
# documented startup misses (FT0_CLOSEOUT.md s.1A; ft0c_reconcile.json): eligible games tipping 12-02 00:55:54Z..06:58:56Z
STARTUP_IDS = frozenset("""
G-04ff9f4cde0dffa9 G-05dfe62c47307bf7 G-1cc361557ef95518 G-2eb09f67a6cdc00c G-3b93fc21d0dbd4c6 G-6069cada6dc3633f
G-66155c5dbb83217d G-829130551f5185a5 G-8883f2b049609238 G-8cb9223152a31096 G-9df4d2b0d7e9a65f G-a27cd65c8a6376d9
G-a6029d74627295d5 G-aefa2f61803e83b3 G-bd3a3ff704e8b018 G-ccc9f51efe72688a G-daa5b84db7d66453 G-dc6bb47c27f748d0
G-e44ed444b6e85219 G-e91b43c23eb263e8 G-f36b998e6992d136 G-fe21918bb7e26285""".split())
PROD_WINDOWS_UTC = ("11:00", "13:30", "15:00", "18:00", "21:00", "23:00")      # block starts -35 .. +25 min


def now():
    return pd.Timestamp.now(tz="UTC")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def jl(p):
    return [json.loads(l) for l in Path(p).read_text().splitlines() if l.strip()] if Path(p).exists() else []


def log(rec):
    OUTD.mkdir(parents=True, exist_ok=True)
    with (OUTD / "runs.jsonl").open("a") as f:
        f.write(json.dumps({"at": now().isoformat(), **rec}, default=str, sort_keys=True) + "\n")
    print(json.dumps(rec, default=str)[:2000], flush=True)


def write_once(p, obj):
    """Create p exclusively (never overwrite); fsync."""
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(obj, indent=1, default=str, sort_keys=True)); f.flush(); os.fsync(f.fileno())


# ----------------------------------------------------------------------------------------------- pure logic (tested)
def in_production_window(t):
    m = t.hour * 60 + t.minute
    for w in PROD_WINDOWS_UTC:
        h, mm = map(int, w.split(":")); c = h * 60 + mm
        if any(c - 35 <= m + k * 1440 <= c + 25 for k in (-1, 0, 1)):
            return True
    return False


def cohort(e, status, t):
    """e: eligible games (game_id, tip, final) after T0; status: {game_id: (provider status, listed)}.
    Returns the registered population and whether it is fixed (amendment 'fixed_when')."""
    e = e.sort_values(["tip", "game_id"], kind="mergesort").reset_index(drop=True)
    fin = e[e.final.astype(bool)]
    if len(fin) < N_POP:
        return {"fixed": False, "reason": "FEWER_THAN_600_FINALS", "finals": int(len(fin)), "pop": list(fin.game_id), "i7": [], "waiting": []}
    pop = fin.head(N_POP); tip600 = pop.tip.iloc[-1]
    early_nonfinal = e[(e.tip <= tip600) & ~e.final.astype(bool)]
    waiting, i7, excluded = [], [], []
    for x in early_nonfinal.itertuples():
        st, listed = status.get(x.game_id, (None, True))
        if (str(st or "").strip().lower() in NOT_FINAL_STATUSES) or not bool(listed):
            excluded.append(x.game_id)
        elif t - x.tip > pd.Timedelta(hours=GRACE_H):
            i7.append(x.game_id)
        else:
            waiting.append(x.game_id)
    return {"fixed": not waiting, "reason": "FIXED" if not waiting else "EARLIER_GAMES_NOT_FINAL", "finals": int(len(fin)),
            "pop": list(pop.game_id), "tip600": tip600.isoformat(), "i7": i7, "waiting": waiting, "excluded_not_played": excluded}


def dse_total(inc_total, tr_total, home_pts, away_pts):
    y = np.asarray(home_pts, float) + np.asarray(away_pts, float)
    return (np.asarray(tr_total, float) - y) ** 2 - (np.asarray(inc_total, float) - y) ** 2


def gate(boot, days, x):
    b = boot(np.asarray(days), np.asarray(x, float))
    return {**b, "pass": bool(b["hi"] < 0 and b["d"] <= 0), "rule": "hi < 0 AND d <= 0"}


def decide(live_pass, recon_status, blockers):
    """recon_status in PASS / FAIL / UNVERIFIABLE."""
    if not live_pass:
        return "REJECTED_RETAIN_INCUMBENT"
    if recon_status != "PASS":
        return "INCONCLUSIVE_RETAIN_INCUMBENT"
    if blockers:
        return "BLOCKED_RETAIN_INCUMBENT"
    return "PASSED_ELIGIBLE_FOR_INTEGRATION_REVIEW"


def ledger_integrity(preds, outs, pop, state_scores):
    """preds / outs: ledger rows. Returns (pairs DataFrame, blockers dict, live-missing ids)."""
    bl = {}
    P = pd.DataFrame(preds) if preds else pd.DataFrame(columns=["game_id"])
    O = pd.DataFrame(outs) if outs else pd.DataFrame(columns=["game_id"])
    dup = sorted(set(P.game_id[P.game_id.duplicated()])) if len(P) else []
    late = sorted(P.loc[pd.to_datetime(P.predicted_at, utc=True, format="ISO8601") >= pd.to_datetime(P.scheduled_tip_utc, utc=True, format="ISO8601"), "game_id"]) if len(P) else []
    if dup or late:
        bl["I2"] = {"duplicate": dup, "predicted_at_not_before_tip": late}
    popset = set(pop)
    P = P[P.game_id.isin(popset)].drop_duplicates("game_id")
    P = P[~P.game_id.isin(late)]
    O = O[O.game_id.isin(popset)].drop_duplicates("game_id")
    missing = [g for g in pop if g not in set(P.game_id)]
    post = [g for g in missing if g not in STARTUP_IDS]
    if post:
        bl["I1"] = post
    d = P.merge(O, on="game_id", how="inner")
    if len(d):
        nr = sorted(d.loc[~d.incumbent_reproduced.astype(bool), "game_id"])
        if nr:
            bl["I3"] = nr
        mism = [g for g, h, a in zip(d.game_id, d.home_pts, d.away_pts) if state_scores.get(g) != (int(h), int(a))]
        if mism:
            bl["I4"] = mism
        bad = d[~np.isfinite(d[["inc_total", "tr_total", "home_pts", "away_pts"]].astype(float)).all(axis=1)]
        if len(bad):
            bl["I5"] = sorted(bad.game_id)
        cid = sorted(d.loc[d.challenger_id != CHALLENGER_ID, "game_id"])
        if cid:
            bl.setdefault("I6", {})["challenger_id"] = cid
    return d, bl, missing


# ----------------------------------------------------------------------------------------------- I/O
def increment_path(sv, scratch):
    """Plain increment.duckdb, or the packed .xz decompressed to scratch; verified against the manifest sha256."""
    v = PROD / "state" / "versions" / sv
    man = json.loads((v / "state_manifest.json").read_text())
    p = v / "increment.duckdb"
    if not p.exists():
        scratch.mkdir(parents=True, exist_ok=True)
        q = scratch / f"{sv}.duckdb"
        with lzma.open(v / "increment.duckdb.xz") as fi, open(q, "wb") as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        p = q
    return p, sha(p) == man["increment_sha256"]


def current_state():
    import duckdb
    sv = json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]
    c = duckdb.connect(str(PROD / "state" / "versions" / sv / "increment.duckdb"), read_only=True)
    try:
        c.execute("SET TimeZone = 'UTC'")
        e = c.execute("""select canonical_game_id game_id, scheduled_tip_utc tip, home_points is not null final, game_date_et,
                         home_points, away_points from flagship.games where season = 2027 and game_universe = 'DI_VS_DI'
                         and scheduled_tip_utc > ? order by scheduled_tip_utc, canonical_game_id""", [T0.to_pydatetime()]).df()
        s = c.execute("select canonical_game_id, status, listed_in_latest_schedule from metadata.prod_schedule").fetchall()
    finally:
        c.close()
    e["tip"] = pd.to_datetime(e.tip, utc=True)
    return sv, e, {g: (st, li) for g, st, li in s}


def load_boot():
    if sha(S12_T) != S12_T_SHA:
        raise RuntimeError("s12_t.py sha256 mismatch")
    sys.path.insert(0, str(S12_T.parent))
    import s12_t
    return s12_t.boot


def load_collector():
    if sha(COLLECTOR) != COLLECTOR_SHA:
        raise RuntimeError("s14_tr_shadow.py sha256 mismatch")
    sys.path.insert(0, str(COLLECTOR.parent))
    import s14_tr_shadow
    return s14_tr_shadow


def reconstruct(ids, tips):
    """S13 point-in-time walk with the collector's selection and code for the given startup-miss ids.
    Returns (rows, verification dict). Never writes outside OUTD/_scratch."""
    from cbb_platform.game import forecast as GF, params as GP, ratings as GR
    shadow = load_collector()
    fit_robust = shadow.load_fit_robust()
    gm = GP.game_model()
    rp = GR.RatingParams(**{k: gm["ratings"][k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry",
                                                          "lam_league", "carry_level", "carry_pace")})
    pri = GF.prior(2027)
    cols = ["snapshot_id", "game_id", "prediction_as_of", "home_team_id", "away_team_id", "neutral_site", "scheduled_tip_utc",
            "state_version", "training_cutoff_utc", "ratings_state_id", "top_down_home", "top_down_away"]
    rows, ver = [], {"state_sha_ok": {}, "no_snapshot": [], "snapshot_not_pretip": []}
    days = sorted({str(tips[g].tz_convert("America/New_York").date()) for g in ids})
    parts = [pd.read_parquet(f, columns=cols) for d in days for f in sorted((PROD / "ops" / "forecasts" / d).glob("F*/game_pmfs.parquet"))]
    g = pd.concat(parts) if parts else pd.DataFrame(columns=cols)
    g = g[g.game_id.isin(set(ids))].copy()
    g["tip"] = pd.to_datetime(g.scheduled_tip_utc, utc=True)
    g = g[pd.to_datetime(g.prediction_as_of, utc=True, format="ISO8601") < g.tip]
    g = g.sort_values("prediction_as_of").drop_duplicates("game_id")       # earliest pre-tip production snapshot per game
    ver["no_snapshot"] = sorted(set(ids) - set(g.game_id))
    scratch = OUTD / "_scratch"
    try:
        for (sv, cut), grp in g.groupby(["state_version", "training_cutoff_utc"]):
            p, ok = increment_path(sv, scratch)
            ver["state_sha_ok"][sv] = ok
            hist = GF.season_games(p, 2027)
            cut = pd.Timestamp(cut)
            r_inc = GR.fit(hist, cut, pri, rp)
            r_tr = fit_robust(hist, cut, pri, rp, shadow.NU, shadow.PASSES)
            neu = grp.neutral_site.astype("boolean").fillna(False).astype(bool).to_numpy()
            pi = r_inc.predict(grp.home_team_id.to_numpy(), grp.away_team_id.to_numpy(), neu)
            pt = r_tr.predict(grp.home_team_id.to_numpy(), grp.away_team_id.to_numpy(), neu)
            for i, x in enumerate(grp.itertuples()):
                rows.append({"game_id": x.game_id, "source": "RECONSTRUCTED", "production_snapshot_id": x.snapshot_id,
                             "production_prediction_as_of": str(x.prediction_as_of), "scheduled_tip_utc": x.tip.isoformat(),
                             "state_version": sv, "information_cutoff_utc": cut.isoformat(),
                             "incumbent_reproduced": bool(r_inc.meta["state_id"] == x.ratings_state_id
                                                          and abs(pi.exp_home.iloc[i] - x.top_down_home) < 1e-9),
                             "inc_total": float(x.top_down_home + x.top_down_away),
                             "tr_total": float(pt.exp_home.iloc[i] + pt.exp_away.iloc[i])})
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    ver["all_reproduced"] = bool(rows) and all(r["incumbent_reproduced"] for r in rows)
    ver["verified"] = bool(not ver["no_snapshot"] and ver["all_reproduced"] and all(ver["state_sha_ok"].values())
                           and len(rows) == len(set(ids)))
    return rows, ver


def busy():
    r = subprocess.run(["systemctl", "is-active", "-q", "cbb-originator-quotes.service"])
    return r.returncode == 0


# ----------------------------------------------------------------------------------------------- entry points
def run(t=None):
    t = t or now()
    OUTD.mkdir(parents=True, exist_ok=True)
    if (OUTD / "decision.json").exists():
        log({"status": "ALREADY_DECIDED"}); return "ALREADY_DECIDED"
    if in_production_window(t) or busy():
        log({"status": "DEFERRED", "reason": "production window or quotes service active"}); return "DEFERRED"
    sv, e, status = current_state()
    co = cohort(e[["game_id", "tip", "final"]], status, t)
    pred_ids = {r["game_id"] for r in jl(WU0 / "predictions.jsonl")}
    out_ids = {r["game_id"] for r in jl(WU0 / "outcomes.jsonl")}
    live_in_pop = [g for g in co["pop"] if g in pred_ids]
    unsettled = [g for g in live_in_pop if g not in out_ids]
    counts = {"state_version": sv, "finals": co["finals"], "population": len(co["pop"]), "live_predicted_in_pop": len(live_in_pop),
              "live_unsettled_in_pop": len(unsettled), "missing_live_in_pop": len(co["pop"]) - len(live_in_pop),
              "earlier_games_waiting": len(co["waiting"])}
    if not co["fixed"] or unsettled:
        log({"status": "NOT_READY", "reason": co["reason"] if not co["fixed"] else "LIVE_PREDICTIONS_NOT_SETTLED", **counts})
        return "NOT_READY"
    return evaluate(t, sv, e, co, counts)


def evaluate(t, sv, e, co, counts):
    blockers = {}
    try:
        boot = load_boot()
        load_collector()
    except RuntimeError as err:                                    # I6 frozen code changed: no decision, unit fails loudly
        log({"status": "ERROR_I6", "error": str(err), **counts})
        raise
    if co["i7"]:
        blockers["I7"] = co["i7"]
    fin = e.set_index("game_id")
    scores = {g: (int(fin.at[g, "home_points"]), int(fin.at[g, "away_points"])) for g in co["pop"]}
    d, bl, missing = ledger_integrity(jl(WU0 / "predictions.jsonl"), jl(WU0 / "outcomes.jsonl"), co["pop"], scores)
    blockers.update(bl)
    d["game_date_et"] = d.game_id.map(fin["game_date_et"]).astype(str).str[:10]
    d["dseT"] = dse_total(d.inc_total, d.tr_total, d.home_pts, d.away_pts)
    live = gate(boot, d.game_date_et.to_numpy(), d.dseT.to_numpy())
    rec_ids = [g for g in co["pop"] if g in STARTUP_IDS and g in set(missing)]
    if rec_ids:
        try:
            rec_rows, ver = reconstruct(rec_ids, {g: fin.at[g, "tip"] for g in rec_ids})
        except Exception as err:                                   # noqa: BLE001 -- cannot be verified -> INCONCLUSIVE
            rec_rows, ver = [], {"verified": False, "error": f"{type(err).__name__}: {err}"}
    else:
        rec_rows, ver = [], {"verified": True, "note": "no startup miss in population"}
    R = pd.DataFrame(rec_rows)
    if len(R):
        R["home_pts"] = R.game_id.map(lambda g: scores[g][0]); R["away_pts"] = R.game_id.map(lambda g: scores[g][1])
        R["game_date_et"] = R.game_id.map(fin["game_date_et"]).astype(str).str[:10]
        R["dseT"] = dse_total(R.inc_total, R.tr_total, R.home_pts, R.away_pts)
    if ver.get("verified"):
        comb = pd.concat([d.assign(source="LIVE")[["game_id", "source", "game_date_et", "dseT"]],
                          R[["game_id", "source", "game_date_et", "dseT"]] if len(R) else None])
        recon = gate(boot, comb.game_date_et.to_numpy(), comb.dseT.to_numpy())
        recon_status = "PASS" if recon["pass"] else "FAIL"
    else:
        recon, recon_status = None, "UNVERIFIABLE"
    decision = decide(live["pass"], recon_status, blockers)
    detail = {"amendment": AMENDMENT, "challenger_id": CHALLENGER_ID, "evaluated_at": t.isoformat(), "state_version": sv,
              "counts": counts, "cohort": {k: v for k, v in co.items() if k != "pop"}, "population_ids": co["pop"],
              "population_ids_sha": hashlib.sha256("\n".join(co["pop"]).encode()).hexdigest(),
              "live_missing_ids": missing, "reconstructed_ids": rec_ids,
              "live_rows": d[["game_id", "game_date_et", "inc_total", "tr_total", "home_pts", "away_pts", "dseT"]].assign(source="LIVE").to_dict("records"),
              "reconstructed_rows": R.to_dict("records") if len(R) else [], "reconstruction_verification": ver}
    dec = {"decision": decision, "amendment": AMENDMENT, "evaluated_at": t.isoformat(), "state_version": sv,
           "live_test": {**live, "n_pairs": int(len(d))}, "reconstruction_check": {"status": recon_status, **(recon or {}),
           "n_reconstructed": int(len(R))}, "integrity_blockers": blockers,
           "population_ids_sha": detail["population_ids_sha"],
           "code_sha256": {"s14_tr_evaluate.py": sha(__file__), "s14_tr_shadow.py": sha(COLLECTOR), "s12_t.py": sha(S12_T)}}
    write_once(OUTD / "evaluation.json", detail)
    write_once(OUTD / "decision.json", dec)
    log({"status": "DECIDED", "decision": decision})
    return decision


def preflight():
    """Reconstruction plumbing only: verification booleans / hashes. No prediction values, no outcomes, no metric."""
    sv, e, _ = current_state()
    tips = dict(zip(e.game_id, e.tip))
    ids = sorted(g for g in STARTUP_IDS if g in tips and bool(e.set_index("game_id").at[g, "final"]))
    rows, ver = reconstruct(ids, {g: tips[g] for g in ids})
    rep = {"at": now().isoformat(), "state_version": sv, "startup_finals": len(ids), "reconstructed": len(rows),
           "snapshots": sorted({r["production_snapshot_id"] for r in rows}), "state_versions": sorted({r["state_version"] for r in rows}),
           "all_pretip": all(pd.Timestamp(r["production_prediction_as_of"]) < pd.Timestamp(r["scheduled_tip_utc"]) for r in rows),
           "verification": ver, "note": "no prediction values, outcomes or metrics recorded"}
    (OUTD / "preflight.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(rep, default=str), flush=True)
    return rep


if __name__ == "__main__":
    OUTD.mkdir(parents=True, exist_ok=True)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        run()
    elif cmd == "preflight":
        preflight()
    else:
        raise SystemExit(f"unknown command {cmd}")
