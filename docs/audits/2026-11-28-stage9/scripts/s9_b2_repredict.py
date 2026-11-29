"""Stage 09 Phase 2 Step 2A, B2 input: hash-free role rank, re-predicted through the FROZEN annual-refit V1REF states (no refit).

Incumbent (cbb_platform/stage3/player_state.py:199-200): rank() OVER (PARTITION BY game, team ORDER BY key DESC,
canonical_player_id), key = coalesce(pr_l5_min_per_app * pr_l5_appearances, 0) -> ties (in practice the key == 0 block of
players without L5 minutes) are ordered by the canonical id string.
Hash-free: the AVERAGE rank of the tied block (= the expectation of the incumbent rank under a uniformly random tie order,
so the frozen linear coefficients see the same mean input), identical for every member of a tie -> invariant to any
relabelling or permutation of player ids. Ids remain join keys only.
Checks: (1) the incumbent rank is reproduced exactly from (key, id); (2) re-prediction with the incumbent rank reproduces the
stored OOS p_play / min_mu exactly; then p / mu / sigma are re-predicted with the hash-free rank.
    s9_b2_repredict.py OUT_PARQUET
"""
import json, sys, time
import numpy as np, pandas as pd, duckdb
from cbb_platform import props_v0 as P, props_v0_participation as Q
from cbb_platform.v2 import marginal as V

out_path = sys.argv[1]
SEASONS = tuple(int(x) for x in sys.argv[2].split(",")) if len(sys.argv) > 2 else (2024, 2025)
t0 = time.time()
cfg = P.load_config()
print("rank in minutes_features:", "role_l5_minutes_rank" in cfg["minutes_features"], "| in participation NUMERIC:",
      "role_l5_minutes_rank" in Q.NUMERIC, flush=True)
oos = pd.read_parquet("modeling/v2_oos/oos_forecasts_phase1b_v1ref.parquet",
                      columns=["player_game_example_id", "fold_id", "p_play", "min_mu", "min_sigma"] + [f"{k}_mu" for k in ("PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV")])
con = duckdb.connect(str(V.FEATURES_DB), read_only=True)
keys = con.execute(f"""SELECT player_game_example_id, canonical_game_id, canonical_team_id, canonical_player_id, season,
       coalesce(pr_l5_min_per_app * pr_l5_appearances, 0)::DOUBLE AS rkey, role_l5_minutes_rank::DOUBLE AS rank_inc
       FROM feat.player_features WHERE season IN ({", ".join(map(str, SEASONS))})""").df()
con.close()
g = keys.groupby(["canonical_game_id", "canonical_team_id"])
keys = keys.sort_values(["canonical_game_id", "canonical_team_id", "rkey", "canonical_player_id"], ascending=[True, True, False, True])
keys["rank_repro"] = keys.groupby(["canonical_game_id", "canonical_team_id"]).cumcount() + 1.0
keys["rank_hf"] = keys.groupby(["canonical_game_id", "canonical_team_id"])["rkey"].rank(method="average", ascending=False)
keys["tie_block_size"] = keys.groupby(["canonical_game_id", "canonical_team_id", "rkey"])["rkey"].transform("size")
chk = {"rank_reproduced_exactly": bool((keys["rank_repro"] == keys["rank_inc"]).all()),
       "rows": int(len(keys)), "rows_in_tied_blocks": int((keys["tie_block_size"] > 1).sum()),
       "tied_rows_with_positive_key": int(((keys["tie_block_size"] > 1) & (keys["rkey"] > 0)).sum())}
print(f"[{time.time()-t0:.0f}s] {chk}", flush=True)
assert chk["rank_reproduced_exactly"]
parts = []
for F in SEASONS:
    s = V.load_state(f"F{F}_ANNUAL_REFIT_V1REF")
    st, pst = s["v0_state"], s["participation_state"]
    cand, _ = V.load_frames(cfg, range(F - cfg["recency"]["prior_seasons_used"], F + 1), population="candidates")
    cand = cand[cand["season"] == F].reset_index(drop=True)
    prow = V.load_participation((F,))
    cand = cand.merge(prow[["player_game_example_id"] + [c for c in Q.NUMERIC + Q.FLAGS if c not in cand.columns]],
                      on="player_game_example_id", how="left", validate="one_to_one")
    cand = cand.merge(keys[["player_game_example_id", "rank_inc", "rank_hf", "rkey", "tie_block_size"]],
                      on="player_game_example_id", how="left", validate="one_to_one")
    assert np.allclose(cand["role_l5_minutes_rank"].astype(float), cand["rank_inc"], equal_nan=True)
    pr_r = P.predict(cand, cfg, st)["challenger"]
    mu_r = pr_r["min"]
    p_r = Q.predict(cand, pst) if pst else np.full(len(cand), np.nan)
    h = cand.copy()
    h["role_l5_minutes_rank"] = h["rank_hf"]
    pr_h = P.predict(h, cfg, st)["challenger"]
    mu_h = pr_h["min"]
    p_h = Q.predict(h, pst) if pst else np.full(len(cand), np.nan)
    o = pd.DataFrame({"player_game_example_id": cand["player_game_example_id"], "fold_id": f"F{F}",
                      "rank_inc": cand["rank_inc"], "rank_hf": cand["rank_hf"], "rkey": cand["rkey"],
                      "tie_block_size": cand["tie_block_size"], "p_repro": p_r, "mu_repro": np.asarray(mu_r),
                      "p_hf": p_h, "mu_hf": np.asarray(mu_h),
                      "sigma_hf": P._band_sigma(np.asarray(mu_h), cfg["minutes_sigma_buckets"], st["minutes_sigma"])})
    for k, t in cfg["count_targets"].items():
        o[f"{k}_mu_hf"] = np.asarray(pr_h[t]); o[f"{k}_mu_repro"] = np.asarray(pr_r[t])
    o = o.merge(oos, on=["player_game_example_id", "fold_id"], how="left", validate="one_to_one")
    rep = {"rows": int(len(o)), "max_abs_mu_repro_vs_oos": float(np.nanmax(np.abs(o["mu_repro"] - o["min_mu"]))),
           "max_abs_p_repro_vs_oos": float(np.nanmax(np.abs(o["p_repro"] - o["p_play"]))) if pst else None,
           "rows_mu_changed_gt_0.01": int((np.abs(o["mu_hf"] - o["min_mu"]) > 0.01).sum()),
           "mean_abs_mu_change": float(np.nanmean(np.abs(o["mu_hf"] - o["min_mu"]))),
           "max_abs_stat_mu_repro_vs_oos": float(max(np.nanmax(np.abs(o[f"{k}_mu_repro"] - o[f"{k}_mu"])) for k in cfg["count_targets"]))}
    chk[f"F{F}"] = rep
    print(f"[{time.time()-t0:.0f}s] F{F} {rep}", flush=True)
    parts.append(o)
pd.concat(parts).to_parquet(out_path, index=False)
json.dump(chk, open(out_path.replace(".parquet", "_check.json"), "w"), indent=1)
print("done", flush=True)
