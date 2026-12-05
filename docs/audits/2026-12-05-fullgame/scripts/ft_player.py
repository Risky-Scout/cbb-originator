#!/usr/bin/env python3
"""FT-0 player audits (read-only; writes $FT_OUT/ft_player.json and ft_unmatched_rows.parquet).
A. Unmatched played player-games: exact reproduction of acc_player.py (ACC-0 frozen 12-04 cohort; same state version
   S20261205T052119Z), then first-missing-link classification per row.
B. Starter reports: last pre-cutoff production forecast snapshot per game (forecast_players.parquet = evidence as consumed),
   RotoWire lineup card / news / advanced fields vs CBBD box starter flag (label, joined after the game)."""
import glob, gzip, json, os, sys
import numpy as np, pandas as pd, duckdb, pyarrow.parquet as pq
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
WANT = ["game_id", "team_id", "player_id", "prediction_cutoff_utc", "role_l5_minutes_rank", "p_play", "min_mu", "player_suppression", "cold_start_class"]
fr, allrows = [], []
for d in sorted(glob.glob(PROD + "/runs/R*")):
    try: rs = json.load(open(d + "/run_summary.json"))
    except Exception: continue
    f = d + "/model_inputs.parquet"
    if not os.path.exists(f): continue
    have = set(pq.read_schema(f).names)
    x = pd.read_parquet(f, columns=[c for c in WANT if c in have])
    for c in WANT:
        if c not in x: x[c] = np.nan
    pa = pd.Timestamp(rs["prediction_as_of"]); x["pa"] = pa.tz_convert("UTC") if pa.tzinfo else pa.tz_localize("UTC")
    x["run_id"] = rs["run_id"]; x["kind"] = (rs.get("model_identity") or {}).get("model_kind")
    allrows.append(x[["game_id", "team_id", "player_id", "pa", "run_id", "kind", "prediction_cutoff_utc", "role_l5_minutes_rank", "player_suppression"]])
A = pd.concat(allrows, ignore_index=True)
A["co"] = pd.to_datetime(A["prediction_cutoff_utc"], utc=True)
X = A[(A.kind == "DAILY_WALK_FORWARD") & (A.pa <= A.co)].sort_values("pa").groupby(["game_id", "player_id"]).tail(1)
st = json.load(open(PROD + "/state/CURRENT.json"))
db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
db = db if os.path.isabs(db) else os.path.join(PROD, "state", db)
c = duckdb.connect(db, read_only=True)
O = c.execute("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, identity_status, source_player_name, "
              "minutes, points, starter, historical_knowable_at from flagship.player_game_outcomes where season = 2027").df()
G = c.execute("select canonical_game_id game_id, game_date_et, scheduled_tip_utc tip, home_team_id, away_team_id, game_universe from flagship.games where season = 2027").df()
RO = c.execute("select * from flagship.rosters").df()
PL = c.execute("select * from core.players").df()
c.close()
X = X[X.game_id.isin(set(O.game_id))]
covered = set(X.game_id)
U = O.merge(X[["game_id", "team_id", "player_id"]], how="left", indicator=True)
U = U[(U._merge == "left_only") & (U.minutes > 0) & U.game_id.isin(covered)].drop(columns="_merge").copy()
tot_min = float(O[O.game_id.isin(covered)].minutes.sum())
res = {"state_version": st.get("state_version", st.get("version")), "A_reproduction": {"rows": int(len(U)), "minutes": float(U.minutes.sum()),
       "share_of_minutes": round(float(U.minutes.sum()) / tot_min, 4), "games": int(U.game_id.nunique()), "players": int(U.player_id.nunique()),
       "covered_games": int(len(covered)), "covered_played_rows": int((O[O.game_id.isin(covered)].minutes > 0).sum())}}
# D-I team set: teams appearing as projected in any production run, and DI side of DI_VS_NON_DI games
proj_teams = set(A.team_id.dropna())
Gi = G.set_index("game_id")
U = U.merge(G[["game_id", "game_date_et", "tip", "game_universe"]], on="game_id", how="left")
team_in_game_proj = set(zip(X.game_id, X.team_id))
team_any_run = set(zip(A.game_id, A.team_id))
pl_any_run_game = set(zip(A.game_id, A.player_id))
pl_team_any = set(zip(A.team_id, A.player_id))
pl_any = set(A.player_id.dropna())
same_game_other_team = set(zip(X.game_id, X.player_id))
rost = set(zip(RO.get("canonical_team_id", RO.iloc[:, 0]), RO.get("canonical_player_id", RO.iloc[:, 1]))) if len(RO) else set()
def first_link(r):
    if r.team_id not in proj_teams: return "OUT_OF_SCOPE_TEAM_NOT_MODELLED"
    if (r.game_id, r.team_id) not in team_in_game_proj:
        return "TEAM_GAME_NOT_IN_DAILY_FIT_PRETIP" if (r.game_id, r.team_id) not in team_any_run else "TEAM_GAME_ONLY_IN_NON_DAILY_OR_POST_CUTOFF_RUN"
    if (r.game_id, r.player_id) in same_game_other_team: return "EVAL_JOIN_TEAM_KEY_MISMATCH"
    if (r.game_id, r.player_id) in pl_any_run_game: return "PLAYER_ONLY_IN_NON_DAILY_OR_POST_CUTOFF_RUN"
    if pd.isna(r.player_id) or r.identity_status not in (None, "RESOLVED", "MATCHED", "ANCHORED") and str(r.identity_status).upper().startswith("UNRES"):
        return "IDENTITY_UNRESOLVED_IN_BOX"
    if (r.team_id, r.player_id) in pl_team_any: return "ELIGIBLE_OMISSION_PLAYER_PROJECTED_FOR_TEAM_IN_OTHER_GAMES"
    if (r.team_id, r.player_id) in rost: return "ELIGIBLE_OMISSION_ON_ROSTER_NEVER_PROJECTED"
    if r.player_id in pl_any: return "PLAYER_PROJECTED_FOR_OTHER_TEAM_ONLY"
    return "NOT_ON_PRETIP_ROSTER_OR_POOL"
