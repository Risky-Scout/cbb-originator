"""Stage 09 Hook B: exact-5 conditional-logit starting lineup. TRAIN = F2025 (the only fold with OOS p0 -> pA).

Part 1 (root cause): reproduce the original warnings with the VERBATIM defective linear-domain code on the exact original
design (global z-scores) at beta = 0 and at the custom optimizer's first trial point (beta = -g, unit step).
Part 2 (corrected fit): log-domain ESP; features within-team demeaned (the exact-5 likelihood is invariant to per-team
utility shifts, so team-constant information is unidentified and removed explicitly) and scaled by the within-team sd of
the F2025 fit period; ridge l2 chosen on the inner time split; SciPy L-BFGS-B; analytic gradient; nonfinite trial
evaluations counted and fatal (never replaced).

Objective: NLL(beta) = -sum_t [ sum_{i in S_t} u_ti - log e_5(exp u_t) ] + 0.5 * l2 * |beta|^2,  u_ti = x_ti' beta.

    s9_hookB.py ROWS PA_PARQUET OUT_JSON
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.optimize import minimize
from cbb_platform.prod import rotation_s9 as R
import s9_common as C
import _defective_linear_esp as OLD

rows, pa_path, out_json = sys.argv[1:4]
t0 = time.time()
L2S = (0.0, 1.0, 10.0, 100.0)
d = pd.read_parquet(rows)
d = d[(d["fold_id"] == "F2025")].copy()
full = d.copy()
d = d[d["eligible"] & d["p_play"].notna()]
d = d.merge(pd.read_parquet(pa_path).query("fold_id == 'F2025'")[["game_id", "team_id", "player_id", "pA"]],
            on=["game_id", "team_id", "player_id"], how="left")
assert d["pA"].notna().all()

# ---------------------------------------------------------------------------- team-state dispositions
tg = d.groupby(["game_id", "team_id"]).agg(n_elig=("player_id", "size"), n_start=("starter", "sum")).reset_index()
lab = full.groupby(["game_id", "team_id"]).agg(n_start_all=("starter", "sum")).reset_index()
tg = tg.merge(lab, on=["game_id", "team_id"], how="left")
disp = np.select([tg["n_elig"] < 5, tg["n_start_all"] != 5, tg["n_start"] != 5],
                 ["INFEASIBLE_LT5_ELIGIBLE", "SOURCE_STARTERS_NOT_5", "LABELLED_STARTER_OUTSIDE_ELIGIBLE_SET"], "FIT")
tg["disposition"] = disp
disposition = tg["disposition"].value_counts().to_dict()
fitk = tg[tg["disposition"] == "FIT"][["game_id", "team_id"]]
d = d.merge(fitk, on=["game_id", "team_id"])
F = C.featB(d, d["pA"])
nonfinite = {c: int((~np.isfinite(F[c])).sum()) for c in F.columns}
assert sum(nonfinite.values()) == 0, nonfinite
print(f"[{time.time()-t0:.0f}s] dispositions {disposition}; nonfinite {nonfinite}", flush=True)

# ---------------------------------------------------------------------------- Part 1: reproduce the defect
stG = {"mean": F.mean().to_numpy(), "sd": F.std().to_numpy()}
Xg, Mg, Yg, _, _ = C.team_tensor(d, (F - stG["mean"]) / stG["sd"])
with np.errstate(all="ignore"):                                      # observe (not hide) the defect: count outcomes
    f0, g0 = OLD.cl_negll(np.zeros(Xg.shape[2]), Xg, Mg, Yg, 5, 1.0)
    trial = -g0                                                      # custom L-BFGS first iterate: d = -g, t = 1
    u = Xg @ trial
    u = np.where(Mg, u, -np.inf)
    sh = np.max(u, axis=1, keepdims=True)
    w = np.where(Mg, np.exp(u - sh), 0.0)
    pi, ek = OLD.inclusion(w, 5)
    f1, g1 = OLD.cl_negll(trial, Xg, Mg, Yg, 5, 1.0)
spread = (np.where(Mg, u, np.nan).max(1) - np.where(Mg, u, np.nan).min(1))
nzw = (w > 0).sum(1)
root = {"objective_at_zero": float(f0), "finite_at_zero": bool(np.isfinite(f0)), "max_abs_gradient_at_zero": float(np.abs(g0).max()),
        "first_trial_step_norm": float(np.linalg.norm(trial)), "first_trial_objective": float(f1),
        "first_trial_gradient_finite": bool(np.isfinite(g1).all()),
        "team_games": int(Mg.shape[0]), "team_games_e5_zero": int((ek == 0).sum()),
        "team_games_nonfinite_pi": int((~np.isfinite(pi)).any(1).sum()),
        "team_games_fewer_than_5_nonzero_weights": int((nzw < 5).sum()),
        "utility_spread_within_team_median": float(np.nanmedian(spread)), "utility_spread_within_team_max": float(np.nanmax(spread)),
        "eligible_counts_min": int(Mg.sum(1).min()),
        "diagnosis": None}
root["diagnosis"] = ("UNDERFLOW in the linear-domain ESP under an EXCESSIVE first optimizer step: the custom L-BFGS took "
                     "beta = -g (unit step, |g| summed over all team-games) -> within-team utility spreads of order "
                     f"{root['utility_spread_within_team_median']:.0f}; exp(u - max u) underflows to 0 for all but < 5 "
                     f"candidates in {root['team_games_fewer_than_5_nonzero_weights']} team-games, so e_5 = 0 -> log(0) = -inf "
                     "and pi = 0/0 = NaN. Not cardinality (min eligible "
                     f"{root['eligible_counts_min']} >= 5), not missing features (0 nonfinite), not the recursion "
                     "(exact vs enumeration) and not the gradient (finite-difference exact) at finite utilities.")
print(f"[{time.time()-t0:.0f}s] root cause {root}", flush=True)

# ---------------------------------------------------------------------------- Part 2: corrected fit
key = d["game_id"] + "|" + d["team_id"]
tip = pd.to_datetime(d["tip"], utc=True)
fitp = (tip < C.CUT).to_numpy()
Fd = F - F.groupby(key.to_numpy()).transform("mean")                  # within-team demeaning (identifiability)
wsd = Fd[fitp].std()
ident = {c: float(wsd[c]) for c in F.columns}
keep = [c for c in F.columns if wsd[c] > 1e-8]
Z = Fd[keep] / wsd[keep]
X, M, Y, codes, pos = C.team_tensor(d, Z)
tfit = np.zeros(M.shape[0], bool)
tfit[codes[fitp]] = True
nonfin = {"n": 0}


def obj(beta, X, M, Y, l2):
    f, g = R.cl_negll(beta, X, M, Y, 5, l2)
    if not (np.isfinite(f) and np.isfinite(g).all()):
        nonfin["n"] += 1
        raise FloatingPointError(f"nonfinite objective at |beta| = {np.abs(beta).max()}")
    return f, g


def fit(X, M, Y, l2, x0=None):
    x0 = np.zeros(X.shape[2]) if x0 is None else x0
    f0 = obj(x0, X, M, Y, l2)[0]
    r = minimize(obj, x0, args=(X, M, Y, l2), jac=True, method="L-BFGS-B",
                 options={"maxiter": 1000, "gtol": 1e-7, "ftol": 1e-13, "maxls": 40})
    return r, f0


sel = {}
with np.errstate(divide="raise", invalid="raise", over="raise"):
    for l2 in L2S:
        r, _ = fit(X[tfit], M[tfit], Y[tfit], l2)
        sel[l2] = {"val_negll_per_team_game": float(obj(r.x, X[~tfit], M[~tfit], Y[~tfit], 0.0)[0] / (~tfit).sum()),
                   "max_abs_coef": float(np.abs(r.x).max()), "converged": bool(r.success)}
    l2s = min(sel, key=lambda k: sel[k]["val_negll_per_team_game"])
    r, f0 = fit(X, M, Y, l2s)
    fF, gF = obj(r.x, X, M, Y, l2s)
    h = 1e-5
    Hs = np.array([(obj(r.x + h * e, X, M, Y, l2s)[1] - obj(r.x - h * e, X, M, Y, l2s)[1]) / (2 * h) for e in np.eye(len(r.x))])
    Hs = 0.5 * (Hs + Hs.T)
    eig = np.linalg.eigvalsh(Hs)
    # baseline (validation only): pA + projected minutes only
    base_cols = [keep.index(c) for c in ("logit_pA", "min_mu10") if c in keep]
    rb, _ = fit(X[tfit][:, :, base_cols], M[tfit], Y[tfit], l2s)
    base_val = float(obj(rb.x, X[~tfit][:, :, base_cols], M[~tfit], Y[~tfit], 0.0)[0] / (~tfit).sum())
    # uncertainty: game-cluster bootstrap B = 50 (warm start), stability: fit vs validate halves
    gid = d.groupby(codes)["game_id"].first().to_numpy()
    ug, gi = np.unique(gid, return_inverse=True)
    rng = np.random.default_rng(C.SEED)
    bs = []
    for b in range(50):
        pick = rng.integers(0, len(ug), len(ug))
        cnt = np.bincount(pick, minlength=len(ug))[gi]
        idx = np.repeat(np.arange(len(gi)), cnt)
        bs.append(fit(X[idx], M[idx], Y[idx], l2s, r.x)[0].x)
    bs = np.array(bs)
    r1, _ = fit(X[tfit], M[tfit], Y[tfit], l2s)
    r2, _ = fit(X[~tfit], M[~tfit], Y[~tfit], l2s)
pi = R.inclusion_probs(np.where(M, X @ r.x, -np.inf), M)
yy = Y[M]
pp = pi[M]
res = {"objective": "NLL of observed exact-5 starter sets + 0.5 l2 |beta|^2 (log-domain ESP normalizer)",
       "train": "F2025 team-games with disposition FIT", "team_state_dispositions": disposition,
       "team_games_fit": int(M.shape[0]), "candidates": int(M.sum()),
       "scaling": "within-team demeaned, divided by the within-team sd of the F2025 fit period (tip < 2025-02-01)",
       "within_team_sd": ident, "dropped_unidentified": [c for c in F.columns if c not in keep],
       "l2_grid_inner_split": {str(k): v for k, v in sel.items()}, "l2": l2s,
       "baseline_pA_minmu_val_negll_per_team_game": base_val,
       "optimizer": {"library": "scipy.optimize.minimize L-BFGS-B", "initial_objective": float(f0), "final_objective": float(fF),
                     "message": str(r.message), "success": bool(r.success), "nit": int(r.nit), "nfev": int(r.nfev),
                     "max_abs_gradient": float(np.abs(gF).max()), "nonfinite_trial_evaluations": nonfin["n"],
                     "hessian_eig_min": float(eig.min()), "hessian_eig_max": float(eig.max()),
                     "condition_number": float(eig.max() / eig.min())},
       "coef": dict(zip(keep, r.x.tolist())), "se_bootstrap_game_cluster_B50": dict(zip(keep, bs.std(0).tolist())),
       "split_half": {"fit_period": dict(zip(keep, r1.x.tolist())), "validate_period": dict(zip(keep, r2.x.tolist()))},
       "in_sample": {"brier": float(((pp - yy) ** 2).mean()), "pi_sum_max_dev": float(np.abs(pi.sum(1) - 5).max()),
                     "pi_min": float(pp.min()), "pi_max": float(pp.max())},
       "root_cause": root}
json.dump(res, open(out_json, "w"), indent=1)
print(f"[{time.time()-t0:.0f}s] l2 {l2s} {r.message} nit {r.nit} |g| {np.abs(gF).max():.2e} cond {eig.max()/eig.min():.1f}", flush=True)
print(json.dumps(res["coef"], indent=0), flush=True)
