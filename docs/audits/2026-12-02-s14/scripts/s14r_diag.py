"""S14-R Phase A/C diagnostics (estimation seasons 2022-2023 only; no evaluation-season metric is computed).

    s14r_diag.py prep     regenerate inc_hist_poss (wu2_verify) and wu1_z (wu1_feat) if missing
    s14r_diag.py wu1      C2: control / factor decomposition by 2-fold season CV; collinearity; per-factor SNR and persistence
    s14r_diag.py wu3      frozen league-level test: monthly total / margin bias of the WU3 filter vs the incumbent walk
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import s14_game as SG  # noqa: E402

W, RES = SG.W, SG.RES
FF = SG.FF


def prep():
    if not (W / "inc_hist_poss.parquet").exists():
        SG.wu2_verify()
    if not (W / "wu1_z.parquet").exists():
        SG.wu1_feat()


def wsse(y, p, w):
    return float((w * (y - p) ** 2).sum())


def wu1():
    x = SG.wu1_frame(SG.EST)
    Zc = [f"z_{f}" for f in FF]
    out = {"rows": len(x), "rows_by_season": x.season.value_counts().sort_index().to_dict()}
    # collinearity on the estimation frame
    M = x[["c"] + Zc].to_numpy(float)
    out["corr"] = pd.DataFrame(np.corrcoef(M.T), index=["c"] + Zc, columns=["c"] + Zc).round(4).to_dict()
    vif = {}
    for j, nm in enumerate(["c"] + Zc):
        o = np.delete(M, j, 1); X = np.column_stack([np.ones(len(o)), o])
        b = np.linalg.lstsq(X, M[:, j], rcond=None)[0]; r2 = 1 - ((M[:, j] - X @ b) ** 2).sum() / ((M[:, j] - M[:, j].mean()) ** 2).sum()
        vif[nm] = float(1 / (1 - r2))
    out["vif"] = vif
    lam = json.load(open(RES / "wu1_fit.json"))["lambda"]

    def fit(a, use_int, use_c, use_z):
        Z = a[Zc].to_numpy(float); mu, sd = Z.mean(0), Z.std(0)
        cols = ([np.ones(len(a))] if use_int else []) + ([a.c.to_numpy(float)] if use_c else []) + ([(Z - mu) / sd] if use_z else [])
        X = np.column_stack(cols); w = a.w.to_numpy(float); A = X.T @ (X * w[:, None])
        if use_z:
            k = int(use_int) + int(use_c); A[k:, k:] += lam * np.eye(4)
        return np.linalg.solve(A, X.T @ (w * a.y.to_numpy(float))), mu, sd

    def apply(b, coef, mu, sd, use_int, use_c, use_z, parts):
        Z = (b[Zc].to_numpy(float) - mu) / sd; k = 0; p = np.zeros(len(b))
        if use_int:
            p += coef[k] if "int" in parts else 0.0; k += 1
        if use_c:
            p += coef[k] * b.c.to_numpy(float) if "c" in parts else 0.0; k += 1
        if use_z:
            p += Z @ coef[k:k + 4] if "z" in parts else 0.0
        return p

    specs = {"M0_incumbent": None,
             "M1_int_c": (True, True, False, ("int", "c")),
             "M2_z_only_fit_and_applied": (False, False, True, ("z",)),
             "M3_full_fit_full_applied": (True, True, True, ("int", "c", "z")),
             "M4_full_fit_z_applied_AS_IMPLEMENTED": (True, True, True, ("z",)),
             "M5_int_z": (True, False, True, ("int", "z"))}
    cv = {}
    for nm, sp in specs.items():
        tot, lvl = 0.0, []
        for tr, te in ((2022, 2023), (2023, 2022)):
            a, b = x[x.season == tr], x[x.season == te]
            if sp is None:
                p = np.zeros(len(b))
            else:
                coef, mu, sd = fit(a, *sp[:3]); p = apply(b, coef, mu, sd, *sp)
            tot += wsse(b.y.to_numpy(float), p, b.w.to_numpy(float)); lvl.append(float(np.average(p, weights=b.w)))
        cv[nm] = {"cv_wsse": tot, "mean_applied_eff_per100": lvl}
    base = cv["M0_incumbent"]["cv_wsse"]
    for v in cv.values():
        v["reduction_pct_vs_incumbent"] = 100 * (base - v["cv_wsse"]) / base
    out["cv_2fold_season"] = cv
    coef, mu, sd = fit(x, True, True, True)
    out["full_fit_all_est"] = {"intercept": coef[0], "control_c": coef[1], "beta_std": coef[2:].tolist(), "mean_c": float(np.average(x.c, weights=x.w)),
                               "implied_omitted_level_at_mean_c": float(coef[0] + coef[1] * np.average(x.c, weights=x.w)),
                               "sd_of_omitted_term_eff": float(np.std(coef[0] + coef[1] * x.c))}
    out["factor_snr"] = factor_snr()
    json.dump(out, open(RES / "s14r_wu1_diag.json", "w"), indent=1, default=float); SG.log(json.dumps(out, default=float)[:3000])


def factor_snr():
    """Per factor and season (2021-2023): full-season WLS o + d + hca (lambda 1e-3, no decay), unit noise variance,
    between-team variance of offense / defense effects net of estimation noise, implied ridge lambda = s2_unit / tau2
    (same weight units as WU1: w = exposure / mean exposure), and year-over-year persistence of the effects."""
    Gm = SG.G(); L = SG.side_long(Gm); res = {}; eff = {}
    for f in FF:
        res[f] = {}
        for s in (2021, 2022, 2023):
            h = L[(L.season == s) & np.isfinite(L[f"v_{f}"]) & (L[f"e_{f}"] > 0)]
            ts = sorted(set(h.o) | set(h.d)); ix = {t: i for i, t in enumerate(ts)}; n = len(ts); m = 2 * n + 2
            e = h[f"e_{f}"].to_numpy(float); w = e / e.mean(); y = h[f"v_{f}"].to_numpy(float)
            X = np.zeros((len(h), m)); r = np.arange(len(h))
            X[r, h.o.map(ix).to_numpy()] = 1; X[r, n + h.d.map(ix).to_numpy()] = 1; X[:, 2 * n] = 1; X[:, 2 * n + 1] = h["loc"].to_numpy(float)
            A = X.T @ (X * w[:, None]) + 1e-3 * np.eye(m)
            for blk in (slice(0, n), slice(n, 2 * n)):
                A[blk, blk] += 1e3 / n
            th = np.linalg.solve(A, X.T @ (w * y)); rr = y - X @ th
            s2 = float((w * rr ** 2).sum() / (len(h) - 2 * n - 2)); Ai = np.linalg.inv(A)
            dv = np.diag(Ai) * s2
            to = float(np.var(th[:n]) - dv[:n].mean()); td = float(np.var(th[n:2 * n]) - dv[n:2 * n].mean())
            res[f][s] = {"games_sides": len(h), "teams": n, "s2_unit": s2, "tau2_off": to, "tau2_def": td,
                         "implied_lambda_off": s2 / to if to > 0 else None, "implied_lambda_def": s2 / td if td > 0 else None,
                         "mean_value": float(np.average(y, weights=w)), "hca": float(th[2 * n + 1])}
            eff[(f, s)] = (pd.Series(th[:n], index=ts), pd.Series(th[n:2 * n], index=ts))
        for s in (2022, 2023):
            po = pd.concat([eff[(f, s - 1)][0], eff[(f, s)][0]], axis=1, join="inner").corr().iloc[0, 1]
            pdd = pd.concat([eff[(f, s - 1)][1], eff[(f, s)][1]], axis=1, join="inner").corr().iloc[0, 1]
            res[f][s]["yoy_corr_off"], res[f][s]["yoy_corr_def"] = float(po), float(pdd)
    return res


def wu3():
    f = json.load(open(RES / "wu3_fit.json")); Gm = SG.G(); ch = SG.chain(Gm)
    P = pd.concat([SG.kf_season(Gm[Gm.season == s], SG.prior_of(s, ch), f["q_O"], f["q_D"], f["q_P"])[1] for s in SG.EST], ignore_index=True)
    h = pd.read_parquet(SG.S12 / "inc_hist.parquet")
    d = P.merge(h, on="game_id", suffixes=("_k", "_i")).merge(Gm[["game_id", "season", "game_date_et", "home_pts", "away_pts"]], on="game_id")
    yt, ym = d.home_pts + d.away_pts, d.home_pts - d.away_pts
    d["rt_k"], d["rt_i"] = yt - (d.exp_home_k + d.exp_away_k), yt - (d.exp_home_i + d.exp_away_i)
    d["rm_k"], d["rm_i"] = ym - (d.exp_home_k - d.exp_away_k), ym - (d.exp_home_i - d.exp_away_i)
    d["ym"] = d.game_date_et.dt.strftime("%Y-%m")
    t = d.groupby(["season", "ym"]).agg(n=("rt_k", "size"), total_bias_wu3=("rt_k", "mean"), total_bias_inc=("rt_i", "mean"),
                                        total_mse_wu3=("rt_k", lambda v: float((v ** 2).mean())), total_mse_inc=("rt_i", lambda v: float((v ** 2).mean())),
                                        margin_mse_wu3=("rm_k", lambda v: float((v ** 2).mean())), margin_mse_inc=("rm_i", lambda v: float((v ** 2).mean())))
    t = t.reset_index(); t["d_total_mse"] = t.total_mse_wu3 - t.total_mse_inc
    out = {"rows": len(d), "by_month": t.round(4).to_dict(orient="records"),
           "season": d.groupby("season").apply(lambda g: {"total_bias_wu3": float(g.rt_k.mean()), "total_bias_inc": float(g.rt_i.mean()),
                                                         "d_total_mse": float((g.rt_k ** 2 - g.rt_i ** 2).mean()),
                                                         "d_margin_mse": float((g.rm_k ** 2 - g.rm_i ** 2).mean())}).to_dict()}
    json.dump(out, open(RES / "s14r_wu3_diag.json", "w"), indent=1, default=float); SG.log(json.dumps(out["season"], default=float))
    SG.log(t[["season", "ym", "n", "total_bias_wu3", "total_bias_inc", "d_total_mse"]].round(2).to_string())


if __name__ == "__main__":
    {"prep": prep, "wu1": wu1, "wu3": wu3}[sys.argv[1]]()
