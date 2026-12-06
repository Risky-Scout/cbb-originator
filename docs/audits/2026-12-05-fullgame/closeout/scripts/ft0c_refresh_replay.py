#!/usr/bin/env python3
"""FT-0 closeout validation of the QA refresh change (read-only): for every production refresh snapshot (ROTOWIRE_* windows),
reconstruct the lifecycle.slate() population from that snapshot's own state_version (ET date == slate, DI_VS_DI, no result,
production cutoff = tip - 1h for EXACT else ET-date start, cutoff > executed_at) and list the games that no earlier FORECAST
snapshot contains -- exactly what never_forecast() would have added. Packed versions decompressed to $FT_OUT/_scratch, deleted."""
import glob, json, lzma, os, shutil
import pandas as pd, duckdb
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
idx = [json.loads(l) for l in open(f"{PROD}/ops/forecasts/index.jsonl") if l.strip()]
snaps = []
for f in glob.glob(f"{PROD}/ops/forecasts/*/*/snapshot.json"):
    try: s = json.load(open(f))
    except Exception: continue
    snaps.append(s)
snaps.sort(key=lambda s: s["executed_at"])
def state(sv):
    p = f"{PROD}/state/versions/{sv}/increment.duckdb"; tmp = None
    if not os.path.exists(p):
        os.makedirs(f"{OUT}/_scratch", exist_ok=True); tmp = f"{OUT}/_scratch/r.duckdb"
        with lzma.open(p + ".xz") as fi, open(tmp, "wb") as fo: shutil.copyfileobj(fi, fo, 1 << 20)
        p = tmp
    c = duckdb.connect(p, read_only=True); c.execute("SET TimeZone = 'UTC'")
    d = c.execute("select canonical_game_id g, scheduled_tip_utc tip, tip_time_quality q, game_date_et d, game_universe u, home_points from flagship.games where season = 2027").df()
    c.close()
    if tmp: os.remove(tmp)
    return d
seen, adds, cache = set(), [], {}
for s in snaps:
    ex = pd.Timestamp(s["executed_at"]); w = s.get("window") or ""
    if w.startswith("ROTOWIRE") and s.get("state_version"):
        sv = s["state_version"]
        if sv not in cache: cache = {sv: state(sv)}
        d = cache[sv]
        d = d[(pd.to_datetime(d.d).dt.date.astype(str) == s["slate_date"]) & (d.u == "DI_VS_DI") & d.home_points.isna()].copy()
        tip = pd.to_datetime(d.tip, utc=True)
        etstart = pd.to_datetime(d.d).dt.tz_localize("America/New_York").dt.tz_convert("UTC")
        d["cut"] = tip.where(d.q == "EXACT") - pd.Timedelta(hours=1)
        d["cut"] = d["cut"].fillna(etstart)
        el = d[d.cut > ex]
        new = sorted(set(el.g) - seen)
        for g in new: adds.append({"snapshot": s["snapshot_id"], "window": w, "executed_at": str(ex), "game_id": g})
    if s.get("status") == "FORECAST": seen |= set(s.get("games") or [])
A = pd.DataFrame(adds)
coh = pd.DataFrame(json.load(open(f"{OUT}/ft0c_45_snapstate.json")))
ten = set(coh[coh["class"] == "EXACT_FUTURE_TIP_IN_SOME_SNAPSHOT_BUT_NOT_FORECAST"].game_id)
first = A.drop_duplicates("game_id") if len(A) else A
res = {"refresh_snapshots": sum(1 for s in snaps if (s.get("window") or "").startswith("ROTOWIRE")),
       "games_that_would_be_added": int(len(first)), "of_which_in_45_cohort_exact_class": sorted(set(first.game_id) & ten) if len(first) else [],
       "cohort_exact_class_not_added": sorted(ten - set(first.game_id)) if len(first) else sorted(ten),
       "added_outside_cohort": first[~first.game_id.isin(set(coh.game_id))].to_dict("records") if len(first) else [],
       "by_date": first.assign(d=first.executed_at.str[:10]).groupby("d").size().to_dict() if len(first) else {}}
json.dump(res, open(f"{OUT}/ft0c_refresh_replay.json", "w"), indent=1, default=str); print(json.dumps(res, indent=1, default=str))
