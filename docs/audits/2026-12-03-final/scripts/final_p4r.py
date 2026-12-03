"""Final player candidate P4R (docs/audits/2026-12-03-final/PROTOCOL_FINAL_PLAYER_P4R.json, 1849ed3): WU4-C game-script
minutes with constrained, reliability-weighted allocation and partially pooled sensitivity. Research venv, cwd = read-only
S12 QA root (as s14f_player.py); outputs to S14_WORK / S14_RES.

    final_p4r.py selftest          synthetic + real-path verification (blocks simulation on failure)
    final_p4r.py fit               chronological lam_gamma selection + F2025 fit -> RES/final_p4r_fit.json
    final_p4r.py sim ARM K N       ARM in P4R, P4R5C on F2026 chunk K of N
    final_p4r.py merge ARM N
    final_p4r.py gate ARM          WU4-C registered gate (unchanged) [+ WU5-C gate for P4R5C] -> RES/final_gate_ARM.json
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

import s14f_player as SP

S, R, RES = SP.S, SP.R, SP.RES
KEYS, EVAL, TRAIN = SP.KEYS, SP.EVAL, SP.TRAIN
TIERS = list(R.TIERS)
WU4 = json.load(open(RES / "s14f_wu4c_fit.json"))
C_T = WU4["centering_EabsM"]
log = SP.log


# ============================================================================ allocation (KKT, vectorized)
def allocate(d, w, q, lo, hi, tg):
    """min sum (d' - d)^2 / w  s.t.  sum q d' = 0 per group, lo <= d' <= hi; rows with w <= 0 are protected (d' = 0).
    Returns (d', suppressed_group_mask_per_row)."""
    act = (w > 0) & (q > 0)
    if np.issubdtype(np.asarray(tg).dtype, np.integer):
        g = np.asarray(tg); G = int(g.max()) + 1 if len(g) else 0
    else:
        _, g = np.unique(tg, return_inverse=True); G = int(g.max()) + 1 if len(g) else 0
    a = np.where(act, w * q, 0.0)
    num = np.bincount(g, np.where(act, q * d, 0.0), G); den = np.bincount(g, a * q, G)
    lam = np.where(den > 0, num / np.where(den > 0, den, 1.0), 0.0)
    dp = np.where(act, d - lam[g] * a, 0.0)
    viol = act & ((dp < lo - 1e-12) | (dp > hi + 1e-12))
    sup = np.zeros(G, bool)
    if viol.any():
        bt = np.unique(g[viol]); m = np.isin(g, bt) & act
        gi = np.searchsorted(bt, g[m]); Lb, Hb = np.full(len(bt), -1e6), np.full(len(bt), 1e6)
        dm, am, qm, lom, him = d[m], a[m], q[m], lo[m], hi[m]
        f = lambda lv: np.bincount(gi, qm * np.clip(dm - lv[gi] * am, lom, him), len(bt))  # noqa: E731
        feas = (f(Lb) >= -1e-9) & (f(Hb) <= 1e-9)
        for _ in range(200):
            mid = (Lb + Hb) / 2; s = f(mid)
            Lb = np.where(s > 0, mid, Lb); Hb = np.where(s > 0, Hb, mid)
            if np.max(Hb - Lb) < 1e-13:
                break
        lv = (Lb + Hb) / 2
        sol = np.clip(dm - lv[gi] * am, lom, him)
        # exact zero-sum on the final active set (free rows absorb the bisection residual)
        res = np.bincount(gi, qm * sol, len(bt)); free = (sol > lom + 1e-12) & (sol < him - 1e-12)
        fd = np.bincount(gi, np.where(free, am * qm, 0.0), len(bt))
        sol = np.where(free, sol - (res / np.where(fd > 0, fd, 1.0))[gi] * am, sol)
        bad = ~feas | (np.abs(np.bincount(gi, qm * sol, len(bt))) > 1e-8) | (fd <= 0) & (np.abs(res) > 1e-8)
        sol = np.where(bad[gi], 0.0, sol)
        dp[m] = sol; sup[bt[bad]] = True
    return dp, sup[g]


# ============================================================================ design
def design(d, mu2, cent=None):
    tier = d["role_tier"].astype(str).to_numpy(); ti = np.array([TIERS.index(t) for t in tier])
    A = SP.margin_feature(d)
    x = (A - np.array([C_T[t] for t in TIERS])[ti]) / 10.0
    n = d["h_app_n"].fillna(0).to_numpy(float)
    cv = (d["sigma_nat"] / d["mu_nat"].clip(lower=0.5)).to_numpy(float)
    stab = (d["h_app_n"].fillna(0) / d["tgi"].clip(lower=1)).to_numpy(float)
    F = np.column_stack([mu2 / 10.0, cv, stab])
    if cent is None:
        pl = (d["played"] > 0).to_numpy()
        cent = {t: F[pl & (tier == t)].mean(0).tolist() for t in TIERS}
    F = F - np.array([cent[t] for t in TIERS])[ti]
    return {"ti": ti, "x": x, "n": n, "F": F, "absent": d["absent"].to_numpy(bool), "tg": pd.factorize(d["tg"])[0]}, cent


def adjust(par, X, base, q):
    th, dl, ga, kap = np.array(par["theta"]), np.array(par["delta"]), np.array(par["gamma"]), float(par["kappa"])
    r = X["n"] / (X["n"] + kap)
    prot = (r <= 0) | X["absent"] | (q <= 0) | ~np.isfinite(X["x"]) | ~np.isfinite(base)
    xs = np.where(prot, 0.0, X["x"])
    thi = th[X["ti"]] + X["F"] @ ga
    dr = np.where(prot, 0.0, base * (np.exp(thi * xs * r) - 1.0))
    w = np.where(prot, 0.0, r * base)
    lo = np.minimum(0.0, 1.0 - base); hi = np.maximum(0.0, np.maximum(38.0, base) - base)
    dp, sup = allocate(dr, w, q, lo, hi, X["tg"])
    s = np.where(prot | sup, 1.0, np.exp(dl[X["ti"]] * xs * r))
    dp = np.where(prot, 0.0, dp)
    return dp, s, prot, sup


def par_of(v):
    return {"theta": v[0:3].tolist(), "delta": v[3:6].tolist(), "gamma": v[6:9].tolist(), "kappa": float(np.exp(v[9]))}


# ============================================================================ fit
def fit():
    d = SP.rows([TRAIN]); fp = json.load(open(SP.S12R / f"fit_{TRAIN}.json"))
    e = d[KEYS].merge(pd.read_parquet(SP.S12W / f"eval_{TRAIN}_R_RD.parquet")[KEYS + ["Ecm", "Vcm", "p"]], on=KEYS, how="left", validate="one_to_one")
    mu2, _, _, _ = S.redistribute(d, fp["R"]["kappa"], fp["R"]["gamma"], fp["R"]["lambda"])
    X, cent = design(d, mu2)
    Ecm, Vcm, q = e.Ecm.to_numpy(float), e.Vcm.to_numpy(float), e.p.to_numpy(float)
    q = np.where(X["absent"], 0.0, q)
    y = d["y_min"].fillna(0).to_numpy(float); pl = (d["played"] > 0).to_numpy() & d["y_min"].notna().to_numpy()
    sd0 = np.sqrt(np.maximum(np.nan_to_num(Vcm, nan=1e-6), 1e-6)); base = np.nan_to_num(Ecm, nan=0.0)
    tip = pd.to_datetime(d["tip"], utc=True); cutd = tip.quantile(0.6)
    tr_g = (tip < cutd).to_numpy()
    keep = (X["n"] > 0) & ~X["absent"] & (q > 0) & np.isfinite(X["x"]) & np.isfinite(Ecm)        # static part of `prot`
    X = {k: (v[keep] if isinstance(v, np.ndarray) and len(v) == len(keep) else v) for k, v in X.items()}
    X["tg"] = pd.factorize(X["tg"])[0]
    Ecm, Vcm, q, y, pl, sd0, base, tr_g = Ecm[keep], Vcm[keep], q[keep], y[keep], pl[keep], sd0[keep], base[keep], tr_g[keep]
    log("fit rows (statically unprotected)", int(keep.sum()), "of", len(keep))

    def obj(v, rows_mask, lg):
        dp, s, prot, _ = adjust(par_of(v), X, base, q)
        k = rows_mask & pl & ~prot & (Vcm > 0)
        return float(SP.crps_g(base[k] + dp[k], sd0[k] * s[k], y[k]).mean() + 1e-4 * (v[:6] @ v[:6]) + lg * (v[6:9] @ v[6:9]))

    def score(v, rows_mask):
        dp, s, prot, _ = adjust(par_of(v), X, base, q)
        k = rows_mask & pl & ~prot & (Vcm > 0)
        return float(SP.crps_g(base[k] + dp[k], sd0[k] * s[k], y[k]).mean())

    import time as _t
    _t0 = _t.time(); obj(np.array([0.1] * 9 + [np.log(10.0)]), tr_g, 1e-3); log("objective eval sec", round(_t.time() - _t0, 3))
    bnds = [(-1, 1)] * 6 + [(-2, 2)] * 3 + [(np.log(0.1), np.log(200))]
    v0 = np.array([0.0] * 9 + [np.log(10.0)]); sel = {}
    for lg in (1e-4, 1e-3, 1e-2, 1e-1, 1.0):
        r = minimize(obj, v0, args=(tr_g, lg), method="L-BFGS-B", bounds=bnds, options={"maxiter": 150})
        sel[str(lg)] = {"val_crps": score(r.x, ~tr_g), "train_obj": float(r.fun), "nit": int(r.nit), "gamma": r.x[6:9].tolist()}
        log("lam_gamma", lg, sel[str(lg)])
    lg = float(min(sel, key=lambda k: sel[k]["val_crps"]))
    r = minimize(obj, v0, args=(np.ones(len(base), bool), lg), method="L-BFGS-B", bounds=bnds, options={"maxiter": 200})
    par = par_of(r.x)
    dp, s, prot, sup = adjust(par, X, base, q)
    k = pl & ~prot & (Vcm > 0)
    out = {"trained_on": TRAIN, "lam_gamma_selection": sel, "lam_gamma": lg, **par, "centering_F": cent, "centering_EabsM": C_T,
           "success": bool(r.success), "nit": int(r.nit), "rows_fit": int(k.sum()), "protected_rows": int(prot.sum()),
           "suppressed_team_rows": int(sup.sum()), "crps_train_incumbent": float(SP.crps_g(base[k], sd0[k], y[k]).mean()),
           "crps_train_fitted": score(r.x, np.ones(len(base), bool)),
           "max_abs_team_sum_qd": float(np.abs(pd.Series(q * dp).groupby(X["tg"]).sum()).max())}
    json.dump(out, open(RES / "final_p4r_fit.json", "w"), indent=1); log(json.dumps(out))


# ============================================================================ arm
_arm = SP.arm_table


def arm_table(d, arm, fp, par=None):
    if arm not in ("P4R", "P4R5C"):
        return _arm(d, arm, fp)
    T, mus = _arm(d, "R_RD", fp)
    if arm == "P4R5C":                     # amendment A1: WU5-C qualifying component only (FG3M factor)
        f = d[SP.KEYS].merge(pd.read_parquet(S.WORK / "f5c_factor_F2026.parquet"), on=SP.KEYS, how="left", validate="one_to_one")
        mus["FG3M"] = mus["FG3M"] * f["f5c_f3"].fillna(1.0).to_numpy()
    par = par or json.load(open(RES / "final_p4r_fit.json"))
    mu2, _, _, _ = S.redistribute(d, fp["R"]["kappa"], fp["R"]["gamma"], fp["R"]["lambda"])
    X, _ = design(d, mu2, par["centering_F"])
    dp, s, prot, sup = adjust(par, X, mu2, T["q"].to_numpy(float))
    ch = ~prot & ((dp != 0) | (s != 1))
    l, sc, bn = S.H.b1_params(mu2 + dp, d["sigma_nat"].to_numpy(float) * s)
    ch &= np.isfinite(l)
    for s_ in (0, 1):
        T[f"loc{s_}"] = np.where(ch, l, T[f"loc{s_}"]); T[f"sc{s_}"] = np.where(ch, sc, T[f"sc{s_}"])
        T[f"bn{s_}"] = np.where(ch, bn, T[f"bn{s_}"]).astype(int)
    arm_table.last = {"dp": dp, "s": s, "prot": prot, "sup": sup, "mu2": mu2}
    return T, mus


S.arm_table = arm_table


# ============================================================================ selftest
def selftest():
    out = {}
    # synthetic roster: 8 players, 2 protected, one infeasible group
    d = np.array([3.0, -2.0, 1.5, 0.5, 0.0, 4.0, -1.0, 2.0]); w = np.array([10, 8, 6, 4, 0, 0, 5, 3.0]); q = np.array([.9, .9, .8, .7, .9, .5, .6, .4])
    base = np.array([30, 28, 22, 15, 20, 10, 37.5, 2.0]); lo = np.minimum(0, 1 - base); hi = np.maximum(0, np.maximum(38, base) - base)
    tg = np.zeros(8, int); dp, sup = allocate(d, w, q, lo, hi, tg)
    out["syn_sum_qd"] = float((q * dp).sum()); out["syn_protected_zero"] = bool((dp[w == 0] == 0).all())
    out["syn_bounds"] = bool(((dp >= lo - 1e-12) & (dp <= hi + 1e-12)).all()); out["syn_suppressed"] = bool(sup.any())
    dz, _ = allocate(np.zeros(8), w, q, lo, hi, tg); out["syn_zero_in_zero_out"] = bool((dz == 0).all())
    # tight bounds forcing clipping
    base2 = np.array([37.9, 37.9, 37.9, 1.05, 1.05, 20, 20, 20]); lo2 = np.minimum(0, 1 - base2); hi2 = np.maximum(0, np.maximum(38, base2) - base2)
    d2 = np.array([5.0, 5.0, 5.0, -3.0, -3.0, 0.1, 0.1, 0.1]); dp2, sup2 = allocate(d2, np.ones(8), np.ones(8), lo2, hi2, tg)
    out["clip_sum"] = float(dp2.sum()); out["clip_bounds"] = bool(((dp2 >= lo2 - 1e-12) & (dp2 <= hi2 + 1e-12)).all()); out["clip_suppressed"] = bool(sup2.any())
    # infeasible-by-construction (NaN input) fails safe
    d3 = d.copy(); d3[0] = np.nan; dp3, sup3 = allocate(np.nan_to_num(d3, nan=1e9), w, q, lo, hi, tg)
    out["extreme_input_sum"] = float((q * dp3).sum()); out["extreme_bounds"] = bool(((dp3 >= lo - 1e-9) & (dp3 <= hi + 1e-9)).all())
    # real path: 3 F2026 games through arm + S.sim
    rows = SP.rows([EVAL]); fp = json.load(open(SP.S12R / f"fit_{EVAL}.json"))
    gs = sorted(rows.game_id.unique())[::4000][:3]
    zero = {"theta": [0, 0, 0], "delta": [0, 0, 0], "gamma": [0, 0, 0], "kappa": 1.0, "centering_F": None}
    big = {"theta": [0.8, 0.8, 0.8], "delta": [0.2, 0.2, 0.2], "gamma": [0.3, 0.5, 0.4], "kappa": 1.0, "centering_F": None}
    X, cent = design(rows, S.redistribute(rows, fp["R"]["kappa"], fp["R"]["gamma"], fp["R"]["lambda"])[0])
    zero["centering_F"] = big["centering_F"] = cent
    Tb, mb = _arm(rows, "R_RD", fp)
    Tz, mz = arm_table(rows, "P4R", fp, zero)
    out["zero_table_identical"] = bool(all(np.array_equal(Tz[c].to_numpy(), Tb[c].to_numpy()) for c in Tb.columns))
    Tg, mg = arm_table(rows, "P4R", fp, big); L = arm_table.last
    pr = L["prot"]
    out["big_rows_changed"] = int((~pr & (L["dp"] != 0)).sum()); out["big_protected_rows"] = int(pr.sum())
    out["big_protected_table_identical"] = bool(all(np.array_equal(Tg[c].to_numpy()[pr], Tb[c].to_numpy()[pr]) for c in Tb.columns))
    out["big_q_identical_all"] = bool(np.array_equal(Tg["q"].to_numpy(), Tb["q"].to_numpy()))
    out["big_absent_q_zero"] = bool((Tg["q"].to_numpy()[rows["absent"].to_numpy(bool)] == 0).all())
    out["big_max_team_sum_qd"] = float(np.abs(pd.Series(Tg["q"].to_numpy() * L["dp"]).groupby(rows["tg"].to_numpy()).sum()).max())
    base = L["mu2"]; out["big_bounds"] = bool(((base + L["dp"] >= np.minimum(base, 1.0) - 1e-9) & (base + L["dp"] <= np.maximum(38.0, base) + 1e-9)).all())
    out["big_cold_no_history_all_protected"] = bool(pr[(rows["cold_start_class"] == "COLD_NO_HISTORY").to_numpy()].all())
    out["big_mus_identical"] = bool(all(np.array_equal(mg[k], mb[k]) for k in mb))
    # simulated outputs (CRN): zero == R_RD everywhere; big == R_RD on protected rows
    base_e = pd.read_parquet(SP.S12W / f"eval_{EVAL}_R_RD.parquet")
    keep = SP.S.RES
    try:
        SP.S.RES = SP.S12R
        S.arm_table = lambda dd, arm, f: arm_table(dd, "P4R", f, zero); ez = S.sim("P4R", EVAL, set(gs))
        S.arm_table = lambda dd, arm, f: arm_table(dd, "P4R", f, big); eg = S.sim("P4R", EVAL, set(gs))
    finally:
        SP.S.RES = keep; S.arm_table = arm_table
    cols = ["Ecm", "Vcm", "crps_c", "crps_u", "ll", "PTS", "REB", "PRA"]
    bz = ez[KEYS].merge(base_e, on=KEYS, how="left"); bg = eg[KEYS].merge(base_e, on=KEYS, how="left")
    out["sim_zero_max_abs_diff"] = float(max(np.nanmax(np.abs(ez[c].to_numpy(float) - bz[c].to_numpy(float))) for c in cols))
    pk = eg[KEYS].merge(rows[KEYS].assign(_pr=pr), on=KEYS, how="left")["_pr"].to_numpy(bool)
    out["sim_big_protected_max_abs_diff"] = float(max(np.nanmax(np.abs(eg[c].to_numpy(float)[pk] - bg[c].to_numpy(float)[pk])) for c in ["Ecm", "Vcm", "crps_c", "crps_u", "ll"]))
    out["sim_big_unprotected_changed_rows"] = int((np.abs(eg["Ecm"].to_numpy(float)[~pk] - bg["Ecm"].to_numpy(float)[~pk]) > 1e-9).sum())
    out["sim_games"] = list(gs); out["sim_rows"] = int(len(eg)); out["sim_protected_rows"] = int(pk.sum())
    ok = (abs(out["syn_sum_qd"]) < 1e-8 and out["syn_protected_zero"] and out["syn_bounds"] and out["syn_zero_in_zero_out"]
          and abs(out["clip_sum"]) < 1e-8 and out["clip_bounds"] and abs(out["extreme_input_sum"]) < 1e-6 and out["extreme_bounds"]
          and out["zero_table_identical"] and out["big_protected_table_identical"] and out["big_q_identical_all"] and out["big_absent_q_zero"]
          and out["big_max_team_sum_qd"] < 1e-8 and out["big_bounds"] and out["big_cold_no_history_all_protected"] and out["big_mus_identical"]
          and out["sim_zero_max_abs_diff"] < 1e-9 and out["sim_big_protected_max_abs_diff"] < 1e-9 and out["sim_big_unprotected_changed_rows"] > 0)
    out["pass"] = bool(ok)
    json.dump(out, open(RES / "final_p4r_selftest.json", "w"), indent=1, default=str); log(json.dumps(out, default=str))
    if not ok:
        raise SystemExit("P4R_SELFTEST_FAILED")


# ============================================================================ sim / merge / gate
def sim(arm, k, n):
    part = set(np.array_split(np.array(SP.games(), dtype=object), n)[k])
    SP.sim_games(arm, part).to_parquet(S.WORK / f"eval_{EVAL}_{arm}.part{k}.parquet", index=False); log("part", arm, k)


def gate(arm):
    link =S.WORK / f"eval_{EVAL}_R_RD.parquet"
    if not link.exists():
        link.symlink_to(SP.S12W / f"eval_{EVAL}_R_RD.parquet")
    S.report(EVAL, arm, "R_RD")
    r = json.load(open(S.RES / f"cmp_{EVAL}_{arm}_vs_R_RD.json")); lv = r["overall"]["levels_a"]
    stats12 = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV", "PRA", "PR", "PA", "RA", "STOCKS"]
    prot = ["tier=TOP5_MINUTES", "tier=ROTATION_6_8", "tier=BENCH_9PLUS", "cold=COLD_NO_HISTORY"]
    D = lambda key, s: r[key]["delta"][s]  # noqa: E731
    g = {"overall_crps_c_ub_lt0": D("overall", "crps_c")["ci"][1] < 0, "overall_crps_u_ub_lt0": D("overall", "crps_u")["ci"][1] < 0,
         "stats_ub_le_0.005_level": all(D("overall", s)["ci"][1] <= 0.005 * lv[s] for s in stats12),
         "protected": {k: {"crps_c_point_le0": D(k, "crps_c")["delta"] <= 0, "crps_u_point_le0": D(k, "crps_u")["delta"] <= 0,
                           "stats_point_le_0.005": all(D(k, s)["delta"] <= 0.005 * lv[s] for s in stats12)} for k in prot}}
    g["pass"] = bool(g["overall_crps_c_ub_lt0"] and g["overall_crps_u_ub_lt0"] and g["stats_ub_le_0.005_level"] and all(all(v.values()) for v in g["protected"].values()))
    out = {"arm": arm, "P4R_gate": g,
           "effects": {k: {"played": r[k]["played"], **{m: [D(k, m)["delta"], *D(k, m)["ci"]] for m in ["crps_c", "crps_u"] + stats12}} for k in ["overall"] + prot}}
    if arm == "P4R5C":                     # amendment A1: union with the WU5-C FG3M component
        p3 = SP.boot_p(arm, "FG3M")
        g3 = {"ub_lt0": D("overall", "FG3M")["ci"][1] < 0, "p": p3, "p_x2": min(1.0, 2 * p3),
              "protected_points": all(D(k, "FG3M")["delta"] <= 0.005 * lv["FG3M"] for k in prot)}
        g3["pass"] = bool(g3["ub_lt0"] and g3["p_x2"] <= 0.05 and g3["protected_points"])
        out["P5C_FG3M_gate"] = g3
        out["pass_union"] = bool(g["pass"] and g3["pass"])
    json.dump(out, open(RES / f"final_gate_{arm}.json", "w"), indent=1, default=bool); log(json.dumps(out, default=bool)[:3000])


if __name__ == "__main__":
    c = sys.argv[1]
    {"selftest": selftest, "fit": fit, "sim": lambda: sim(sys.argv[2], int(sys.argv[3]), int(sys.argv[4])),
     "merge": lambda: SP.merge(sys.argv[2], int(sys.argv[3])), "gate": lambda: gate(sys.argv[2])}[c]()
