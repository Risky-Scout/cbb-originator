#!/usr/bin/env python3
"""FT-0 (read-only): false-inclusion check for the pool-membership suppression. For every settled 2026-27 game, the last pre-tip
DAILY_WALK_FORWARD run's player_universe.csv; per suppression reason and period (state-import days <= 11-11 vs steady state
>= 11-12): candidates, share who played, minutes. Writes ft_suppression_rate.json."""
import glob, json, os
import numpy as np, pandas as pd, duckdb
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
st = json.load(open(PROD + "/state/CURRENT.json"))
db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
db = db if os.path.isabs(db) else os.path.join(PROD, "state", db)
c = duckdb.connect(db, read_only=True)
O = c.execute("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, minutes from flagship.player_game_outcomes where season = 2027").df()
G = c.execute("select canonical_game_id game_id, scheduled_tip_utc tip, game_date_et from flagship.games where season = 2027 and home_points is not null").df()
c.close()
tip = dict(zip(G.game_id, pd.to_datetime(G.tip, utc=True)))
recs = []
for d in sorted(glob.glob(PROD + "/runs/R*")):
    f = d + "/player_universe.csv"
    try: rs = json.load(open(d + "/run_summary.json"))
    except Exception: continue
    if (rs.get("model_identity") or {}).get("model_kind") != "DAILY_WALK_FORWARD" or not os.path.exists(f): continue
    pu = pd.read_csv(f, dtype=str, usecols=lambda c: c in ("game_id", "team_id", "canonical_player_id", "suppression_reason", "scoreability", "pool_evidence", "roster_status", "newcomer_class"))
    pu = pu[pu.game_id.isin(tip.keys())]
    if not len(pu): continue
    pa = pd.Timestamp(rs["prediction_as_of"]); pu["pa"] = pa.tz_convert("UTC") if pa.tzinfo else pa.tz_localize("UTC"); pu["run_id"] = rs["run_id"]
    recs.append(pu)
PU = pd.concat(recs, ignore_index=True)
PU["tip"] = PU.game_id.map(tip)
PU = PU[PU.pa <= PU.tip]
last = PU.groupby("game_id").pa.transform("max")
PU = PU[PU.pa == last].drop_duplicates(["game_id", "team_id", "canonical_player_id"])
PU = PU.merge(O.rename(columns={"player_id": "canonical_player_id"}), on=["game_id", "team_id", "canonical_player_id"], how="left")
PU["played"] = PU.minutes.fillna(0) > 0
PU["period"] = np.where(PU.tip < pd.Timestamp("2026-11-12T00:00Z"), "<=11-11", ">=11-12")
PU["reason"] = PU.suppression_reason.fillna("NONE (scored)")
res = {"games": int(PU.game_id.nunique()), "rows": int(len(PU))}
res["by_period_reason"] = {f"{p} | {r}": {"candidates": int(len(g)), "played": int(g.played.sum()), "played_share": round(float(g.played.mean()), 4),
                           "minutes": round(float(g.minutes.fillna(0).sum()), 1), "min_per_player_game_if_played": round(float(g.loc[g.played, "minutes"].mean()), 1) if g.played.any() else None,
                           "newcomer": g.newcomer_class.value_counts(dropna=False).head(4).to_dict()}
                           for (p, r), g in PU.groupby(["period", "reason"])}
dd = PU[PU.reason == "NO_FROZEN_MEMBERSHIP_EVIDENCE"].assign(d=lambda x: x.tip.dt.strftime("%m-%d"))
res["NO_FROZEN_by_date"] = {k: {"cand": int(len(g)), "played": int(g.played.sum()), "games": int(g.game_id.nunique())} for k, g in dd.groupby("d")}
json.dump(res, open(f"{OUT}/ft_suppression_rate.json", "w"), indent=1, default=str)
print(json.dumps(res, indent=1, default=str))
