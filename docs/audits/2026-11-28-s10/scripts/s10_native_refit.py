"""S10 Gate 2 / M1: NATIVE hash-free refit of the incumbent marginal architecture (minutes ridge, rate priors, dispersion,
participation logistic) with role_l5_minutes_rank replaced by the AVERAGE rank of tied blocks (no canonical_player_id
tiebreak). Annual refit, V1REF weighting (the incumbent's), train_through = F - 1 for forecast season F.

Numerical correctness first: refitting with the INCUMBENT rank must reproduce the saved V1REF state coefficients and the
stored OOS p_play / min_mu (tolerance 1e-8) before any hash-free fit is trusted.

    s10_native_refit.py OUT_PARQUET OUT_JSON [FORECAST_SEASONS=2024,2025,2026]
"""
import hashlib, json, sys, time
import duckdb, numpy as np, pandas as pd
from cbb_platform import props_v0 as P, props_v0_participation as Q
from cbb_platform.v2 import marginal as V

out_path, out_json = sys.argv[1:3]
FS = tuple(int(x) for x in sys.argv[3].split(",")) if len(sys.argv) > 3 else (2024, 2025, 2026)
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)
cfg = P.load_config()
audit = {"forecast_seasons": FS, "policy": "V1REF", "arm": "ANNUAL_REFIT"}

con = duckdb.connect(str(V.FEATURES_DB), read_only=True)
keys = con.execute("""SELECT player_game_example_id, canonical_game_id, canonical_team_id, canonical_player_id,
       coalesce(pr_l5_min_per_app * pr_l5_appearances, 0)::DOUBLE AS rkey, role_l5_minutes_rank::DOUBLE AS rank_inc
       FROM feat.player_features""").df()
con.close()
grp = ["canonical_game_id", "canonical_team_id"]
keys = keys.sort_values(grp + ["rkey", "canonical_player_id"], ascending=[True, True, False, True])
keys["rank_repro"] = keys.groupby(grp).cumcount() + 1.0
keys["rank_hf"] = keys.groupby(grp)["rkey"].rank(method="average", ascending=False)
audit["rank"] = {"rows": int(len(keys)), "incumbent_rank_reproduced_exactly": bool((keys["rank_repro"] == keys["rank_inc"]).all()),
                 "rows_rank_changed": int((keys["rank_hf"] != keys["rank_inc"]).sum())}
assert audit["rank"]["incumbent_rank_reproduced_exactly"]
rk = keys.set_index("player_game_example_id")[["rank_hf", "rank_inc", "rkey"]]
log("rank", audit["rank"])

frame, finals = V.load_frames(cfg, range(V.FIRST_SEASON, max(FS)))            # scored rows, seasons <= max(FS) - 1
part = V.load_participation(range(V.PARTICIPATION_FIRST_SEASON, max(FS)))
log("loaded frame", frame.shape, "participation", part.shape, f"{frame.memory_usage(deep=True).sum()/2**30:.2f} GiB")


def swap(df):
    r = rk.loc[df["player_game_example_id"]]
    assert np.allclose(df["role_l5_minutes_rank"].to_numpy(float), r["rank_inc"].to_numpy(), equal_nan=True)
    h = df.copy()
    h["role_l5_minutes_rank"] = r["rank_hf"].to_numpy()
    return h


