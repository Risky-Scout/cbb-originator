#!/usr/bin/env python3
"""FT-0 unmatched trace (read-only): for each of the reproduced unmatched played player-games (ft_unmatched_rows.parquet), the
pre-tip player_universe.csv record (suppression reason, roster status, pool evidence) from the last pre-cutoff run of each kind,
the current CBBD roster (flagship.rosters, 12-03 pull) and the 11-08 preseason pull. Writes ft_unmatched_trace.json / .parquet."""
import glob, gzip, json, os
import numpy as np, pandas as pd, duckdb
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
U = pd.read_parquet(f"{OUT}/ft_unmatched_rows.parquet")
games = set(U.game_id)
recs = []
for d in sorted(glob.glob(PROD + "/runs/R*")):
    f = d + "/player_universe.csv"
    try: rs = json.load(open(d + "/run_summary.json"))
    except Exception: continue
    if not os.path.exists(f): continue
    pu = pd.read_csv(f, dtype=str)
    pu = pu[pu.game_id.isin(games)]
    if not len(pu): continue
    pa = pd.Timestamp(rs["prediction_as_of"]); pa = pa.tz_convert("UTC") if pa.tzinfo else pa.tz_localize("UTC")
    pu["pa"] = pa; pu["run_id"] = rs["run_id"]; pu["kind"] = (rs.get("model_identity") or {}).get("model_kind")
    pu["cutoff"] = rs.get("validated_prediction_cutoff"); pu["roster_as_of"] = rs.get("roster_as_of")
    recs.append(pu)
PU = pd.concat(recs, ignore_index=True)
PU["co"] = pd.to_datetime(PU["cutoff"], utc=True, errors="coerce")
st = json.load(open(PROD + "/state/CURRENT.json"))
db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
db = db if os.path.isabs(db) else os.path.join(PROD, "state", db)
c = duckdb.connect(db, read_only=True)
G = c.execute("select canonical_game_id game_id, scheduled_tip_utc tip from flagship.games where season = 2027").df()
RO = c.execute("select canonical_player_id, canonical_team_id, source_athlete_id, valid_from, received_at from flagship.rosters").df()
c.close()
tip = dict(zip(G.game_id, pd.to_datetime(G.tip, utc=True)))
PU["tip"] = PU.game_id.map(tip)
pre = PU[PU.pa <= PU.tip]
out = []
for r in U.itertuples(index=False):
    q = pre[(pre.game_id == r.game_id) & (pre.team_id == r.team_id)]
    rowp = q[q.canonical_player_id == r.player_id] if isinstance(r.player_id, str) else q.iloc[0:0]
    lastd = rowp[rowp.kind == "DAILY_WALK_FORWARD"].sort_values("pa").tail(1)
    lasta = rowp.sort_values("pa").tail(1)
    nm = q[q.name.fillna("").str.lower() == str(r.source_player_name).lower()] if not isinstance(r.player_id, str) else q.iloc[0:0]
    out.append({"game_id": r.game_id, "team_id": r.team_id, "player_id": r.player_id, "minutes": r.minutes, "first_link": r.first_link,
                "team_in_pretip_universe_runs": int(q.run_id.nunique()), "team_in_pretip_daily_runs": int(q[q.kind == "DAILY_WALK_FORWARD"].run_id.nunique()),
                "player_in_pretip_universe": bool(len(rowp)), "daily_suppression": (lastd.suppression_reason.iloc[0] if len(lastd) else None),
                "daily_scoreability": (lastd.scoreability.iloc[0] if len(lastd) else None), "daily_roster_status": (lastd.roster_status.iloc[0] if len(lastd) else None),
                "daily_pool_evidence": (lastd.pool_evidence.iloc[0] if len(lastd) else None), "daily_newcomer": (lastd.newcomer_class.iloc[0] if len(lastd) else None),
                "any_kind_last": (lasta.kind.iloc[0] if len(lasta) else None), "any_suppression": (lasta.suppression_reason.iloc[0] if len(lasta) else None),
                "roster_as_of": (lastd.roster_as_of.iloc[0] if len(lastd) else (q.roster_as_of.iloc[-1] if len(q) else None)),
                "unresolved_name_in_universe": bool(len(nm)), "on_current_roster_now": bool(((RO.canonical_player_id == r.player_id) & (RO.canonical_team_id == r.team_id)).any()) if isinstance(r.player_id, str) else False,
                "roster_valid_from": (str(RO[(RO.canonical_player_id == r.player_id) & (RO.canonical_team_id == r.team_id)].valid_from.min()) if isinstance(r.player_id, str) else None),
                "tip": str(tip.get(r.game_id))})
T = pd.DataFrame(out)
T.to_parquet(f"{OUT}/ft_unmatched_trace.parquet", index=False)
def summ(g):
    return {"rows": int(len(g)), "minutes": round(float(g.minutes.sum()), 1), "games": int(g.game_id.nunique()), "players": int(g.player_id.nunique())}
res = {"total": summ(T)}
T["cls"] = np.where(~T.player_in_pretip_universe, "NOT_IN_PRETIP_UNIVERSE", "SUPPRESSED:" + T.daily_suppression.fillna(T.any_suppression.fillna("NONE")).astype(str) + "|" + T.daily_scoreability.fillna("na").astype(str))
res["by_link_and_universe"] = {f"{a} :: {b}": summ(g) for (a, b), g in T.groupby(["first_link", "cls"])}
res["roster_now_by_cls"] = {k: {"on_roster_now": int(g.on_current_roster_now.sum()), "rows": int(len(g))} for k, g in T.groupby("cls")}
res["by_tip_date"] = T.assign(d=pd.to_datetime(T.tip).dt.strftime("%m-%d")).groupby("d").minutes.agg(["count", "sum"]).astype(int).to_dict("index")
res["roster_as_of_examples"] = T.roster_as_of.dropna().astype(str).str[:16].value_counts().head(8).to_dict()
json.dump(res, open(f"{OUT}/ft_unmatched_trace.json", "w"), indent=1, default=str)
print(json.dumps(res, indent=1, default=str))
