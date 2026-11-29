"""S10 Checkpoint B / Gate 6 step 1 (VAR2): re-estimate the production game variance law on walk-forward residuals of
2023-24 + 2024-25 (strictly before 2025-26 / 2026-27) and score it on the 2026-27 live development season against the
sealed law (fit 2023-24 only). Same functional form as cbb_platform/game/model.py:
    sd_m = a_m (1 + c_m exp(-n/tau_m)) (E[T]/142)^k_m      sd_t = a_t (1 + c_t exp(-n/tau_t)) (E[T]/142)^k_t      rho_mt
Inputs: the saved production-configuration walk-forward data/qa/large/game_20261125/g1_TP1P.parquet (no recomputation).
Scoring here is a Gaussian research proxy of the production GameJointPMF (CRPS / log score / coverage of margin and
total; spread and total side probabilities at the closing line, Brier and calibration slope). Market lines are used
ONLY for scoring, never for fitting.
    ckb_gate6_var.py OUT_JSON
"""
import json, sys
import numpy as np, pandas as pd
from scipy.optimize import minimize
from scipy.stats import norm

out = sys.argv[1]
d = pd.read_parquet("data/qa/large/game_20261125/g1_TP1P.parquet")
d = d[np.isfinite(d["y_m"]) & np.isfinite(d["pm"]) & np.isfinite(d["pt"])].copy()
d["ET"] = d["exp_home"] + d["exp_away"]
d["rm"], d["rt"] = d["y_m"] - d["pm"], d["y_t"] - d["pt"]
gm = json.load(open("cbb_platform/game/params/game_model.json"))["variance"]
TR = d["season"].isin([2024, 2025]).to_numpy(); TE = (d["season"] == 2027).to_numpy()


def sdf(th, n, et):
    a, c, tau, k = th
    return a * (1 + c * np.exp(-n / tau)) * (et / 142.0) ** k


def nll(th, r, n, et):
    if th[0] <= 0 or th[2] <= 0.25 or th[1] < 0 or abs(th[3]) > 3:
        return 1e12
    s = sdf(th, n, et)
    return float(np.sum(np.log(s) + 0.5 * (r / s) ** 2))


fit = {}
for comp, col in (("m", "rm"), ("t", "rt")):
    x = d[TR]
    th0 = [gm[f"a_{comp}"], gm[f"c_{comp}"], gm[f"tau_{comp}"], gm[f"k_{comp}"]]
    best = None
    for c0 in (0.05, 0.2, 0.5):
        for t0 in (2.0, 5.0, 10.0):
            r = minimize(nll, [th0[0], c0, t0, th0[3]], args=(x[col].to_numpy(), x["ngp"].to_numpy(float), x["ET"].to_numpy()),
                         method="Nelder-Mead", options={"xatol": 1e-6, "fatol": 1e-8, "maxiter": 20000})
            if best is None or r.fun < best.fun:
                best = r
    fit[comp] = {"a": best.x[0], "c": best.x[1], "tau": best.x[2], "k": best.x[3], "nll": best.fun, "converged": bool(best.success),
                 "sealed": th0, "sealed_nll": nll(th0, x[col].to_numpy(), x["ngp"].to_numpy(float), x["ET"].to_numpy())}
sm, st = d["rm"][TR] / sdf([fit["m"][k] for k in "a c tau k".split()], d["ngp"][TR], d["ET"][TR]), \
         d["rt"][TR] / sdf([fit["t"][k] for k in "a c tau k".split()], d["ngp"][TR], d["ET"][TR])
fit["rho_mt"] = {"refit": float(np.corrcoef(sm, st)[0, 1]), "sealed": gm["rho_mt"]}


