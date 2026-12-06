#!/usr/bin/env python3
"""FT-0 closeout: mutually exclusive cause per game of the frozen 45-game cohort, from ft0c_45_snapstate.json (schedule state
in each pre-tip production snapshot's own state_version) and ft0c_refresh_replay.json. Local, read-only. Rules, in order:
  D NOT_DI_VS_DI_BEFORE_TIP      : not in the schedule or not DI_VS_DI in every pre-tip snapshot state (reclassified later)
  C AFTER_MIDNIGHT_ET_TIP        : EXACT tip, ET game date = tip date, tip before the ET-date INITIAL run (no slate ever pre-cutoff)
  B EXACT_TIP_AFTER_INITIAL      : EXACT pre-cutoff tip on its own ET slate at a refresh window, but no FORECAST snapshot
                                   (refresh re-forecast only availability-changed games); would be added by QA ce62581
  A TBD_TIP_UNTIL_AFTER_CUTOFF   : at every own-slate snapshot the tip was TBD (cutoff = ET-date start, already passed) or
                                   EXACT with tip - 1h already passed"""
import json, sys
import pandas as pd
R = json.load(open("results/ft0c_45_snapstate.json")); rr = json.load(open("results/ft0c_refresh_replay.json"))
B = set(rr["of_which_in_45_cohort_exact_class"])
out = []
for r in R:
    ss = [s for s in r["snapshots_before_tip"] if s["slate"] == r["et_date"][:10]]
    ins = [s for s in r["snapshots_before_tip"] if s["game_in_state"]]
    pre_exact = [s for s in ss if s["game_in_state"] and s["universe"] == "DI_VS_DI" and s["quality"] == "EXACT"
                 and pd.Timestamp(s["tip_in_state"]) - pd.Timedelta(hours=1) > pd.Timestamp(s["executed_at"])]
    if r["class"] == "NOT_DI_VS_DI_AT_EVERY_SNAPSHOT" or not ins: c = "D_NOT_DI_VS_DI_BEFORE_TIP"
    elif r["game_id"] in B: c = "B_EXACT_TIP_AFTER_INITIAL_NOT_REFRESHED"
    elif not ss and any(s["quality"] == "EXACT" for s in ins): c = "C_AFTER_MIDNIGHT_ET_TIP"
    elif not pre_exact: c = "A_TBD_TIP_UNTIL_AFTER_CUTOFF"
    else: c = "UNRESOLVED"
    out.append({"game_id": r["game_id"], "tip": r["tip"], "et_date": r["et_date"][:10], "cause": c,
                "own_slate_snapshots_before_tip": len(ss), "own_slate_pre_cutoff_exact": len(pre_exact)})
D = pd.DataFrame(out)
assert len(D) == 45 and D.game_id.is_unique
json.dump({"counts": D.cause.value_counts().to_dict(), "games": out}, open("results/ft0c_45_causes.json", "w"), indent=1)
print(D.cause.value_counts().to_string()); print(D[D.cause.str[0].isin(["B", "C", "D", "U"])].to_string(index=False))
print(D.groupby([D.et_date, D.cause]).size().unstack(fill_value=0).to_string())
