#!/usr/bin/env python3
"""FT-0 closeout (read-only): for each game of the frozen 45-game cohort, what the schedule said (tip, tip_time_quality, universe)
in the exact state_version of every production forecast snapshot of its ET slate date and the day before, versus the snapshot's
executed_at; first state version in which the game appears. Also counts settled DI-vs-DI games after the cohort window
(tip > 2026-11-30T05:00Z) lacking any game_pmfs row (recurrence check). Packed versions are decompressed to $FT_OUT/_scratch and deleted."""
import glob, json, lzma, os, shutil
import pandas as pd, duckdb
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
C = pd.DataFrame(json.load(open(f"{OUT}/ft0c_45_detail.json")))
ids = list(C.game_id)
cache = {}
def look(sv):
    if sv in cache: return cache[sv]
    p = f"{PROD}/state/versions/{sv}/increment.duckdb"; tmp = None
    if not os.path.exists(p):
        if not os.path.exists(p + ".xz"): cache[sv] = None; return None
        os.makedirs(f"{OUT}/_scratch", exist_ok=True); tmp = f"{OUT}/_scratch/x.duckdb"
        with lzma.open(p + ".xz") as fi, open(tmp, "wb") as fo: shutil.copyfileobj(fi, fo, 1 << 20)
        p = tmp
    c = duckdb.connect(p, read_only=True); c.execute("SET TimeZone = 'UTC'")
    d = c.execute("select canonical_game_id game_id, scheduled_tip_utc tip, tip_time_quality q, game_universe u from flagship.games "
                  "where canonical_game_id in (select unnest(?))", [ids]).df()
    c.close()
    if tmp: os.remove(tmp)
    cache[sv] = d.set_index("game_id"); return cache[sv]
snaps = []
for f in glob.glob(f"{PROD}/ops/forecasts/*/*/snapshot.json"):
    try: s = json.load(open(f))
    except Exception: continue
    snaps.append({"slate": s.get("slate_date"), "sid": s.get("snapshot_id"), "window": s.get("window"), "ex": pd.Timestamp(s.get("executed_at")),
                  "sv": s.get("state_version"), "games": set(s.get("games") or [])})
S = pd.DataFrame(snaps)
rows = []
for x in C.itertuples():
    d = pd.Timestamp(x.et_date); tip = pd.Timestamp(x.tip)
    rel = S[S.slate.isin([str(d.date()), str((d - pd.Timedelta(days=1)).date())]) & (S.ex < tip)].sort_values("ex")
    seen = []
    for s in rel.itertuples():
        L = look(s.sv); r = L.loc[x.game_id] if (L is not None and x.game_id in L.index) else None
        seen.append({"slate": s.slate, "window": s.window, "executed_at": str(s.ex), "state_version": s.sv,
                     "game_in_state": r is not None, "tip_in_state": str(r.tip) if r is not None else None,
                     "quality": r.q if r is not None else None, "universe": r.u if r is not None else None,
                     "tip_before_exec": bool(r is not None and pd.Timestamp(r.tip) <= s.ex)})
    rows.append({"game_id": x.game_id, "tip": x.tip, "et_date": x.et_date, "snapshots_before_tip": seen})
# classify
def cls(r):
    ss = r["snapshots_before_tip"]
    if not ss: return "NO_PRODUCTION_SNAPSHOT_BEFORE_TIP"
    if not any(s["game_in_state"] for s in ss): return "NOT_IN_SCHEDULE_AT_ANY_SNAPSHOT"
    ins = [s for s in ss if s["game_in_state"]]
    if all(s["universe"] != "DI_VS_DI" for s in ins): return "NOT_DI_VS_DI_AT_EVERY_SNAPSHOT"
    if all((s["quality"] != "EXACT") or s["tip_before_exec"] for s in ins): return "PLACEHOLDER_OR_PAST_TIP_AT_EVERY_SNAPSHOT"
    return "EXACT_FUTURE_TIP_IN_SOME_SNAPSHOT_BUT_NOT_FORECAST"
for r in rows: r["class"] = cls(r)
R = pd.DataFrame(rows)
json.dump(rows, open(f"{OUT}/ft0c_45_snapstate.json", "w"), indent=1, default=str)
# recurrence: settled DI games after the cohort window without game_pmfs
have = set()
for f in glob.glob(f"{PROD}/ops/forecasts/*/*/game_pmfs.parquet"): have |= set(pd.read_parquet(f, columns=["game_id"]).game_id)
cur = json.load(open(f"{PROD}/state/CURRENT.json"))["state_version"]
c = duckdb.connect(f"{PROD}/state/versions/{cur}/increment.duckdb", read_only=True); c.execute("SET TimeZone = 'UTC'")
G = c.execute("select canonical_game_id game_id, scheduled_tip_utc tip, tip_time_quality q from flagship.games where season = 2027 and game_universe = 'DI_VS_DI' "
              "and home_points is not null and scheduled_tip_utc > TIMESTAMPTZ '2026-11-30 05:00:00+00'").df(); c.close()
miss_after = G[~G.game_id.isin(have)]
res = {"classes": R["class"].value_counts().to_dict(),
       "quality_seen": pd.Series([s["quality"] for r in rows for s in r["snapshots_before_tip"] if s["game_in_state"]]).value_counts(dropna=False).to_dict(),
       "recurrence_after_cohort": {"current_state": cur, "settled_di_games_tip_after_11-30T05Z": int(len(G)), "without_game_pmfs": int(len(miss_after)),
                                   "missing_ids": miss_after.game_id.tolist(), "missing_tips": [str(t) for t in miss_after.tip]},
       "state_versions_read": len(cache)}
json.dump(res, open(f"{OUT}/ft0c_45_snapstate_summary.json", "w"), indent=1, default=str)
print(json.dumps(res, indent=1, default=str))
for r in rows[:3]: print(r["game_id"], r["class"], [(s["window"], s["executed_at"][:16], s["tip_in_state"], s["quality"]) for s in r["snapshots_before_tip"]][:6])
