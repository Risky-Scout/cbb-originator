"""S14 WU4 (P4): expected game margin -> conditional minutes, incremental to R_RD (PROTOCOL_S14_WU4.json). Unchanged S12
harness (cwd = qa/s12-20261201, read-only); outputs to S14_WORK / S14_RES.

    s14_wu4.py feat              em (pregame incumbent signed margin for the player's team) per harness row -> WORK/p4_em_{F}.parquet
    s14_wu4.py fit SEASON        theta (location), delta (dispersion) on the OTHER season's played rows -> RES/p4_fit_{SEASON}.json
    s14_wu4.py crncheck SEASON   25 games of R_RD re-simulated == eval_{SEASON}_R_RD
    s14_wu4.py sim SEASON K N    P4 on game chunk K of N
    s14_wu4.py merge SEASON N    parts -> eval_{SEASON}_P4 (row order == R_RD), unchanged-column check
    s14_wu4.py report SEASON     S12 report(SEASON, P4, R_RD) + role bias -> RES/cmp_{SEASON}_P4_vs_R_RD.json
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

import s12_harness as S
from cbb_platform.prod import rotation_s9 as R

S.WORK = Path(os.environ["S14_WORK"]); S.RES = P4RES = Path(os.environ["S14_RES"])
S12W = Path(os.environ.get("S12_WORK", "work")); S12R = Path(os.environ.get("S12_RES", "results"))
GSP = Path(os.environ["GSP_OUT"])
KEYS = ["game_id", "team_id", "player_id"]
OTHER = {"F2025": "F2026", "F2026": "F2025"}
PEN = 1e-3
_arm, _rows = S.arm_table, S.rows


def rows(folds):                      # harness rows / R_RD evaluations stay in the read-only S12 work dir
    return pd.concat([pd.read_parquet(S12W / f"rows12_{f}.parquet") for f in folds], ignore_index=True)


S.rows = rows


def feat():
    G = pd.read_parquet(GSP / "games.parquet", columns=["game_id", "home", "away"])
    I = pd.read_parquet(GSP / "inc.parquet", columns=["game_id", "inc_home", "inc_away"]).merge(G, on="game_id")
    for f in ("F2025", "F2026"):
        d = rows([f])[KEYS]
        m = d.merge(I, on="game_id", how="left")
        em = np.where(m.team_id == m.home, m.inc_home - m.inc_away, np.where(m.team_id == m.away, m.inc_away - m.inc_home, np.nan))
        out = d.assign(em=em)
        out.to_parquet(S.WORK / f"p4_em_{f}.parquet", index=False)
        print(f, len(out), "em coverage", float(np.isfinite(em).mean()), "mean |em|", float(np.nanmean(np.abs(em))), flush=True)


def design(d, em, c):
    tier = R.role_tier(d["rank_hf"]).astype(str); a = np.abs(em) / 10.0; s = em / 10.0
    XL, XD = [], []
    for t in R.TIERS:
        k = (tier == t).astype(float)
        XL += [k * s, k * (a - c[t])]; XD += [k * (a - c[t])]
    return np.column_stack(XL), np.column_stack(XD)


def base_mu(d, fp):
    mu2, _, _, _ = S.redistribute(d, fp["R"]["kappa"], fp["R"]["gamma"], fp["R"]["lambda"])
    return mu2


def fit(season):
    """Estimation on the OTHER season (cross-fit, S12 A1 scheme), R_RD baseline with the evaluation season's R params."""
    tr = OTHER[season]; fp = json.load(open(S12R / f"fit_{season}.json"))
    d = rows([tr]); em = d[KEYS].merge(pd.read_parquet(S.WORK / f"p4_em_{tr}.parquet"), on=KEYS, how="left")["em"].to_numpy(float)
    pl = (d["played"] > 0).to_numpy() & np.isfinite(em) & d["y_min"].notna().to_numpy()
    tier = R.role_tier(d["rank_hf"]).astype(str)
    c = {t: float(np.mean(np.abs(em[pl & (tier == t)]) / 10.0)) for t in R.TIERS}
    XL, XD = design(d, np.nan_to_num(em), c)
    mu2 = base_mu(d, fp); y = d["y_min"].fillna(0).to_numpy(float)
    off = np.log(np.maximum(mu2[pl], 0.5)); X = XL[pl]; yy = y[pl]
    f = lambda b: (np.exp(off + X @ b) - yy * (off + X @ b)).mean() + PEN * (b @ b)          # noqa: E731
    g = lambda b: X.T @ (np.exp(off + X @ b) - yy) / len(yy) + 2 * PEN * b                 # noqa: E731
    r = minimize(f, np.zeros(X.shape[1]), jac=g, method="L-BFGS-B", options={"maxiter": 500, "gtol": 1e-10})
    th = r.x; m1 = np.exp(off + X @ th)
    sg = d["sigma_nat"].to_numpy(float)[pl]; Xd = XD[pl]; e2 = (yy - m1) ** 2
    nll = lambda dl: (np.log(sg) + Xd @ dl + 0.5 * e2 / (sg * np.exp(Xd @ dl)) ** 2).mean() + PEN * (dl @ dl)  # noqa: E731
    rd = minimize(nll, np.zeros(Xd.shape[1]), method="L-BFGS-B", options={"maxiter": 500})
    names_l = [f"{t}:{v}" for t in R.TIERS for v in ("signed_em10", "abs_em10_centered")]
    out = {"season_evaluated": season, "trained_on": tr, "rows_played": int(pl.sum()), "centering_abs_em10": c,
           "theta": dict(zip(names_l, th.tolist())), "delta": dict(zip(R.TIERS, rd.x.tolist())),
           "loc_success": bool(r.success), "disp_success": bool(rd.success),
           "dev_gain_loc": float(f(np.zeros(len(th))) - r.fun), "nll_gain_disp": float(nll(np.zeros(Xd.shape[1])) - rd.fun),
           "mean_ratio_by_tier": {t: float(np.mean((m1 / np.exp(off))[tier[pl] == t])) for t in R.TIERS}}
    json.dump(out, open(S.RES / f"p4_fit_{season}.json", "w"), indent=1); print(json.dumps(out), flush=True)