U["first_link"] = [first_link(r) for r in U.itertuples(index=False)]
# earlier outcome history: was the player seen playing before this game (knowable before tip)?
O2 = O.merge(G[["game_id", "tip"]], on="game_id")
first_seen = O2[O2.minutes > 0].groupby(["team_id", "player_id"]).tip.min()
U["first_appearance_for_team"] = [first_seen.get((t, p)) == tip for t, p, tip in zip(U.team_id, U.player_id, U.tip)]
# pre-tip roster pulls: 11-08 evidence, 12-01, 12-03 production cache (CBBD athlete id -> canonical via core.players / rosters)
res["roster_columns"] = list(RO.columns); res["player_columns"] = list(PL.columns)
res["A_by_first_link"] = {k: {"rows": int(len(g)), "minutes": round(float(g.minutes.sum()), 1), "games": int(g.game_id.nunique()), "players": int(g.player_id.nunique()),
                              "first_appearance_for_team": int(g.first_appearance_for_team.sum()), "identity_status": g.identity_status.value_counts(dropna=False).to_dict(),
                              "universe": g.game_universe.value_counts(dropna=False).to_dict()} for k, g in U.groupby("first_link")}
U.to_parquet(f"{OUT}/ft_unmatched_rows.parquet", index=False)
# stored pre-tip player offers mentioning the player's game (market evaluations: candidate offer sets per player)
off = 0; offp = set()
want = set(zip(U.game_id, U.player_id))
for f in sorted(glob.glob(PROD + "/ops/evaluations/*/market_evaluations.jsonl")):
    for l in open(f):
        if not l.strip(): continue
        e = json.loads(l)
        k = (e.get("game_id"), e.get("player_id"))
        if k in want: off += 1; offp.add(k)
res["A_stored_player_offers"] = {"evaluation_rows": off, "player_games_with_offer": len(offp)}
# ---------------- B. starter reports
idx = [json.loads(l) for l in open(PROD + "/ops/forecasts/index.jsonl") if l.strip()]
rows = []
for r in idx:
    if r.get("status") != "FORECAST": continue
    for g in r.get("games") or []:
        rows.append({"game_id": g, "slate_date": r["slate_date"], "snapshot_id": r["snapshot_id"], "ex": r.get("executed_at") or r.get("prediction_as_of")})
S = pd.DataFrame(rows); S["ex"] = pd.to_datetime(S.ex, utc=True, format="mixed")
S = S.merge(G[["game_id", "tip"]], on="game_id"); S["tip"] = pd.to_datetime(S.tip, utc=True)
S = S[S.ex <= S.tip].sort_values("ex").drop_duplicates("game_id", keep="last")
S = S[S.game_id.isin(set(O.game_id))]
fp = []
for (day, sid), gp in S.groupby(["slate_date", "snapshot_id"]):
    f = f"{PROD}/ops/forecasts/{day}/{sid}/forecast_players.parquet"
    if not os.path.exists(f): continue
    have = set(pq.read_schema(f).names)
    cols = [c for c in ["game_id", "team_id", "player_id", "p_play", "min_mu", "availability_status", "availability_received_at", "player_suppression",
                        "rw_lineup_role", "rw_lineup_coverage", "rw_lineup_status", "rw_lineup_knowable_at", "rw_adv_started_last_game", "rw_adv_gs", "run_id", "prediction_as_of"] if c in have]
    p = pd.read_parquet(f, columns=cols); fp.append(p[p.game_id.isin(gp.game_id)])
FP = pd.concat(fp, ignore_index=True)
for c in ["rw_lineup_role", "rw_lineup_coverage", "rw_lineup_knowable_at", "rw_adv_started_last_game", "rw_adv_gs", "availability_status", "run_id"]:
    if c not in FP: FP[c] = np.nan