def score(mask, law):
    x = d[mask]
    if law == "SEALED":
        tm, tt = [gm["a_m"], gm["c_m"], gm["tau_m"], gm["k_m"]], [gm["a_t"], gm["c_t"], gm["tau_t"], gm["k_t"]]
    else:
        tm, tt = [fit["m"][k] for k in "a c tau k".split()], [fit["t"][k] for k in "a c tau k".split()]
    s_m, s_t = sdf(tm, x["ngp"].to_numpy(float), x["ET"].to_numpy()), sdf(tt, x["ngp"].to_numpy(float), x["ET"].to_numpy())
    res = {}
    for nm, r, s in (("margin", x["rm"].to_numpy(), s_m), ("total", x["rt"].to_numpy(), s_t)):
        z = r / s
        crps = s * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi))
        res[nm] = {"crps": crps, "logs": -norm.logpdf(r, 0, s), "cov90": np.abs(z) < 1.6449, "cov80": np.abs(z) < 1.2816,
                   "mean_sd": float(s.mean()), "resid_sd": float(r.std())}
    # spread: P(home covers) = P(M > -close_spread); totals: P(T > close_total)
    sp = x["close_spread"].to_numpy(float); tl = x["close_total"].to_numpy(float)
    pc = 1 - norm.cdf((-sp - x["pm"].to_numpy()) / s_m); po = 1 - norm.cdf((tl - x["pt"].to_numpy()) / s_t)
    for nm, p, y, push in (("spread", pc, x["y_cover"].to_numpy(float), x["push_ats"].to_numpy(bool)),
                           ("total_ou", po, x["y_over"].to_numpy(float), x["push_ou"].to_numpy(bool))):
        ok = np.isfinite(p) & np.isfinite(y) & ~push
        res[nm] = {"p": np.where(ok, p, np.nan), "y": np.where(ok, y, np.nan), "ok": ok}
    return x["game_id"].to_numpy(), res


def slope(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4); L = np.log(p / (1 - p)); X = np.column_stack([np.ones_like(L), L]); b = np.zeros(2)
    for _ in range(50):
        q = 1 / (1 + np.exp(-X @ b)); W = q * (1 - q); b += np.linalg.solve(X.T @ (X * W[:, None]) + 1e-9 * np.eye(2), X.T @ (y - q))
    return float(b[1])


rng = np.random.default_rng(20261129)
report = {"fit_seasons": [2024, 2025], "eval": "2027 live (DEVELOPMENT, previously viewed in Stage 08)", "fit": fit,
          "n_train": int(TR.sum()), "n_eval": int(TE.sum())}
for nm, m in (("EVAL_2027", TE), ("IN_SAMPLE_2024_2025", TR)):
    gid, a = score(m, "SEALED"); _, b = score(m, "VAR2")
    g = pd.factorize(gid)[0]; G = g.max() + 1
    W = rng.multinomial(G, np.full(G, 1 / G), size=1000).astype(float)
    rr = {}
    for comp in ("margin", "total"):
        for met in ("crps", "logs"):
            v = b[comp][met] - a[comp][met]
            bb = (W @ np.bincount(g, v, G)) / (W @ np.bincount(g, minlength=G))
            rr[f"{comp}_{met}_delta_VAR2_minus_SEALED"] = [float(v.mean()), float(np.quantile(bb, .025)), float(np.quantile(bb, .975))]
        for law, z in (("SEALED", a), ("VAR2", b)):
            rr[f"{comp}_{law}"] = {"cov80": float(z[comp]["cov80"].mean()), "cov90": float(z[comp]["cov90"].mean()),
                                   "mean_sd": z[comp]["mean_sd"], "resid_sd": z[comp]["resid_sd"], "crps": float(z[comp]["crps"].mean())}
    for mk in ("spread", "total_ou"):
        ok = a[mk]["ok"]
        for law, z in (("SEALED", a), ("VAR2", b)):
            p, y = z[mk]["p"][ok], z[mk]["y"][ok]
            rr[f"{mk}_{law}"] = {"n": int(ok.sum()), "brier": float(((p - y) ** 2).mean()), "slope": slope(p, y)}
        v = (b[mk]["p"][ok] - b[mk]["y"][ok]) ** 2 - (a[mk]["p"][ok] - a[mk]["y"][ok]) ** 2
        gg = pd.factorize(gid[ok])[0]; GG = gg.max() + 1
        WW = rng.multinomial(GG, np.full(GG, 1 / GG), size=1000).astype(float)
        bb = (WW @ np.bincount(gg, v, GG)) / (WW @ np.bincount(gg, minlength=GG))
        rr[f"{mk}_brier_delta_VAR2_minus_SEALED"] = [float(v.mean()), float(np.quantile(bb, .025)), float(np.quantile(bb, .975))]
    report[nm] = rr
# early-season diagnostic: residual SD by games-played band (where the sealed law under-disperses)
x = d[TE].assign(b=pd.cut(d.loc[TE, "ngp"], [-1, 2, 5, 10, 99]))
report["eval_2027_by_ngp"] = x.groupby("b", observed=True).agg(n=("rm", "size"), margin_resid_sd=("rm", "std"), total_resid_sd=("rt", "std"),
                                                                  margin_bias=("rm", "mean"), total_bias=("rt", "mean")).reset_index().astype({"b": str}).to_dict("records")
json.dump(report, open(out, "w"), indent=1, default=float)
print(json.dumps({k: report[k] for k in ("fit", "EVAL_2027")}, indent=0, default=float)[:3500])
print(report["eval_2027_by_ngp"])
