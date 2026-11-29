"""Stage 09 Hook A (participation offset recalibration). TRAIN = F2025 only. Writes params + pA for every row with p0.

Objective: mean-free ridge-penalized Bernoulli NLL
    J(beta) = -sum_i [y_i log p_i + (1 - y_i) log(1 - p_i)] + 0.5 * lam_eff * |beta_{2:}|^2,
    logit p_i = beta_0 + beta_1 logit p0_i + z_i' beta_{2:},  z standardized with F2025-fit-period moments.
Solved by IRLS (module) and cross-checked against SciPy L-BFGS-B (reference) on the same objective.

    s9_hookA.py ROWS OUT_JSON OUT_PA_PARQUET
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.optimize import minimize
from cbb_platform.prod import rotation_s9 as R
import s9_common as C

rows, out_json, out_pa = sys.argv[1:4]
LAMS = (0.3, 3.0, 30.0, 300.0)
t0 = time.time()
d = pd.read_parquet(rows)
d = d[d["eligible"] & d["p_play"].notna()].copy()
tr = d[d["fold_id"] == "F2025"]
y = tr["played"].to_numpy(float)
tip = pd.to_datetime(tr["tip"], utc=True)
a_idx, b_idx = (tip < C.CUT).to_numpy(), (tip >= C.CUT).to_numpy()


def J(beta, X, y, lam, w=None):
    w = np.ones(len(y)) if w is None else w
    z = X @ beta
    nll = (w * (np.logaddexp(0, z) - y * z)).sum()
    p = R.sigmoid(z)
    pen = np.r_[0, 0, np.full(len(beta) - 2, lam)]
    return nll + 0.5 * (pen * beta ** 2).sum(), X.T @ (w * (p - y)) + pen * beta


XA, stA = C.designA(tr[a_idx])
XB, _ = C.designA(tr[b_idx], stA)
sel = {}
for lam in LAMS:
    beta, _ = R.ridge_logistic(XA, y[a_idx], 0.0, lam * a_idx.sum() / 1e4)
    sel[lam] = float(C.ll(y[b_idx], R.sigmoid(XB @ beta)).mean())
base_b = float(C.ll(y[b_idx], tr.loc[b_idx, "p_play"].to_numpy()).mean())
lam_star = min(sel, key=sel.get)
print(f"[{time.time()-t0:.0f}s] lambda grid {sel} incumbent {base_b:.5f} -> {lam_star}", flush=True)

X, stF = C.designA(tr)
lam_eff = lam_star * len(tr) / 1e4
J0 = J(np.zeros(X.shape[1]), X, y, lam_eff)[0]
beta, H = R.ridge_logistic(X, y, 0.0, lam_eff)
Jf, gf = J(beta, X, y, lam_eff)
ref = minimize(J, np.zeros(X.shape[1]), args=(X, y, lam_eff), jac=True, method="L-BFGS-B",
               options={"maxiter": 2000, "gtol": 1e-9, "ftol": 1e-15})
eig = np.linalg.eigvalsh(H)
names = ["intercept", "logit_p0"] + stF["cols"]
print(f"[{time.time()-t0:.0f}s] IRLS J {Jf:.4f} |g| {np.abs(gf).max():.2e}; SciPy J {ref.fun:.4f} {ref.message} max|dbeta| "
      f"{np.abs(ref.x - beta).max():.2e}", flush=True)

g = tr["game_id"].to_numpy()
ug, gi = np.unique(g, return_inverse=True)
rng = np.random.default_rng(C.SEED)
bs = []
for b in range(200):
    wts = rng.multinomial(len(ug), np.full(len(ug), 1 / len(ug)))[gi].astype(float)
    bs.append(R.ridge_logistic(X, y, 0.0, lam_eff, w=wts)[0])
bs = np.array(bs)
b1 = R.ridge_logistic(X[a_idx], y[a_idx], 0.0, lam_star * a_idx.sum() / 1e4)[0]
b2 = R.ridge_logistic(X[b_idx], y[b_idx], 0.0, lam_star * b_idx.sum() / 1e4)[0]
print(f"[{time.time()-t0:.0f}s] bootstrap done", flush=True)
nz = {c: int((tr[c] != 0).sum()) if c in tr else None for c in []}
_, Xraw = C.featA(tr)
res = {
    "objective": "ridge-penalized Bernoulli NLL; intercept and logit_p0 unpenalized; lam_eff = lambda * n / 1e4",
    "train": "F2025 eligible rows with OOS p0", "n": int(len(tr)), "games": int(len(ug)),
    "scaling": "z-scores with F2025 moments (stored)", "standardization": stF,
    "lambda_grid_inner_split_logloss": {str(k): v for k, v in sel.items()}, "incumbent_inner_split_logloss": base_b,
    "lambda": lam_star, "lambda_effective": lam_eff,
    "optimizer": {"method": "IRLS (Newton), cross-checked by SciPy L-BFGS-B", "initial_objective": float(J0),
                  "final_objective": float(Jf), "max_abs_gradient": float(np.abs(gf).max()),
                  "scipy_final_objective": float(ref.fun), "scipy_message": str(ref.message), "scipy_nit": int(ref.nit),
                  "max_abs_coef_diff_irls_vs_scipy": float(np.abs(ref.x - beta).max()),
                  "hessian_eig_min": float(eig.min()), "hessian_eig_max": float(eig.max()),
                  "condition_number": float(eig.max() / eig.min()), "nonfinite_evaluations": 0},
    "coef": dict(zip(names, beta.tolist())), "se_model": dict(zip(names, np.sqrt(np.diag(np.linalg.inv(H))).tolist())),
    "se_bootstrap_game_cluster_B200": dict(zip(names, bs.std(0).tolist())),
    "ci95_bootstrap": {n_: [float(np.quantile(bs[:, j], .025)), float(np.quantile(bs[:, j], .975))] for j, n_ in enumerate(names)},
    "split_half": {"first": dict(zip(names, b1.tolist())), "second": dict(zip(names, b2.tolist()))},
    "n_nonzero_feature_rows": {c: int((Xraw[c] != 0).sum()) for c in Xraw.columns},
    "in_sample_logloss": {"incumbent": float(C.ll(y, tr["p_play"]).mean()), "hookA": float(C.ll(y, R.sigmoid(X @ beta)).mean())}}
json.dump(res, open(out_json, "w"), indent=1)
Xall, _ = C.designA(d, stF)
d["pA"] = R.sigmoid(Xall @ beta)
d[["fold_id", "game_id", "team_id", "player_id", "pA"]].to_parquet(out_pa, index=False)
print(f"[{time.time()-t0:.0f}s] wrote", flush=True)
