#!/usr/bin/env python3
"""FT-0 closeout reconciliation (read-only; writes only $FT_OUT). No outcome metric is computed.
A. TR (WU0) missing pre-tip predictions: startup window reconstruction from the state versions the collector saw at install
   (S20261201T224018Z at 06:59Z) and at 12:15Z (S20261202T083523Z); match to the current audit's missing ids; later misses.
B. The frozen FT-0 cohort of 45 settled DI-vs-DI games (tips 11-19 15:00Z .. 12-05 06:00Z, no game_pmfs row): per game, every
   forecast snapshot / index record / player run that names it, schedule first appearance and tip changes across state versions."""
import glob, json, os
import numpy as np, pandas as pd, duckdb
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
WU0 = "/var/lib/sports-models/cbb-originator/qa/s14-20261202/wu0"
T0 = pd.Timestamp("2026-12-02T00:55:54Z"); INSTALL = pd.Timestamp("2026-12-02T06:58:56Z")
jl = lambda p: [json.loads(l) for l in open(p) if l.strip()] if os.path.exists(p) else []
def games(sv, extra=""):
    """flagship.games of a state version; packed versions (increment.duckdb.xz) are decompressed to a disposable scratch file
    under $FT_OUT/_scratch and removed immediately after the read (the retained .xz is never modified)."""
    import lzma, shutil
    p = f"{PROD}/state/versions/{sv}/increment.duckdb"; tmp = None
    if not os.path.exists(p):
        os.makedirs(f"{OUT}/_scratch", exist_ok=True); tmp = f"{OUT}/_scratch/{sv}.duckdb"
        with lzma.open(p + ".xz") as fi, open(tmp, "wb") as fo: shutil.copyfileobj(fi, fo, 1 << 20)
        p = tmp
    c = duckdb.connect(p, read_only=True)
    try:
        c.execute("SET TimeZone = 'UTC'")
        return c.execute("select canonical_game_id game_id, scheduled_tip_utc tip, game_universe, home_points is not null final, home_team_id, away_team_id, game_date_et "
                         "from flagship.games where season = 2027" + extra).df()
    finally:
        c.close()
        if tmp: os.remove(tmp)
vers = sorted(os.listdir(f"{PROD}/state/versions"))
res = {}
# ---------------- A. TR
cur_sv = json.load(open(f"{PROD}/state/CURRENT.json"))["state_version"]
cur = games(cur_sv); cur["tip"] = pd.to_datetime(cur.tip, utc=True)
a = json.load(open(f"{WU0}/audit.json")); miss_now = a["missing_game_ids"]
P = {r["game_id"]: r for r in jl(f"{WU0}/predictions.jsonl")}; O = {r["game_id"] for r in jl(f"{WU0}/outcomes.jsonl")}
def elig(df): return df[(df.game_universe == "DI_VS_DI") & (pd.to_datetime(df.tip, utc=True) > T0)]
s_inst = elig(games("S20261201T224018Z-63f53a0eeb83")); s_1215 = elig(games("S20261202T083523Z-33429799ce40"))
for d in (s_inst, s_1215): d["tip"] = pd.to_datetime(d.tip, utc=True)
start_inst = s_inst[s_inst.tip <= INSTALL]
start_1215 = s_1215[s_1215.tip <= pd.Timestamp("2026-12-02T12:15:01Z")]
left = sorted(set(s_inst.game_id) - set(s_1215.game_id)); joined = sorted(set(s_1215.game_id) - set(s_inst.game_id))
e = elig(cur).sort_values(["tip", "game_id"]); fin = e[e.final.astype(bool)]; pop = fin.head(600)
first_pred = min(pd.Timestamp(r["predicted_at"]) for r in P.values())
rows = []
for g in sorted(set(start_inst.game_id) | set(miss_now) | set(left)):
    ci = cur[cur.game_id == g]
    rows.append({"game_id": g, "tip_at_install_state": str(s_inst.loc[s_inst.game_id == g, "tip"].iloc[0]) if g in set(s_inst.game_id) else None,
                 "tip_now": str(ci.tip.iloc[0]) if len(ci) else None, "universe_now": ci.game_universe.iloc[0] if len(ci) else "ABSENT",
                 "in_startup_23": g in set(start_inst.game_id), "in_missing_now": g in miss_now, "left_eligible_by_1215": g in left,
                 "final_now": bool(ci.final.iloc[0]) if len(ci) else None, "in_first600_now": g in set(pop.game_id), "predicted": g in P})
TR = pd.DataFrame(rows)
later = [g for g in miss_now if pd.Timestamp(cur.loc[cur.game_id == g, "tip"].iloc[0]) > INSTALL]
viol = [g for g, r in P.items() if pd.Timestamp(r["predicted_at"]) >= pd.Timestamp(r["scheduled_tip_utc"])]
# eligible games tipping after the first prediction run that are not predicted (should equal 0 except pending)
after = e[(e.tip > first_pred) & (e.tip <= pd.Timestamp(a["at"]))]
res["TR"] = {"audit_at": a["at"], "audit_state": a["state_version"], "current_state": cur_sv,
             "startup_window": [str(T0), str(INSTALL)], "startup_at_install_state": int(len(start_inst)),
             "startup_at_1215_state": int(len(start_1215)), "left_eligible_between": left, "joined_between": joined,
             "missing_now": len(miss_now), "missing_now_all_in_startup": bool(set(miss_now) <= set(start_inst.game_id)),
             "later_misses_after_install": later, "predicted_at_not_before_tip": viol, "first_prediction_at": str(first_pred),
             "eligible_tipped_after_first_prediction_until_audit": int(len(after)), "of_which_predicted": int(after.game_id.isin(P).sum()),
             "counts_now": {"eligible_finals": int(len(fin)), "population_so_far": int(len(pop)), "usable_pairs_in_population": int((pop.game_id.isin(P) & pop.game_id.isin(O)).sum()),
                            "predicted_not_yet_settled_in_population": int((pop.game_id.isin(P) & ~pop.game_id.isin(O)).sum()),
                            "missing_pretip_in_population": int((~pop.game_id.isin(P)).sum()), "remaining_finals_to_600": int(600 - len(pop)),
                            "eligible_scheduled": int(len(e)), "missing_not_final": [g for g in miss_now if g not in set(fin.game_id)]},
             "rows": TR.to_dict("records")}