frame_hf, part_hf = swap(frame), swap(part)
parts, states = [], {}
for F in FS:
    T = F - 1
    # --- reproduction of the saved incumbent state (numerical correctness)
    saved = V.load_state(f"F{F}_ANNUAL_REFIT_V1REF")
    st_r = V.stl_policy(V.fit_v0(frame, finals, cfg, T, "V1REF", f"F{F}_repro"), cfg)
    dc = max(abs(st_r["coef"][k] - saved["v0_state"]["coef"][k]) for k in saved["v0_state"]["coef"])
    pst_r = V.fit_participation(part, range(V.PARTICIPATION_FIRST_SEASON, T + 1), "V1REF", f"F{F}_repro")
    dp = (max(abs(pst_r["coef"][k] - saved["participation_state"]["coef"][k]) for k in saved["participation_state"]["coef"])
          if pst_r and saved["participation_state"] else None)
    audit[f"F{F}_repro"] = {"max_abs_minutes_coef_diff": dc, "max_abs_participation_coef_diff": dp}
    log(f"F{F} repro", audit[f"F{F}_repro"])
    assert dc < 1e-8 and (dp is None or dp < 1e-8)
    # --- native hash-free fit
    st = V.stl_policy(V.fit_v0(frame_hf, finals, cfg, T, "V1REF", f"F{F}_native"), cfg)
    pst = V.fit_participation(part_hf, range(V.PARTICIPATION_FIRST_SEASON, T + 1), "V1REF", f"F{F}_native")
    states[f"F{F}"] = {"v0_state": V._strip(st) if hasattr(V, "_strip") else st, "participation_state": pst}
    # --- forecast season candidates (same loader as stage_oos)
    cand, _ = V.load_frames(cfg, range(F - cfg["recency"]["prior_seasons_used"], F + 1), population="candidates")
    cand = cand[cand["season"] == F].reset_index(drop=True)
    prow = V.load_participation((F,))
    cand = cand.merge(prow[["player_game_example_id"] + [c for c in Q.NUMERIC + Q.FLAGS if c not in cand.columns]],
                      on="player_game_example_id", how="left", validate="one_to_one")
    assert (cand["prediction_cutoff_utc"] > pd.Timestamp(st["train_max_cutoff"])).all(), "future information"
    pr_r = P.predict(cand, cfg, saved["v0_state"])["challenger"]
    p_r = Q.predict(cand, saved["participation_state"]) if saved["participation_state"] else np.full(len(cand), np.nan)
    h = swap(cand)
    pr = P.predict(h, cfg, st)["challenger"]
    p = Q.predict(h, pst) if pst else np.full(len(cand), np.nan)
    o = pd.DataFrame({"player_game_example_id": cand["player_game_example_id"], "fold_id": f"F{F}",
                      "rank_hf": h["role_l5_minutes_rank"].to_numpy(), "rkey": rk.loc[cand["player_game_example_id"], "rkey"].to_numpy(),
                      "p_inc_repro": p_r, "mu_inc_repro": np.asarray(pr_r["min"]),
                      "p_nat": p, "mu_nat": np.asarray(pr["min"]),
                      "sigma_nat": P._band_sigma(np.asarray(pr["min"]), cfg["minutes_sigma_buckets"], st["minutes_sigma"])})
    for k, t in cfg["count_targets"].items():
        o[f"{k}_mu_nat"] = np.asarray(pr[t])
        o[f"{k}_phi_nat"] = float(st["dispersion"][t]["phi"])
    parts.append(o)
    cf = {k: (st["coef"][k], saved["v0_state"]["coef"][k]) for k in ("role_l5_minutes_rank",)}
    pcf = {k: (pst["coef"][k], saved["participation_state"]["coef"][k]) for k in ("role_l5_minutes_rank",)} if pst else None
    audit[f"F{F}_native"] = {"train_through": T, "n_train_rows": st["n_train_rows"], "train_max_cutoff": st["train_max_cutoff"],
                             "participation_n_train": pst["n_train"] if pst else None,
                             "rank_coef_native_vs_incumbent_minutes": cf, "rank_coef_native_vs_incumbent_participation": pcf,
                             "state_hash": st["state_hash"], "participation_state_hash": pst["state_hash"] if pst else None,
                             "forecast_rows": int(len(o)),
                             "mean_abs_mu_change": float(np.mean(np.abs(o["mu_nat"] - o["mu_inc_repro"]))),
                             "mean_abs_p_change": float(np.nanmean(np.abs(o["p_nat"] - o["p_inc_repro"]))) if pst else None}
    log(f"F{F} native", audit[f"F{F}_native"])
pd.concat(parts, ignore_index=True).to_parquet(out_path, index=False)
sp = out_path.replace(".parquet", "_states.json")
json.dump(states, open(sp, "w"), default=str)
audit["states_file"] = sp
audit["states_sha256"] = hashlib.sha256(open(sp, "rb").read()).hexdigest()
audit["output_sha256"] = hashlib.sha256(open(out_path, "rb").read()).hexdigest()
json.dump(audit, open(out_json, "w"), indent=1, default=str)
log("done")
