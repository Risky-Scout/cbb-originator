"""S14-FINAL player challengers on the unchanged S12 harness (PROTOCOL_S14F_PLAYER.json, 869bc1a). Research venv; cwd = the
read-only S12 QA root; outputs to S14_WORK / S14_RES.

    s14f_player.py wu4c_fit              F2025 fit (theta, delta, kappa) -> RES/s14f_wu4c_fit.json
    s14f_player.py wu5c_fit              k_r, league rates, omega on F2025; F2026 factors -> WORK/f5c_factor_F2026.parquet
    s14f_player.py crncheck              25 R_RD F2026 games re-simulated == eval_F2026_R_RD
    s14f_player.py sim ARM K N           ARM in P4C, P5C, P4C5C on F2026 chunk K of N
    s14f_player.py merge ARM N
    s14f_player.py gate ARM              S12 report(F2026, ARM, R_RD) + registered gate -> RES/s14f_gate_ARM.json
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import ndtr

import s12_harness as S
from cbb_platform.prod import rotation_s9 as R

S.WORK = Path(os.environ["S14_WORK"]); S.RES = RES = Path(os.environ["S14_RES"])
S12W = Path(os.environ.get("S12_WORK", "work")); S12R = Path(os.environ.get("S12_RES", "results"))
GSP = Path(os.environ["GSP_OUT"]); F5 = Path(os.environ["F5_DIR"])
KEYS = ["game_id", "team_id", "player_id"]
EVAL, TRAIN = "F2026", "F2025"
SEASON_OF = {"F2025": 2025, "F2026": 2026}
_arm = S.arm_table


def rows(folds):
    return pd.concat([pd.read_parquet(S12W / f"rows12_{f}.parquet") for f in folds], ignore_index=True)


S.rows = rows


def log(*a):
    print(*a, flush=True)


# ============================================================================ WU4-C
def margin_feature(d):
    G = pd.read_parquet(GSP / "games.parquet", columns=["game_id", "home", "away"])
    I = pd.read_parquet(GSP / "inc.parquet", columns=["game_id", "inc_home", "inc_away", "inc_sd_m"]).merge(G, on="game_id")
    m = d[KEYS].merge(I, on="game_id", how="left")
    em = np.where(m.team_id == m.home, m.inc_home - m.inc_away, np.where(m.team_id == m.away, m.inc_away - m.inc_home, np.nan))
    sd = m.inc_sd_m.to_numpy(float)
    A = sd * np.sqrt(2 / np.pi) * np.exp(-em ** 2 / (2 * sd ** 2)) + em * (1 - 2 * ndtr(-em / sd))
    return A


def crps_g(m, s, y):
    z = (y - m) / s
    return s * (z * (2 * ndtr(z) - 1) + 2 * np.exp(-0.5 * z * z) / np.sqrt(2 * np.pi) - 1 / np.sqrt(np.pi))


def wu4c_design(d, A, c):
    tier = d["role_tier"].astype(str).to_numpy()          # incumbent hash-free role tier (the report's tier column)
    X = np.zeros((len(d), 3))
    for j, t in enumerate(R.TIERS):
        k = (tier == t) & np.isfinite(A)
        X[k, j] = (A[k] / 10.0) - c[t] / 10.0
    return X, d["h_app_n"].fillna(0).to_numpy(float)


def wu4c_apply(par, X, n, base_mu, p, tg):
    th, dl, kap = np.array(par["theta"]), np.array(par["delta"]), par["kappa"]
    r = n / (n + kap)
    g = np.exp((X @ th) * r); sdm = np.exp((X @ dl) * r)
    num = pd.Series(p * base_mu).groupby(tg).transform("sum").to_numpy()
    den = pd.Series(p * base_mu * g).groupby(tg).transform("sum").to_numpy()
    rho = np.where(den > 0, num / np.where(den > 0, den, 1.0), 1.0)
    return g * rho, sdm


def wu4c_fit():
    d = rows([TRAIN]); e = d[KEYS].merge(pd.read_parquet(S12W / f"eval_{TRAIN}_R_RD.parquet")[KEYS + ["Ecm", "Vcm", "p"]], on=KEYS, how="left", validate="one_to_one")
    A = margin_feature(d); pl = (d["played"] > 0).to_numpy() & d["y_min"].notna().to_numpy()
    tier = d["role_tier"].astype(str).to_numpy()
    c = {t: float(np.nanmean(A[pl & (tier == t) & np.isfinite(A)])) for t in R.TIERS}
    X, n = wu4c_design(d, A, c); tg = d["tg"].to_numpy(); Ecm, Vcm, p = e.Ecm.to_numpy(float), e.Vcm.to_numpy(float), e.p.to_numpy(float)
    y = d["y_min"].fillna(0).to_numpy(float); k = pl & np.isfinite(A) & (Vcm > 0)
    sd0 = np.sqrt(np.maximum(Vcm, 1e-6))

    def obj(v):
        par = {"theta": v[:3], "delta": v[3:6], "kappa": float(np.exp(v[6]))}
        f, s = wu4c_apply(par, X, n, Ecm, p, tg)
        return float(crps_g(Ecm[k] * f[k], sd0[k] * s[k], y[k]).mean() + 1e-4 * (v[:6] @ v[:6]))
    v0 = np.array([0, 0, 0, 0, 0, 0, np.log(10.0)])
    r = minimize(obj, v0, method="L-BFGS-B", bounds=[(-1, 1)] * 6 + [(np.log(0.1), np.log(200))], options={"maxiter": 300})
    par = {"theta": dict(zip(R.TIERS, r.x[:3].tolist())), "delta": dict(zip(R.TIERS, r.x[3:6].tolist())), "kappa": float(np.exp(r.x[6]))}
    out = {"trained_on": TRAIN, "rows_played_with_em": int(k.sum()), "centering_EabsM": c, **par, "success": bool(r.success), "nit": int(r.nit),
           "crps_train_incumbent": float(crps_g(Ecm[k], sd0[k], y[k]).mean()), "crps_train_fitted": float(r.fun),
           "em_coverage_eval": float(np.isfinite(margin_feature(rows([EVAL]))).mean())}
    json.dump(out, open(RES / "s14f_wu4c_fit.json", "w"), indent=1); log(json.dumps(out))


# ============================================================================ WU5-C
RG = ("RIM", "JUMPER", "THREE")
V = {"RIM": 2, "JUMPER": 2, "THREE": 3}


def box():
    b = pd.read_parquet(F5 / "f5_box_2023_2026.parquet")
    s26 = pd.read_parquet(F5 / "f5_shots_2026.parquet")
    b = b.merge(s26, on=KEYS, how="left", suffixes=("", "_26"))
    for r in RG:
        for p_ in ("a", "m"):
            b[f"{p_}_{r}"] = np.where(b.season == 2026, b[f"{p_}_{r}_26"], b[f"{p_}_{r}"])
    b = b[[c for c in b.columns if not c.endswith("_26")]]
    for c in [f"{p_}_{r}" for r in RG for p_ in ("a", "m")] + ["fta", "ftm", "minutes"]:
        b[c] = b[c].fillna(0).astype(float)
    b["a_FT"], b["m_FT"] = b.fta, b.ftm
    b["knowable_at"] = pd.to_datetime(b.knowable_at, utc=True)
    return b


CNT = [f"{p_}_{r}" for r in RG + ("FT",) for p_ in ("a", "m")]


def windows(d, b, season):
    """same-season games with knowable_at < tip (w 1) + previous season (w 0.5) per harness row."""
    cur = b[b.season == season].sort_values("knowable_at").copy()
    cur[CNT] = cur.groupby("player_id")[CNT].cumsum()
    cur["knowable_at"] = cur["knowable_at"].dt.as_unit("ns")
    q = d[KEYS + ["tip"]].copy(); q["tip"] = pd.to_datetime(q.tip, utc=True).dt.as_unit("ns"); q["_i"] = np.arange(len(q))
    q = q.sort_values("tip")
    m = pd.merge_asof(q, cur[["player_id", "knowable_at"] + CNT].rename(columns={"knowable_at": "tip"}), on="tip", by="player_id",
                      allow_exact_matches=False, direction="backward").sort_values("_i")
    prev = b[b.season == season - 1].groupby("player_id")[CNT].sum() * 0.5
    W = m[CNT].fillna(0).to_numpy() + prev.reindex(m.player_id)[CNT].fillna(0).to_numpy()
    return pd.DataFrame(W, columns=CNT)


def k_and_L(b):
    k = {}
    for r in RG + ("FT",):
        ps = b[b.season.isin([2023, 2024])].groupby(["season", "player_id"])[[f"a_{r}", f"m_{r}"]].sum()
        ps = ps[ps[f"a_{r}"] >= 50]
        L = b[b.season.isin([2023, 2024])][f"m_{r}"].sum() / b[b.season.isin([2023, 2024])][f"a_{r}"].sum()
        obs = ps[f"m_{r}"] / ps[f"a_{r}"]; tau2 = float(obs.var() - (L * (1 - L) / ps[f"a_{r}"]).mean())
        k[r] = {"k": float(L * (1 - L) / tau2 - 1) if tau2 > 0 else 1000.0, "n_player_seasons": int(len(ps)), "tau2": tau2}
    Ls = {s: {r: float(b[b.season == s][f"m_{r}"].sum() / b[b.season == s][f"a_{r}"].sum()) for r in RG + ("FT",)} for s in (2024, 2025)}
    return k, Ls


def factors(Wd, k, L):
    ph = {r: (Wd[f"m_{r}"] + k[r]["k"] * L[r]) / (Wd[f"a_{r}"] + k[r]["k"]) for r in RG + ("FT",)}
    num = Wd.a_FT * ph["FT"] + sum(V[r] * Wd[f"a_{r}"] * ph[r] for r in RG); den = Wd.m_FT + sum(V[r] * Wd[f"m_{r}"] for r in RG)
    fga = sum(Wd[f"a_{r}"] for r in RG)
    fP = np.where((fga >= 20) & (den > 0), num / np.where(den > 0, den, 1), 1.0)
    f3 = np.where((Wd.a_THREE >= 10) & (Wd.m_THREE > 0), Wd.a_THREE * ph["THREE"] / np.where(Wd.m_THREE > 0, Wd.m_THREE, 1), 1.0)
    return np.asarray(fP, float), np.asarray(f3, float), (fga >= 20).to_numpy(), (Wd.a_THREE >= 10).to_numpy()


def golden(f, a=0.0, b=2.0, tol=1e-4):
    g = (np.sqrt(5) - 1) / 2; c, d = b - g * (b - a), a + g * (b - a); fc, fd = f(c), f(d)
    while b - a > tol:
        if fc < fd:
            b, d, fd = d, c, fc; c = b - g * (b - a); fc = f(c)
        else:
            a, c, fc = c, d, fd; d = a + g * (b - a); fd = f(d)
    return (a + b) / 2


def wu5c_fit():
    b = box(); k, Ls = k_and_L(b); out = {"k": k, "league_rates": Ls}
    d = rows([TRAIN]); Wd = windows(d, b, 2025)
    fP, f3, eP, e3 = factors(Wd, k, Ls[2024])
    pl = (d["played"] > 0).to_numpy() & (d["mu_nat"] > 0).to_numpy()
    for nm, f, el, col in (("PTS", fP, eP, "y_PTS"), ("FG3M", f3, e3, "y_FG3M")):
        pred = d[f"{nm}_mu_nat"].to_numpy(float) * d["y_min"].fillna(0).to_numpy(float) / d["mu_nat"].to_numpy(float)
        kk = pl & el & (pred > 0) & np.isfinite(f) & (f > 0); y = d[col].fillna(0).to_numpy(float)[kk]; pr, ff = pred[kk], np.log(f[kk])
        om = golden(lambda w: float(np.mean(pr * np.exp(w * ff) - y * (np.log(pr) + w * ff))))
        out[f"omega_{nm}"] = {"omega": om, "n": int(kk.sum()), "factor_sd": float(np.std(f[kk]))}
    de = rows([EVAL]); We = windows(de, b, 2026)
    fPe, f3e, ePe, e3e = factors(We, k, Ls[2025])
    o = de[KEYS].copy()
    o["f5c_fP"] = np.clip(fPe ** out["omega_PTS"]["omega"], 0.8, 1.25); o["f5c_f3"] = np.clip(f3e ** out["omega_FG3M"]["omega"], 0.8, 1.25)
    o.to_parquet(S.WORK / "f5c_factor_F2026.parquet", index=False)
    out["F2026_factor_summary"] = {c: {"mean": float(o[c].mean()), "sd": float(o[c].std()), "share_adjusted": float((o[c] != 1).mean()),
                                       "q05": float(o[c].quantile(.05)), "q95": float(o[c].quantile(.95))} for c in ("f5c_fP", "f5c_f3")}
    out["F2026_window_range_attempts_share_rows_with_any"] = float((We[[f"a_{r}" for r in RG]].sum(1) > 0).mean())
    json.dump(out, open(RES / "s14f_wu5c_fit.json", "w"), indent=1); log(json.dumps(out))


# ============================================================================ arms
def arm_table(d, arm, fp):
    if arm not in ("P4C", "P5C", "P4C5C"):
        return _arm(d, arm, fp)
    T, mus = _arm(d, "R_RD", fp)
    if "P4C" in arm:
        par = json.load(open(RES / "s14f_wu4c_fit.json"))
        par = {"theta": [par["theta"][t] for t in R.TIERS], "delta": [par["delta"][t] for t in R.TIERS], "kappa": par["kappa"], "c": par["centering_EabsM"]}
        A = margin_feature(d); X, n = wu4c_design(d, A, par["c"])
        mu2, _, _, _ = S.redistribute(d, fp["R"]["kappa"], fp["R"]["gamma"], fp["R"]["lambda"])
        f, s = wu4c_apply(par, X, n, mu2, T["q"].to_numpy(float), d["tg"].to_numpy())
        l, sc, bn = S.H.b1_params(mu2 * f, d["sigma_nat"].to_numpy(float) * s)
        ch = np.isfinite(A) & np.isfinite(l)
        for s_ in (0, 1):
            T[f"loc{s_}"] = np.where(ch, l, T[f"loc{s_}"]); T[f"sc{s_}"] = np.where(ch, sc, T[f"sc{s_}"]); T[f"bn{s_}"] = np.where(ch, bn, T[f"bn{s_}"]).astype(int)
    if "P5C" in arm:
        f = d[KEYS].merge(pd.read_parquet(S.WORK / "f5c_factor_F2026.parquet"), on=KEYS, how="left", validate="one_to_one")
        mus["PTS"] = mus["PTS"] * f["f5c_fP"].fillna(1.0).to_numpy(); mus["FG3M"] = mus["FG3M"] * f["f5c_f3"].fillna(1.0).to_numpy()
    return T, mus


S.arm_table = arm_table


def sim_games(arm, gs):
    S.RES, keep = S12R, S.RES                     # fit_{season}.json (R params) lives in the S12 results
    try:
        return S.sim(arm, EVAL, gs)
    finally:
        S.RES = keep


def games():
    return sorted(rows([EVAL])["game_id"].unique())


def crncheck():
    base = pd.read_parquet(S12W / f"eval_{EVAL}_R_RD.parquet"); g = games(); g = g[::max(1, len(g) // 25)][:25]
    e = sim_games("R_RD", set(g)); bb = e[KEYS].merge(base, on=KEYS, how="left")
    diff = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - bb[c].to_numpy(float)))) for c in ["Ecm", "crps_c", "crps_u", "ll", "PTS", "PRA", "FG3M"]}
    res = {"season": EVAL, "games": len(g), "rows": int(len(e)), "max_abs_diff": diff}
    json.dump(res, open(RES / "s14f_crncheck_F2026.json", "w"), indent=1); log(json.dumps(res))
    if max(diff.values()) >= 1e-6:
        raise SystemExit("CRN_MISMATCH")


def sim(arm, k, n):
    part = set(np.array_split(np.array(games(), dtype=object), n)[k])
    sim_games(arm, part).to_parquet(S.WORK / f"eval_{EVAL}_{arm}.part{k}.parquet", index=False); log("part", arm, k)


def merge(arm, n):
    e = pd.concat([pd.read_parquet(S.WORK / f"eval_{EVAL}_{arm}.part{k}.parquet") for k in range(n)], ignore_index=True)
    base = pd.read_parquet(S12W / f"eval_{EVAL}_R_RD.parquet")
    assert len(e) == len(base) and (e[KEYS].values == base[KEYS].values).all()
    unch = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - base[c].to_numpy(float)))) for c in ["p", "ll", "brier"] + (["Ecm", "crps_c", "crps_u", "REB", "AST", "STL", "BLK", "TOV", "RA", "STOCKS"] if arm == "P5C" else [])}
    e.to_parquet(S.WORK / f"eval_{EVAL}_{arm}.parquet", index=False)
    json.dump({"rows": len(e), "unchanged_max_abs_diff": unch}, open(RES / f"s14f_merge_{arm}.json", "w"), indent=1); log("merged", arm, unch)
    for k in range(n):
        (S.WORK / f"eval_{EVAL}_{arm}.part{k}.parquet").unlink()


def boot_p(arm, stat):
    d = rows([EVAL])[KEYS + ["played"]]; a = pd.read_parquet(S.WORK / f"eval_{EVAL}_{arm}.parquet"); b = pd.read_parquet(S12W / f"eval_{EVAL}_R_RD.parquet")
    x = (a[stat].to_numpy(float) - b[stat].to_numpy(float)); ok = np.isfinite(x)
    u, inv = np.unique(d.game_id.to_numpy()[ok], return_inverse=True); s_, n_ = np.bincount(inv, x[ok], len(u)), np.bincount(inv, None, len(u))
    idx = np.random.default_rng(20261129).integers(0, len(u), (1000, len(u)))
    return float(((s_[idx].sum(1) / n_[idx].sum(1)) >= 0).mean())


def gate(arm):
    link = S.WORK / f"eval_{EVAL}_R_RD.parquet"
    if not link.exists():
        link.symlink_to(S12W / f"eval_{EVAL}_R_RD.parquet")
    S.report(EVAL, arm, "R_RD")
    r = json.load(open(S.RES / f"cmp_{EVAL}_{arm}_vs_R_RD.json")); lv = r["overall"]["levels_a"]; out = {"arm": arm}
    stats12 = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV", "PRA", "PR", "PA", "RA", "STOCKS"]
    prot = ["tier=TOP5_MINUTES", "tier=ROTATION_6_8", "tier=BENCH_9PLUS", "cold=COLD_NO_HISTORY"]
    D = lambda key, s: r[key]["delta"][s]  # noqa: E731
    if "P4C" in arm:
        out["P4C"] = {"overall_crps_c_ub_lt0": D("overall", "crps_c")["ci"][1] < 0, "overall_crps_u_ub_lt0": D("overall", "crps_u")["ci"][1] < 0,
                      "stats_ub_le_0.005_level": all(D("overall", s)["ci"][1] <= 0.005 * lv[s] for s in stats12),
                      "protected": {k: {"crps_c_point_le0": D(k, "crps_c")["delta"] <= 0, "crps_u_point_le0": D(k, "crps_u")["delta"] <= 0,
                                        "stats_point_le_0.005": all(D(k, s)["delta"] <= 0.005 * lv[s] for s in stats12)} for k in prot}}
        g = out["P4C"]; g["pass"] = bool(g["overall_crps_c_ub_lt0"] and g["overall_crps_u_ub_lt0"] and g["stats_ub_le_0.005_level"]
                                          and all(all(v.values()) for v in g["protected"].values()))
    if "P5C" in arm:
        ps = {s: boot_p(arm, s) for s in ("PTS", "FG3M")}; srt = sorted(ps, key=ps.get); adj, run = {}, 0.0
        for i, s in enumerate(srt):
            run = max(run, min(1.0, (2 - i) * ps[s])); adj[s] = run
        combos = {"PTS": ["PRA", "PR", "PA"], "FG3M": []}; unchanged = ["REB", "AST", "STL", "BLK", "TOV", "RA", "STOCKS"]
        g = {}
        for s in ("PTS", "FG3M"):
            g[s] = {"ub_lt0": D("overall", s)["ci"][1] < 0, "p": ps[s], "holm": adj[s], "combos_ub": all(D("overall", c)["ci"][1] <= 0.005 * lv[c] for c in combos[s]),
                    "protected_points": all(D(k, s)["delta"] <= 0.005 * lv[s] for k in prot)}
            g[s]["pass"] = bool(g[s]["ub_lt0"] and adj[s] < 0.05 and g[s]["combos_ub"] and g[s]["protected_points"])
        if arm == "P5C":
            g["unchanged_exact_zero"] = all(abs(D("overall", c)["delta"]) == 0 for c in unchanged)
        out["P5C"] = g
    json.dump(out, open(RES / f"s14f_gate_{arm}.json", "w"), indent=1, default=bool); log(json.dumps(out, default=bool))


if __name__ == "__main__":
    c = sys.argv[1]
    {"wu4c_fit": wu4c_fit, "wu5c_fit": wu5c_fit, "crncheck": crncheck, "sim": lambda: sim(sys.argv[2], int(sys.argv[3]), int(sys.argv[4])),
     "merge": lambda: merge(sys.argv[2], int(sys.argv[3])), "gate": lambda: gate(sys.argv[2])}[c]()
