"""S10 Checkpoint B / Gate 4 (PROTOCOL_CHECKPOINT_B.json gate4): return-from-absence (RFA1), replacement minutes (RPL1),
stat opportunity (OPP1) on the M1_RAW baseline. Reuses s10_harness (sim / report unchanged; arms added only).

    ckb_gate4.py fit                 -> CKB/rows.parquet (+ RFA1 columns), results/ckb_gate4_fit.json
    ckb_gate4.py sim ARM SEASON      -> CKB/eval_{SEASON}_{ARM}.parquet   (ARM: M1R)
    ckb_gate4.py report SEASON B A   -> results/ckb_cmp_{SEASON}_{B}_vs_{A}.json (+ gate4 accept rule)
Run from the repo root (research only; production never imports this file).
"""
import importlib.util, json, os, sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(".")
spec = importlib.util.spec_from_file_location("H", ROOT / "docs/audits/2026-11-28-s10/scripts/s10_harness.py")
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
CKB = H.WORK / "ckb"
RES = H.RES
K_SHRINK = 100.0
TIERS = ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS")


def returner(d):
    return (d["h_miss_streak"].fillna(0) >= 1) & (d["h_app_n"].fillna(0) >= 1)


def streak_band(s):
    s = s.fillna(0)
    return np.where(s >= 4, "4+", np.where(s >= 2, "2-3", "1"))


def e_out(d):
    """Expected rotation minutes missing on pregame evidence, per team-game (RPL1 / OPP1 regressor)."""
    rot = (d["h_miss_streak"].fillna(0) >= 1) & (d["h_min_l3"].fillna(0) >= 15)
    v = np.where(rot, (1 - d["p_nat"]) * d["h_min_l3"].fillna(0), 0.0)
    eo = pd.Series(v, index=d.index).groupby([d["game_id"], d["team_id"]]).transform("sum")
    tot = d["mu_nat"].groupby([d["game_id"], d["team_id"]]).transform("sum")
    return eo, np.where(rot, 0.0, eo * d["mu_nat"] / tot.replace(0, np.nan))      # teammates only


def ols(y, X, cl):
    X = np.column_stack([np.ones(len(X)), X]); b = np.linalg.lstsq(X, y, rcond=None)[0]; e = y - X @ b
    XtXi = np.linalg.inv(X.T @ X)
    _, ci = np.unique(cl, return_inverse=True)
    S = np.zeros((X.shape[1], X.shape[1]))
    G = np.zeros((ci.max() + 1, X.shape[1])); np.add.at(G, ci, X * e[:, None])
    S = G.T @ G
    se = np.sqrt(np.diag(XtXi @ S @ XtXi))
    return b, se