FP["rw_lineup_role"] = FP.rw_lineup_role.fillna("NO_FIELD")
rk = A[["run_id", "game_id", "player_id", "role_l5_minutes_rank"]].drop_duplicates(["run_id", "game_id", "player_id"])
FP = FP.merge(rk, on=["run_id", "game_id", "player_id"], how="left")
FP = FP.merge(O[["game_id", "team_id", "player_id", "starter", "minutes"]], on=["game_id", "team_id", "player_id"], how="left")
box_tg = O.groupby(["game_id", "team_id"]).starter.apply(lambda v: int(v.fillna(False).astype(bool).sum()))
FP["tg_box_starters"] = [box_tg.get((g, t), np.nan) for g, t in zip(FP.game_id, FP.team_id)]
FP = FP[FP.tg_box_starters == 5]
FP["y"] = FP.starter.fillna(False).astype(bool)
cov = FP.groupby(["game_id", "team_id"]).rw_lineup_role.transform(lambda v: (~v.isin(["NOT_ON_SLATE", "NO_FIELD"])).any())
FP["lineup_covered"] = cov
FP = FP.merge(S[["game_id", "tip", "snapshot_id"]].rename(columns={"snapshot_id": "snap"}), on="game_id")
FP["lead_h"] = (FP.tip - pd.to_datetime(FP.rw_lineup_knowable_at, utc=True, format="mixed", errors="coerce")).dt.total_seconds() / 3600
FP["rank5"] = FP.role_l5_minutes_rank <= 5
def pr(d, pred):
    tp = int((d[pred] & d.y).sum()); fp_ = int((d[pred] & ~d.y).sum()); fn = int((~d[pred] & d.y).sum())
    return {"n": int(len(d)), "pred_pos": int(d[pred].sum()), "precision": round(tp / max(tp + fp_, 1), 4), "recall": round(tp / max(tp + fn, 1), 4), "accuracy": round(float((d[pred] == d.y).mean()), 4) if len(d) else None}
FP["rw_starter"] = FP.rw_lineup_role == "PROJECTED_DEPTH_CHART"
covd = FP[FP.lineup_covered]; unc = FP[~FP.lineup_covered]
tgc = covd.groupby(["game_id", "team_id"])
res["B_population"] = {"settled_games_with_snapshot": int(S.shape[0]), "player_rows_scored": int(len(FP)), "team_games_box_5_starters": int(FP[["game_id", "team_id"]].drop_duplicates().shape[0]),
    "games": int(FP.game_id.nunique()), "teams": int(FP.team_id.nunique()), "dates": int(S.slate_date.nunique()),
    "lineup_covered_team_games": int(covd[["game_id", "team_id"]].drop_duplicates().shape[0]), "lineup_covered_rows": int(len(covd)),
    "role_values": FP.rw_lineup_role.value_counts().to_dict(), "coverage_values": FP.rw_lineup_coverage.value_counts(dropna=False).to_dict(),
    "complete_five_team_games": int((tgc.rw_starter.sum() == 5).sum()),
    "news_status_rows": FP.availability_status.value_counts(dropna=False).to_dict(),
    "advanced_started_last_game_nonnull": int(FP.rw_adv_started_last_game.notna().sum()), "advanced_gs_nonnull": int(FP.rw_adv_gs.notna().sum()),
    "role_rank_missing": int(FP.role_l5_minutes_rank.isna().sum())}
res["B_lineup_card_vs_box"] = {"covered_rw_projected": pr(covd, "rw_starter"), "covered_rank5_proxy": pr(covd, "rank5"),
    "uncovered_rank5_proxy (no-report baseline)": pr(unc, "rank5"),
    "covered_explicit_injury_list_started": int((covd.rw_lineup_role == "INJURY_LIST").sum()), "injury_list_and_started": int(((covd.rw_lineup_role == "INJURY_LIST") & covd.y).sum()),
    "covered_silent_started": int(((covd.rw_lineup_role.isin(["NOT_ON_SLATE"])) & covd.y).sum()),
    "disagree_rw_vs_rank5": int((covd.rw_starter != covd.rank5).sum()), "disagree_rw_right": int(((covd.rw_starter != covd.rank5) & (covd.rw_starter == covd.y)).sum())}
lb = pd.cut(covd[covd.rw_starter].lead_h, [-1e9, 0, 1, 3, 6, 1e9], labels=["after_tip?", "<1h", "1-3h", "3-6h", "6h+"])
res["B_by_lead_time_projected_slots"] = {str(k): {"slots": int(len(g)), "correct": int(g.y.sum())} for k, g in covd[covd.rw_starter].groupby(lb, observed=True)}
res["B_by_date"] = {str(d): int(n) for d, n in covd.merge(S[["game_id", "slate_date"]], on="game_id").groupby("slate_date")[["game_id", "team_id"]].apply(lambda q: q.drop_duplicates().shape[0]).items()}
sys.path.insert(0, "/opt/sports-models/cbb-originator/current")
from cbb_platform.prod import lineup_reliability_s12 as LR
res["B_s12_p1_monitor"] = LR.measure(__import__("pathlib").Path(PROD) / "ops" / "forecasts", db)
json.dump(res, open(f"{OUT}/ft_player.json", "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
print(json.dumps(res, indent=1, default=str)[:9000])