# ---------------- B. 45-game cohort
G = cur[(cur.game_universe == "DI_VS_DI") & cur.final.astype(bool) & (cur.tip >= pd.Timestamp("2026-11-19T15:00Z")) & (cur.tip <= pd.Timestamp("2026-12-05T06:00Z"))]
have = set()
for f in glob.glob(f"{PROD}/ops/forecasts/*/*/game_pmfs.parquet"):
    have |= set(pd.read_parquet(f, columns=["game_id"]).game_id)
# frozen FT-0 cohort definition used the 12-05 08:49Z state (S20261205T052119Z); recompute there to freeze membership
fz = games("S20261205T052119Z-9babbe857fd2"); fz["tip"] = pd.to_datetime(fz.tip, utc=True)
fz = fz[(fz.game_universe == "DI_VS_DI") & fz.final.astype(bool) & (fz.tip >= pd.Timestamp("2026-11-19T15:00Z")) & (fz.tip <= pd.Timestamp("2026-12-05T06:00Z"))]
coh = fz[~fz.game_id.isin(have)].copy()
snaps = {}
for f in glob.glob(f"{PROD}/ops/forecasts/*/*/snapshot.json"):
    try: s = json.load(open(f))
    except Exception: continue
    snaps[f] = s
idx = jl(f"{PROD}/ops/forecasts/index.jsonl")
runs = {}
for d in glob.glob(f"{PROD}/runs/R2026111*") + glob.glob(f"{PROD}/runs/R2026112*") + glob.glob(f"{PROD}/runs/R2026113*"):
    try: rs = json.load(open(d + "/run_summary.json"))
    except Exception: continue
    runs[d] = rs
# schedule history: first version (by name) in which the game appears, tip per version (sampled)
cv = sorted({v[:10]: v for v in vers if "S20261112" <= v <= "S20261201"}.values())   # last version per UTC day
hist = {}
for v in cv:
    try: df = games(v)
    except Exception: continue
    df = df[df.game_id.isin(set(coh.game_id))]
    for x in df.itertuples(): hist.setdefault(x.game_id, []).append((v, str(x.tip), x.game_universe))
out = []
for x in coh.itertuples():
    g = x.game_id
    in_snap = [(s["slate_date"], s["snapshot_id"], s.get("window"), s.get("executed_at")) for s in snaps.values() if g in (s.get("games") or [])]
    not_scored = [(s["snapshot_id"], (s.get("games_not_scored") or {}).get(g)) for s in snaps.values() if g in (s.get("games_not_scored") or {})]
    gf_failed = [s["snapshot_id"] for s in snaps.values() if g in [str(z.get("game_id") if isinstance(z, dict) else z) for z in ((s.get("game_forecast") or {}).get("failed") or [])]]
    in_idx = [(r.get("slate_date"), r.get("snapshot_id"), r.get("status")) for r in idx if g in (r.get("games") or []) or g in (r.get("cutoffs") or {})]
    in_runs = [(rs["run_id"], (rs.get("game_reasons") or {}).get(g)) for rs in runs.values() if g in json.dumps(rs.get("game_reasons") or {}) or g in (rs.get("slate_games_ids") or [])]
    h = hist.get(g, [])
    tips = sorted({t for _, t, _ in h}); unis = sorted({u for _, _, u in h})
    out.append({"game_id": g, "tip": str(x.tip), "et_date": str(x.game_date_et)[:10], "first_version_seen": h[0][0] if h else None,
                "tips_seen": tips, "universes_seen": unis, "n_snapshots_naming": len(in_snap), "snapshots": in_snap[:4], "not_scored": not_scored[:4],
                "game_forecast_failed": gf_failed[:4], "index_records": in_idx[:4], "run_game_reasons": in_runs[:4],
                "in_TR_missing": g in miss_now})
C = pd.DataFrame(out)
C.to_json(f"{OUT}/ft0c_45_detail.json", orient="records", indent=1, default_handler=str)
res["cohort45"] = {"frozen_state": "S20261205T052119Z-9babbe857fd2", "n": int(len(coh)), "named_in_any_snapshot": int((C.n_snapshots_naming > 0).sum()),
                   "with_not_scored_reason": int(C.not_scored.map(len).gt(0).sum()), "with_game_forecast_failed": int(C.game_forecast_failed.map(len).gt(0).sum()),
                   "with_tip_change": int(C.tips_seen.map(len).gt(1).sum()), "with_universe_change": int(C.universes_seen.map(len).gt(1).sum()),
                   "overlap_TR_missing": int(C.in_TR_missing.sum()), "versions_scanned": len(cv)}
json.dump(res, open(f"{OUT}/ft0c_reconcile.json", "w"), indent=1, default=str)
print(json.dumps({k: (v if k != "TR" else {kk: vv for kk, vv in v.items() if kk != "rows"}) for k, v in res.items()}, indent=1, default=str))