def fit():
    d = pd.read_parquet(H.WORK / "rows.parquet")
    tr = d[(d["fold_id"] == "F2025") & (d["played"] > 0) & d["y_min"].notna()]
    res = {"K": K_SHRINK, "RFA1": {}, "baseline_bias_M1_RAW": {}}
    for F in ("F2025", "F2026"):
        x = d[(d["fold_id"] == F) & (d["played"] > 0) & d["y_min"].notna()]
        r = returner(x)
        res["baseline_bias_M1_RAW"][F] = {"returners": int(r.sum()), "mean(mu_nat - y)": float((x.loc[r, "mu_nat"] - x.loc[r, "y_min"]).mean()),
                                          "non_returners": float((x.loc[~r, "mu_nat"] - x.loc[~r, "y_min"]).mean())}
    rt = tr[returner(tr)]
    cells = {}
    for (b, t), g in rt.groupby([streak_band(rt["h_miss_streak"]), rt["role_tier"]]):
        rsum = float((g["y_min"] - g["mu_nat"]).sum())
        cells[f"{b}|{t}"] = {"n": int(len(g)), "raw_mean_resid": rsum / len(g), "delta": rsum / (len(g) + K_SHRINK)}
    res["RFA1"] = cells
    # ---- RPL1 / OPP1 (estimated on F2025; reported for F2026 too)
    for F in ("F2025", "F2026"):
        x = d[(d["fold_id"] == F)].copy()
        eo, sh = e_out(x)
        x["share_out"] = sh
        p = x[(x["played"] > 0) & x["y_min"].notna() & ~returner(x)]
        out = {}
        for t in TIERS:
            g = p[p["role_tier"] == t]
            b, se = ols((g["y_min"] - g["mu_nat"]).to_numpy(), g[["share_out"]].fillna(0).to_numpy(), g["game_id"].to_numpy())
            out[f"RPL1|{t}"] = {"n": int(len(g)), "coef": float(b[1]), "se": float(se[1]), "t": float(b[1] / se[1])}
        q = p[p["y_min"] >= 10]
        for s in H.ST:
            yr = q[f"y_{s}"] / q["y_min"] - q[f"{s}_mu_nat"] / q["mu_nat"]
            ok = yr.notna()
            b, se = ols(yr[ok].to_numpy(), q.loc[ok, ["share_out"]].fillna(0).to_numpy(), q.loc[ok, "game_id"].to_numpy())
            out[f"OPP1|{s}"] = {"n": int(ok.sum()), "coef_per_min_per_min_out": float(b[1]), "se": float(se[1]), "t": float(b[1] / se[1])}
        out["share_out_mean_nonzero"] = float(p.loc[p["share_out"] > 0, "share_out"].mean())
        out["rows_with_share_out"] = int((p["share_out"] > 0).sum())
        res[f"RPL1_OPP1_{F}"] = out
    # ---- apply RFA1 (fit F2025) to both seasons -> augmented rows
    key = pd.Series(streak_band(d["h_miss_streak"])).str.cat(d["role_tier"].astype(str), sep="|")
    dl = key.map({k: v["delta"] for k, v in cells.items()}).fillna(0.0).to_numpy()
    dl = np.where(returner(d).to_numpy(), dl, 0.0)
    mu2 = np.maximum(d["mu_nat"].to_numpy() + dl, 0.5)
    d["R_mu"] = np.where(dl != 0, mu2, d["mu_nat"].to_numpy())
    loc, sc, bn = H.b1_params(d["R_mu"].to_numpy(), d["sigma_nat"].to_numpy())
    d["R_loc"], d["R_scale"], d["R_bin"] = loc, sc, bn
    for si, s in enumerate(H.ST):
        d[f"{s}_mu_R"] = d[f"{s}_mu_nat"] * (d["R_mu"] / d["mu_nat"]) ** H.BETA[si]
    res["applied_rows"] = {F: int(((d["fold_id"] == F) & (dl != 0)).sum()) for F in ("F2025", "F2026")}
    # ---- RPL1 (+ OPP1 STL, the only stat passing its rule) on top of RFA1: arm M1RP, coefficients from F2025 only
    c25 = res["RPL1_OPP1_F2025"]
    sh = np.zeros(len(d))
    for F in ("F2025", "F2026"):
        m = (d["fold_id"] == F).to_numpy()
        sh[m] = np.nan_to_num(e_out(d[m])[1])
    sh = np.where(returner(d).to_numpy(), 0.0, sh)
    ct = d["role_tier"].map({t: c25[f"RPL1|{t}"]["coef"] for t in TIERS}).fillna(0.0).to_numpy()
    d["P_mu"] = np.maximum(d["R_mu"].to_numpy() + ct * sh, 0.5)
    loc, sc, bn = H.b1_params(d["P_mu"].to_numpy(), d["sigma_nat"].to_numpy())
    d["P_loc"], d["P_scale"], d["P_bin"] = loc, sc, bn
    opp = {s: (c25[f"OPP1|{s}"]["coef_per_min_per_min_out"] if s == "STL" else 0.0) for s in H.ST}
    for si, s in enumerate(H.ST):
        base = d[f"{s}_mu_nat"] * (d["P_mu"] / d["mu_nat"]) ** H.BETA[si]
        d[f"{s}_mu_P"] = np.maximum(base + opp[s] * sh * d["P_mu"], 1e-6)
    res["M1RP"] = {"rows_with_share": {F: int(((d["fold_id"] == F) & (sh > 0)).sum()) for F in ("F2025", "F2026")},
                   "rpl1_coef": {t: c25[f"RPL1|{t}"]["coef"] for t in TIERS}, "opp1": opp,
                   "mean_minutes_added_when_share": float((ct * sh)[sh > 0].mean())}
    res["R_loc_nan"] = int(np.isnan(d["R_loc"]).sum())
    CKB.mkdir(parents=True, exist_ok=True)
    d.to_parquet(CKB / "rows.parquet", index=False)
    for F in ("F2025", "F2026"):
        src = H.WORK / f"eval_{F}_M1_RAW.parquet"
        dst = CKB / f"eval_{F}_M1_RAW.parquet"
        if not dst.exists():
            os.symlink(src.resolve(), dst)
    json.dump(res, open(RES / "ckb_gate4_fit.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "RFA1"}, indent=1)[:4000])
    print({k: (v["n"], round(v["raw_mean_resid"], 3), round(v["delta"], 3)) for k, v in cells.items()})


_orig = H.arm_inputs


def arm_inputs(gp, arm):
    if arm == "M1R":
        return dict(kind="B1", p=gp["p_nat"].to_numpy(), loc=gp["R_loc"].to_numpy(), sc=gp["R_scale"].to_numpy(),
                    bn=gp["R_bin"].to_numpy().astype(int), mus=np.column_stack([gp[f"{s}_mu_R"] for s in H.ST]),
                    anc=gp["R_mu"].to_numpy())
    if arm == "M1RP":
        return dict(kind="B1", p=gp["p_nat"].to_numpy(), loc=gp["P_loc"].to_numpy(), sc=gp["P_scale"].to_numpy(),
                    bn=gp["P_bin"].to_numpy().astype(int), mus=np.column_stack([gp[f"{s}_mu_P"] for s in H.ST]),
                    anc=gp["P_mu"].to_numpy())
    return _orig(gp, arm)


def gate4_accept(season, b, a):
    r = json.load(open(RES / f"cmp_{season}_{b}_vs_{a}.json"))
    if b == "M1RP":                 # protocol clarification (before scoring): RPL1 target cell = teammates with share_out > 0
        d = pd.read_parquet(CKB / "rows.parquet", columns=["fold_id", "game_id", "team_id", "player_id", "P_mu", "R_mu"])
        d = d[d["fold_id"] == season]
        ea, eb = (pd.read_parquet(CKB / f"eval_{season}_{x}.parquet") for x in (a, b))
        m = d.merge(ea, on=["game_id", "team_id", "player_id"]).merge(eb, on=["game_id", "team_id", "player_id"], suffixes=("_a", "_b"))
        tgt = (m["P_mu"] != m["R_mu"]).to_numpy() & np.isfinite(m["crps_c_b"].to_numpy())
        v = (m["crps_c_b"] - m["crps_c_a"]).to_numpy()
        gc, gi = np.unique(m["game_id"], return_inverse=True)
        W = np.random.default_rng(H.SEED).multinomial(len(gc), np.full(len(gc), 1 / len(gc)), size=H.B).astype(float)
        sv = np.bincount(gi[tgt], weights=v[tgt], minlength=len(gc)); nv = np.bincount(gi[tgt], minlength=len(gc)).astype(float)
        bb = (W @ sv) / np.maximum(W @ nv, 1e-12)
        cell = {"delta": float(v[tgt].mean()), "ci_game": [float(np.quantile(bb, .025)), float(np.quantile(bb, .975))], "n": int(tgt.sum())}
    else:
        cell = r["return_from_absence(miss_streak>=1, h_app_n>=1)"]["delta_b_minus_a"]["crps_c"]
    o = r["overall"]["delta_b_minus_a"]
    rule = {"rfa_crps_c": cell, "rfa_ok": bool(cell["ci_game"][1] < 0),
            "overall_crps_c_ub": o["crps_c"]["ci_game"][1], "overall_crps_u_ub": o["crps_u"]["ci_game"][1],
            "overall_ok": bool(o["crps_c"]["ci_game"][1] <= 5e-4 and o["crps_u"]["ci_game"][1] <= 5e-4),
            "protected_ok": bool(all(v.get("ok", True) and v.get("crps_c_ok", True) and v.get("ll_ok", True) for v in r["protected"].values())),
            "protected_failures": [k for k, v in r["protected"].items() if not (v.get("ok", True) and v.get("crps_c_ok", True) and v.get("ll_ok", True))],
            "stats": {s: o[s]["delta"] for s in H.ALLS}}
    rule["ACCEPT_GATE4"] = rule["rfa_ok"] and rule["overall_ok"] and rule["protected_ok"]
    r["gate4_rule"] = rule
    json.dump(r, open(RES / f"ckb_cmp_{season}_{b}_vs_{a}.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in rule.items() if k != "stats"}), flush=True)


if __name__ == "__main__":
    H.arm_inputs = arm_inputs
    cmd = sys.argv[1]
    if cmd == "fit":
        fit()
    else:
        H.WORK = CKB
        if cmd == "sim":
            H.sim(sys.argv[2], sys.argv[3])
        elif cmd == "report":
            H.report(sys.argv[2], sys.argv[3], sys.argv[4])
            gate4_accept(sys.argv[2], sys.argv[3], sys.argv[4])