def arm_table(d, arm, fp):
    if arm != "P4":
        return _arm(d, arm, fp)
    T, mus = _arm(d, "R_RD", fp)
    season = S.season_of(d); pf = json.load(open(P4RES / f"p4_fit_{season}.json"))
    em = d[KEYS].merge(pd.read_parquet(S.WORK / f"p4_em_{season}.parquet"), on=KEYS, how="left", validate="one_to_one")["em"].to_numpy(float)
    ok = np.isfinite(em)
    XL, XD = design(d, np.nan_to_num(em), pf["centering_abs_em10"])
    th = np.array(list(pf["theta"].values())); dl = np.array(list(pf["delta"].values()))
    mu2 = base_mu(d, fp); sg = d["sigma_nat"].to_numpy(float)
    l, sc, bn = S.H.b1_params(mu2 * np.exp(XL @ th), sg * np.exp(XD @ dl))
    ch = ok & np.isfinite(l)
    for s in (0, 1):
        T[f"loc{s}"] = np.where(ch, l, T[f"loc{s}"]); T[f"sc{s}"] = np.where(ch, sc, T[f"sc{s}"])
        T[f"bn{s}"] = np.where(ch, bn, T[f"bn{s}"]).astype(int)
    return T, mus


S.arm_table = arm_table


def games(season):
    return sorted(rows([season])["game_id"].unique())


def crncheck(season):
    base = pd.read_parquet(S12W / f"eval_{season}_R_RD.parquet")
    g = games(season); g = g[::max(1, len(g) // 25)][:25]
    e = sim_games("R_RD", season, set(g))
    b = e[KEYS].merge(base, on=KEYS, how="left")
    diff = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - b[c].to_numpy(float)))) for c in ["Ecm", "crps_c", "crps_u", "ll", "PTS", "PRA"]}
    res = {"season": season, "games": len(g), "rows": int(len(e)), "max_abs_diff": diff}
    json.dump(res, open(S.RES / f"p4_crncheck_{season}.json", "w"), indent=1); print(json.dumps(res), flush=True)
    if max(diff.values()) >= 1e-6:
        raise SystemExit("CRN_MISMATCH")


def sim_games(arm, season, gs):
    S.RES, keep = S12R, S.RES                 # the harness reads fit_{season}.json (R params) from the S12 results
    try:
        return S.sim(arm, season, gs)
    finally:
        S.RES = keep


def sim(season, k, n):
    part = set(np.array_split(np.array(games(season), dtype=object), n)[k])
    e = sim_games("P4", season, part)
    e.to_parquet(S.WORK / f"eval_{season}_P4.part{k}.parquet", index=False); print("part", season, k, len(e), flush=True)


def merge(season, n):
    e = pd.concat([pd.read_parquet(S.WORK / f"eval_{season}_P4.part{k}.parquet") for k in range(n)], ignore_index=True)
    base = pd.read_parquet(S12W / f"eval_{season}_R_RD.parquet")
    assert len(e) == len(base) and (e[KEYS].values == base[KEYS].values).all(), "row order differs"
    unchanged = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - base[c].to_numpy(float)))) for c in ["p", "ll", "brier"]}
    e.to_parquet(S.WORK / f"eval_{season}_P4.parquet", index=False)
    json.dump({"rows": len(e), "unchanged_max_abs_diff": unchanged}, open(S.RES / f"p4_merge_{season}.json", "w"), indent=1)
    print("merged", season, len(e), unchanged, flush=True)
    for k in range(n):
        (S.WORK / f"eval_{season}_P4.part{k}.parquet").unlink()


def report(season):
    link = S.WORK / f"eval_{season}_R_RD.parquet"
    if not link.exists():
        link.symlink_to(S12W / f"eval_{season}_R_RD.parquet")
    S.report(season, "P4", "R_RD")
    d = rows([season]); e = pd.read_parquet(S.WORK / f"eval_{season}_P4.parquet"); b = pd.read_parquet(S12W / f"eval_{season}_R_RD.parquet")
    m = d[KEYS + ["played", "y_min", "rank_hf"]].merge(e[KEYS + ["Ecm"]], on=KEYS).merge(b[KEYS + ["Ecm"]], on=KEYS, suffixes=("_p4", "_rd"))
    pl = m.played > 0; tier = R.role_tier(m.rank_hf).astype(str)
    bias = {t: {"P4": float((m.Ecm_p4 - m.y_min)[pl & (tier == t)].mean()), "R_RD": float((m.Ecm_rd - m.y_min)[pl & (tier == t)].mean())} for t in R.TIERS}
    p = S.RES / f"cmp_{season}_P4_vs_R_RD.json"; r = json.load(open(p)); r["role_bias_conditional_minutes"] = bias
    json.dump(r, open(p, "w"), indent=1); print("bias", json.dumps(bias), flush=True)


if __name__ == "__main__":
    c = sys.argv[1]
    {"feat": feat, "fit": lambda: fit(sys.argv[2]), "crncheck": lambda: crncheck(sys.argv[2]),
     "sim": lambda: sim(sys.argv[2], int(sys.argv[3]), int(sys.argv[4])), "merge": lambda: merge(sys.argv[2], int(sys.argv[3])),
     "report": lambda: report(sys.argv[2])}[c]()
