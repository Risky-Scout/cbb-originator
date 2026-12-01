"""S12 incremental player enhancements on the S10 harness (research only; production never imports this file).

Reuses: S10 primitives (s10_harness: B1 law, stat block, CRN seeding) and the EXISTING M1_RAW baseline evaluations
eval_{F2025,F2026}_M1_RAW.parquet (not re-simulated). Every arm here is the incumbent M1_RAW (native + B1) plus ONE
incremental layer, simulated with the same common random numbers, so arm - baseline is paired row by row.

Arms (protocol docs/audits/2026-12-01-s12/PROTOCOL_S12.json, frozen before any fit):
  P1_ORACLE   realized starting lineup known: starters p=1, minutes from the start-conditioned target m1; others p=q, m0
  P1_R90/R80  projected lineup with slot reliability r (each realized starter swapped w.p. 1-r for a non-starter drawn
              in proportion to pi0); posterior start probability pi = r (projected) / 5(1-r) pi0 / sum pi0 (others)
  P1_NOINFO   pi = pi0 (information-free mixture; sanity of the conditional law)
  R_S11       oracle confirmed absences (played 0, p_nat >= .5, mu_nat >= 10) at p = 0: current production (S11) analogue
  R_RD        R_S11 + lost-minute redistribution to present teammates (kappa, gamma, lambda)
  R_RDU       R_RD + per-minute teammate stat-rate redistribution eta_stat * S_absent / S_present
    s12_harness.py build | fit SEASON | sim ARM SEASON | crncheck SEASON | report SEASON ARM_B ARM_A
"""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from scipy.optimize import minimize, minimize_scalar
from scipy.special import ndtr
import s10_harness as H
from cbb_platform.prod import rotation_s9 as R

WORK = Path("work"); RES = Path("results")
ST, COMBOS, ALLS, SIMS, SEED, B = H.ST, H.COMBOS, H.ALLS, H.SIMS, H.SEED, H.B
ABS_P, ABS_MU, CAP_MU = 0.5, 10.0, 38.0
GAMMAS = (0.0, 1.0, 2.0)
TRAIN = {"F2025": ["F2026"], "F2026": ["F2025"], "POOLED": ["F2025", "F2026"]}     # amendment A1: F2024 has no native OOS incumbent predictions
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)
_b1 = H.b1_params


def b1_chunked(mu, sigma, n=8000):
    """H.b1_params in row chunks (b1_solve materializes rows x quantile knots); elementwise, so results are identical."""
    mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
    parts = [_b1(mu[i:i + n], sigma[i:i + n]) for i in range(0, len(mu), n)]
    return tuple(np.concatenate([p[k] for p in parts]) for k in range(3))


H.b1_params = b1_chunked


# ============================================================================ rows (identical order to S10 build for F2025/F2026)
def build():
    S9C = ["fold_id", "game_id", "team_id", "player_id", "eligible", "tip", "cold_start_class", "played", "starter", "y_min", "tgi",
           "h_st_last", "h_st_l5", "h_st_n", "h_app_n", "h_app_l5", "h_min_l3", "h_miss_streak"] + [f"y_{s}" for s in ST]
    keepn = ["fold_id", "game_id", "team_id", "player_id", "rank_hf", "p_nat", "mu_nat", "sigma_nat"] + [f"{s}_mu_nat" for s in ST]
    for f in ("F2025", "F2026"):                      # per-fold slices (s9_{f}, nat_{f}: same columns / order as s9_rows, native_oos+ids)
        d = pd.read_parquet(WORK / f"s9_{f}.parquet")
        d = d[d["eligible"]].copy()
        d["tip"] = pd.to_datetime(d["tip"], utc=True)
        d = d.merge(pd.read_parquet(WORK / f"nat_{f}.parquet"), on=["fold_id", "game_id", "team_id", "player_id"], how="left", validate="one_to_one")
        d = d[d["p_nat"].notna()].reset_index(drop=True)
        d["role_tier"] = R.role_tier(d["rank_hf"])
        m, s, bn = H.b1_params(d["mu_nat"].to_numpy(float), d["sigma_nat"].to_numpy(float))
        d["M1_loc"], d["M1_scale"], d["M1_bin"] = m, s, bn
        d["tg"] = d["game_id"] + "|" + d["team_id"]
        ns = d.groupby("tg")["starter"].transform("sum")
        d["lineup_ok"] = (ns == 5) & (d.groupby("tg")["player_id"].transform("size") >= 7)
        d["absent"] = (d["played"] == 0) & (d["p_nat"] >= ABS_P) & (d["mu_nat"] >= ABS_MU)
        d["abs_team"] = d.groupby("tg")["absent"].transform("any")
        d.to_parquet(WORK / f"rows12_{f}.parquet", index=False)
        log("built", f, len(d), "lineup_ok", float(d["lineup_ok"].mean()), "absent rows", int(d["absent"].sum()),
            "affected team-games", int(d.loc[d["abs_team"], "tg"].nunique()))
        del d


def season_of(d):
    return str(d["fold_id"].iloc[0])


def rows(folds):
    return pd.concat([pd.read_parquet(WORK / f"rows12_{f}.parquet") for f in folds], ignore_index=True)


# ============================================================================ P1 design
def zstart(d):
    tg = d["tgi"].clip(lower=1)
    mm = d["mu_nat"] / 10.0
    return np.column_stack([np.ones(len(d)), d["h_st_l5"].fillna(0), d["h_st_last"].fillna(0),
                            ((d["h_st_n"].fillna(0) / tg).where(d["tgi"] > 0, 0.0)), R.logit(d["p_nat"].to_numpy(float)),
                            mm, mm ** 2, ((d["h_app_n"].fillna(0) == 0) & (d["tgi"] > 0)).astype(float), (d["tgi"] == 0).astype(float)])


def zmin(d, lpi):
    return np.column_stack([np.ones(len(d)), lpi, np.log(np.maximum(d["mu_nat"].to_numpy(float), 0.5) / 20.0), d["h_st_l5"].fillna(0)])


def poisson_fit(Z, off, y):
    f = lambda b: (np.exp(off + Z @ b) - y * (off + Z @ b)).sum() / len(y)
    g = lambda b: Z.T @ (np.exp(off + Z @ b) - y) / len(y)
    r = minimize(f, np.zeros(Z.shape[1]), jac=g, method="L-BFGS-B", options={"maxiter": 500, "gtol": 1e-9})
    return r.x, bool(r.success), float(np.abs(g(r.x)).max())


# ============================================================================ R design
def redistribute(d, kappa, gamma, lam):
    """per row: (mu', p', L, w/p). Absent rows unchanged here (p set to 0 by the arm). Teams without absences: identity."""
    mu, p = d["mu_nat"].to_numpy(float), d["p_nat"].to_numpy(float)
    ab = d["absent"].to_numpy()
    tg = d["tg"].to_numpy()
    lost = pd.Series(np.where(ab, p * mu, 0.0)).groupby(tg).transform("sum").to_numpy()
    wt = np.where(ab, 0.0, p * np.maximum(mu, 0.0) ** gamma)
    den = pd.Series(wt).groupby(tg).transform("sum").to_numpy()
    share = np.where(den > 0, wt / np.where(den > 0, den, 1.0), 0.0)
    x = np.where(ab | (lost <= 0), 0.0, lost * share / np.maximum(p, 1e-3))
    mu2 = np.where(x > 0, np.minimum(mu + kappa * x, np.maximum(CAP_MU, mu)), mu)
    p2 = np.where(ab | (lost <= 0), p, 1 - (1 - p) * np.exp(-lam * lost / 40.0))
    return mu2, p2, lost, x


def fit(season):
    tr = rows(TRAIN[season])
    out = {"season": season, "train_folds": TRAIN[season], "train_rows": int(len(tr))}
    # ---- P1: pi0 (all rows, lineup_ok teams), conditional minutes per start state (played rows), q (non-starters)
    t = tr[tr["lineup_ok"]].reset_index(drop=True)
    Zs = zstart(t)
    b, Hs = R.ridge_logistic(Zs, t["starter"].to_numpy(float), 0.0, 1.0, free=1)
    lpi = Zs @ b
    out["pi0"] = {"coef": b.tolist(), "n": int(len(t)), "logloss": float(-np.mean(t["starter"] * np.log(R.sigmoid(lpi)) + (1 - t["starter"]) * np.log(1 - R.sigmoid(lpi))))}
    pl = (t["played"] > 0).to_numpy()
    y = t["y_min"].fillna(0).to_numpy(float)
    for s in (0, 1):
        k = pl & (t["starter"].to_numpy() == s)
        Zm = zmin(t[k], lpi[k]); off = np.log(np.maximum(t.loc[k, "mu_nat"].to_numpy(float), 0.5))
        th, ok, gmax = poisson_fit(Zm, off, y[k])
        m_s = np.exp(off + Zm @ th)
        rho = float(np.sqrt(np.mean((y[k] - m_s) ** 2) / np.mean((y[k] - np.exp(off)) ** 2)))
        out[f"min_s{s}"] = {"theta": th.tolist(), "rho": rho, "n": int(k.sum()), "success": ok, "max_grad": gmax,
                            "mean_ratio": float(np.mean(m_s / np.exp(off)))}
    ns = t["starter"].to_numpy() == 0
    Zq = np.column_stack([np.ones(ns.sum()), R.logit(t.loc[ns, "p_nat"].to_numpy(float)), lpi[ns], t.loc[ns, "h_st_l5"].fillna(0)])
    bq, _ = R.ridge_logistic(Zq, pl[ns].astype(float), 0.0, 1.0, free=1)
    out["q"] = {"coef": bq.tolist(), "n": int(ns.sum())}
    # ---- R: kappa (closed form | gamma), gamma on grid by SSE, lambda by Bernoulli MLE
    a = tr[tr["abs_team"]].reset_index(drop=True)
    tm = ~a["absent"].to_numpy()
    plA = (a["played"] > 0).to_numpy()
    yA = a["y_min"].fillna(0).to_numpy(float)
    grid = {}
    for g in GAMMAS:
        _, _, lost, x = redistribute(a, 1.0, g, 0.0)
        k = tm & plA & (x > 0)
        kap = float((x[k] * (yA[k] - a.loc[k, "mu_nat"])).sum() / (x[k] ** 2).sum())
        mu2, _, _, _ = redistribute(a, kap, g, 0.0)
        grid[str(g)] = {"kappa": kap, "sse": float(((yA - mu2)[k] ** 2).sum()), "sse0": float(((yA - a["mu_nat"].to_numpy())[k] ** 2).sum()), "n": int(k.sum())}
    g = float(min(grid, key=lambda z: grid[z]["sse"]))
    kap = grid[str(g)]["kappa"]
    _, _, lost, _ = redistribute(a, kap, g, 0.0)
    p0 = np.clip(a["p_nat"].to_numpy(float), 1e-6, 1 - 1e-6)
    kk = tm & (lost > 0)

    def nll(lam):
        pp = np.clip(1 - (1 - p0[kk]) * np.exp(-lam * lost[kk] / 40.0), 1e-9, 1 - 1e-9)
        return -(plA[kk] * np.log(pp) + (~plA[kk]) * np.log(1 - pp)).mean()
    lr = minimize_scalar(nll, bounds=(-2.0, 5.0), method="bounded")
    out["R"] = {"grid": grid, "gamma": g, "kappa": kap, "lambda": float(lr.x), "nll": float(lr.fun), "nll0": float(nll(0.0)),
                "affected_team_games": int(a["tg"].nunique()), "teammate_rows": int(tm.sum())}
    # ---- R_RDU: per-stat rate factor (1 + eta * S_abs / S_pres) on teammates, Poisson quasi-likelihood given R_RD minutes
    mu2, _, _, _ = redistribute(a, kap, g, float(lr.x))
    beta = dict(zip(ST, H.BETA))
    eta = {}
    for s_ in ST:
        sm = a[f"{s_}_mu_nat"].to_numpy(float)
        sa = pd.Series(np.where(~tm, a["p_nat"] * sm, 0.0)).groupby(a["tg"]).transform("sum").to_numpy()
        sp = pd.Series(np.where(tm, a["p_nat"] * sm, 0.0)).groupby(a["tg"]).transform("sum").to_numpy()
        u = np.where(sp > 0, sa / np.where(sp > 0, sp, 1), 0.0)
        k = tm & plA & np.isfinite(a[f"y_{s_}"].to_numpy(float))
        base = sm[k] * (np.maximum(mu2[k], 1.0) / np.maximum(a.loc[k, "mu_nat"].to_numpy(float), 1e-6)) ** beta[s_]
        yy = a.loc[k, f"y_{s_}"].to_numpy(float)
        f_ = lambda e: (base * np.maximum(1 + e * u[k], 1e-6) - yy * np.log(base * np.maximum(1 + e * u[k], 1e-6))).mean()
        r = minimize_scalar(f_, bounds=(-1.0, 3.0), method="bounded")
        eta[s_] = {"eta": float(r.x), "dev_gain": float(f_(0.0) - r.fun), "n": int(k.sum()), "mean_u": float(u[k].mean())}
    out["RDU"] = eta
    json.dump(out, open(RES / f"fit_{season}.json", "w"), indent=1)
    log("fit", season, json.dumps({"pi0_ll": out["pi0"]["logloss"], "s1": out["min_s1"]["mean_ratio"], "s0": out["min_s0"]["mean_ratio"],
                                   "R": {k: out["R"][k] for k in ("gamma", "kappa", "lambda")}, "eta": {k: v["eta"] for k, v in eta.items()}}))


# ============================================================================ arm inputs (per season, vectorized before the game loop)
def arm_table(d, arm, fp):
    n = len(d)
    T = pd.DataFrame({"pi": np.zeros(n), "q": d["p_nat"].to_numpy(float), "loc0": d["M1_loc"], "sc0": d["M1_scale"], "bn0": d["M1_bin"],
                      "loc1": d["M1_loc"], "sc1": d["M1_scale"], "bn1": d["M1_bin"]})
    mus = {s: d[f"{s}_mu_nat"].to_numpy(float).copy() for s in ST}
    if arm.startswith("P1"):
        ok = d["lineup_ok"].to_numpy()
        Zs = zstart(d); lpi = Zs @ np.array(fp["pi0"]["coef"]); pi0 = R.sigmoid(lpi)
        mu = d["mu_nat"].to_numpy(float); sg = d["sigma_nat"].to_numpy(float)
        for s in (0, 1):
            m_s = mu * np.exp(zmin(d, lpi) @ np.array(fp[f"min_s{s}"]["theta"]))
            l, sc, bn = H.b1_params(m_s, sg * fp[f"min_s{s}"]["rho"])
            bad = ~np.isfinite(l)
            l, sc, bn = np.where(bad, d["M1_loc"], l), np.where(bad, d["M1_scale"], sc), np.where(bad, d["M1_bin"], bn)
            T[f"loc{s}"], T[f"sc{s}"], T[f"bn{s}"] = np.where(ok, l, d["M1_loc"]), np.where(ok, sc, d["M1_scale"]), np.where(ok, bn, d["M1_bin"])
        Zq = np.column_stack([np.ones(n), R.logit(d["p_nat"].to_numpy(float)), lpi, d["h_st_l5"].fillna(0)])
        q = R.sigmoid(Zq @ np.array(fp["q"]["coef"]))
        st = d["starter"].to_numpy(float)
        if arm == "P1_ORACLE":
            pi = st
        elif arm == "P1_NOINFO":
            pi = pi0
        else:
            r = {"P1_R90": 0.90, "P1_R80": 0.80}[arm]
            rng = np.random.default_rng(SEED + 99)
            proj = st.copy()
            tg = d["tg"].to_numpy()
            for ix in pd.Series(np.arange(n)).groupby(tg).indices.values():
                if not ok[ix[0]]:
                    continue
                s_ix, o_ix = ix[st[ix] == 1], ix[st[ix] == 0]
                for j in s_ix:
                    if rng.random() > r and len(o_ix):
                        w = pi0[o_ix] * (proj[o_ix] == 0)
                        if w.sum() > 0:
                            k = rng.choice(o_ix, p=w / w.sum())
                            proj[j], proj[k] = 0, 1
            pi = np.zeros(n)
            for ix in pd.Series(np.arange(n)).groupby(tg).indices.values():
                if not ok[ix[0]]:
                    continue
                pr, nz = ix[proj[ix] == 1], ix[proj[ix] == 0]
                pi[pr] = r
                pi[nz] = np.minimum(5 * (1 - r) * pi0[nz] / max(pi0[nz].sum(), 1e-9), 0.99)
        T["pi"] = np.where(ok, pi, 0.0)
        T["q"] = np.where(ok, q, d["p_nat"].to_numpy(float))
    elif arm in ("R_S11", "R_RD", "R_RDU", "R_P2"):
        ab = d["absent"].to_numpy()
        if arm in ("R_RD", "R_RDU", "R_P2"):
            Rp = fp["R"]
            mu2, p2, lost, _ = redistribute(d, Rp["kappa"], Rp["gamma"], Rp["lambda"])
            l, sc, bn = H.b1_params(mu2, d["sigma_nat"].to_numpy(float))
            ch = (mu2 != d["mu_nat"].to_numpy(float)) & np.isfinite(l)
            for s in (0, 1):
                T[f"loc{s}"] = np.where(ch, l, d["M1_loc"]); T[f"sc{s}"] = np.where(ch, sc, d["M1_scale"]); T[f"bn{s}"] = np.where(ch, bn, d["M1_bin"])
            T["q"] = p2
            if arm == "R_RDU":
                tm = d["abs_team"].to_numpy() & ~ab
                for s_ in ST:
                    sm = mus[s_]
                    sa = pd.Series(np.where(ab, d["p_nat"] * sm, 0.0)).groupby(d["tg"]).transform("sum").to_numpy()
                    sp = pd.Series(np.where(~ab, d["p_nat"] * sm, 0.0)).groupby(d["tg"]).transform("sum").to_numpy()
                    u = np.where(sp > 0, sa / np.where(sp > 0, sp, 1), 0.0)
                    mus[s_] = np.where(tm, sm * np.maximum(1 + fp["RDU"][s_]["eta"] * u, 1e-6), sm)
            if arm == "R_P2":                 # P2: point-in-time on-court shot-usage factor for PTS / FG3M (s12_p2.py)
                f = d[["game_id", "team_id", "player_id"]].merge(pd.read_parquet(WORK / f"p2_factor_{season_of(d)}.parquet"),
                                                                 on=["game_id", "team_id", "player_id"], how="left")["p2_factor"].fillna(1.0).to_numpy()
                for s_ in ("PTS", "FG3M"):
                    mus[s_] = mus[s_] * f
        T["q"] = np.where(ab, 0.0, T["q"])
    T["bn0"], T["bn1"] = T["bn0"].astype(int), T["bn1"].astype(int)
    return T, mus


# ============================================================================ simulation (CRN identical to s10_harness.sim)
def sim(arm, season, games=None):
    d = rows([season])
    fp = json.load(open(RES / f"fit_{season}.json"))
    T, mus = arm_table(d, arm, fp)
    recs = []
    for gid, gi in d.groupby("game_id", sort=True).indices.items():
        if games is not None and gid not in games:
            continue
        gp, t = d.iloc[gi].reset_index(drop=True), T.iloc[gi]
        n = len(gp)
        rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
        dur = R.duration(rng.random(SIMS), H.P_OT)
        Z = rng.standard_normal((SIMS, n)); Up = rng.random((SIMS, n)); Us = rng.random((SIMS, n))
        U = ndtr(Z)
        M0 = R.b1_draw(t["loc0"].to_numpy(), t["sc0"].to_numpy(), H.B1_Q[t["bn0"].to_numpy()], U, dur)
        pi, q = t["pi"].to_numpy(), t["q"].to_numpy()
        two = pi > 0
        if two.any():
            M1 = R.b1_draw(t["loc1"].to_numpy(), t["sc1"].to_numpy(), H.B1_Q[t["bn1"].to_numpy()], U, dur)
            start = Us < pi[None]
            pc = pi / np.maximum(pi + (1 - pi) * q, 1e-12)
            Mu = np.where(start, M1, M0)
            M = np.where(Us < pc[None], M1, M0)
            act = start | (~start & (Up < q[None]))
        else:
            M = Mu = M0
            act = Up < q[None]
        p = pi + (1 - pi) * q
        yv = gp["y_min"].where(gp["played"] > 0, 0).fillna(0).to_numpy(); pl = gp["played"].to_numpy() > 0
        yst = {s: gp[f"y_{s}"].fillna(0).to_numpy().astype(int) for s in ST}
        for c_, parts in COMBOS.items():
            yst[c_] = sum(yst[p_] for p_ in parts)
        X = act * Mu
        Ms, Xs = np.sort(M, 0), np.sort(X, 0); k = np.arange(1, SIMS + 1)[:, None]
        pcl = np.clip(p, 1e-12, 1 - 1e-12)
        out = {"game_id": gp["game_id"], "team_id": gp["team_id"], "player_id": gp["player_id"],
               "Ecm": M.mean(0), "Vcm": M.var(0), "P0c": (M <= 0).mean(0), "p": p, "p_start": pi,
               "crps_c": np.where(pl, np.abs(M - yv[None]).mean(0) - (Ms * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2, np.nan),
               "crps_u": np.abs(X - yv[None]).mean(0) - (Xs * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2,
               "ll": -(pl * np.log(pcl) + (~pl) * np.log1p(-pcl)), "brier": (p - pl) ** 2}
        for s, v in H.stat_block(M, np.column_stack([mus[s][gi] for s in ST]), gp["mu_nat"].to_numpy(), yst).items():
            out[s] = np.where(pl, v, np.nan)
        recs.append(pd.DataFrame(out))
    e = pd.concat(recs, ignore_index=True)
    if games is None:
        e.to_parquet(WORK / f"eval_{season}_{arm}.parquet", index=False)
        log("sim", arm, season, len(e))
    return e


def crncheck(season):
    """Re-simulates 25 games of the baseline with this harness and compares to the existing S10 M1_RAW evaluation."""
    base = pd.read_parquet(WORK / f"eval_{season}_M1_RAW.parquet")
    g = sorted(base["game_id"].unique())[::max(1, base["game_id"].nunique() // 25)][:25]
    d = rows([season])
    keys = ["game_id", "team_id", "player_id"]
    same_rows = len(base) == len(d) and bool((base[keys].sort_values(keys).values == d[keys].sort_values(keys).values).all())
    e = sim("BASE", season, set(g))
    b = e[keys].merge(base, on=keys, how="left")
    diff = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - b[c].to_numpy(float)))) for c in ["Ecm", "crps_c", "crps_u", "ll", "PTS", "PRA"]}
    res = {"season": season, "games": len(g), "rows": int(len(e)), "same_row_set": same_rows, "max_abs_diff": diff}
    json.dump(res, open(RES / f"crncheck_{season}.json", "w"), indent=1)
    log("crncheck", res)
    if not (res["same_row_set"] and max(diff.values()) < 1e-6):
        raise SystemExit("CRN_MISMATCH: arms would not be paired with the existing S10 baseline")


# ============================================================================ paired report on masks
def report(season, arm_b, arm_a):
    d = rows([season])
    keys = ["game_id", "team_id", "player_id"]
    ea = pd.read_parquet(WORK / f"eval_{season}_{arm_a}.parquet"); eb = pd.read_parquet(WORK / f"eval_{season}_{arm_b}.parquet")
    m = d[keys + ["played", "y_min", "role_tier", "cold_start_class", "tgi", "tip", "starter", "lineup_ok", "absent", "abs_team"]].merge(
        ea, on=keys).merge(eb, on=keys, suffixes=("_a", "_b"))
    assert len(m) == len(d) == len(ea) == len(eb)
    gcode, gi = np.unique(m["game_id"], return_inverse=True); G = len(gcode)
    Wg = np.random.default_rng(SEED).multinomial(G, np.full(G, 1 / G), size=B).astype(float)
    pl = (m["played"] > 0).to_numpy()
    y = m["y_min"].where(pl, 0).fillna(0).to_numpy()

    def boot(v, mask):
        v = np.asarray(v, float); mask = np.asarray(mask, bool) & np.isfinite(v)
        s = np.bincount(gi[mask], weights=v[mask], minlength=G); nn = np.bincount(gi[mask], minlength=G).astype(float)
        b = (Wg @ s) / np.maximum(Wg @ nn, 1e-12)
        return {"delta": float(v[mask].mean()) if mask.any() else None, "ci": [float(np.quantile(b, .025)), float(np.quantile(b, .975))], "n": int(mask.sum())}

    def summ(mask):
        r = {"rows": int(mask.sum()), "played": int((mask & pl).sum()), "levels_a": {}, "levels_b": {}, "delta": {}}
        for t, sfx in (("levels_a", "_a"), ("levels_b", "_b")):
            mp = mask & pl
            r[t] = {"ll": float(m.loc[mask, "ll" + sfx].mean()), "crps_u": float(m.loc[mask, "crps_u" + sfx].mean()),
                    "crps_c": float(m.loc[mp, "crps_c" + sfx].mean()), "bias_c": float((m["Ecm" + sfx] - y)[mp].mean()),
                    **{s: float(m.loc[mp, s + sfx].mean()) for s in ALLS}}
        for mtr in ["ll", "brier", "crps_u", "crps_c"] + ALLS:
            r["delta"][mtr] = boot(m[mtr + "_b"] - m[mtr + "_a"], mask if mtr in ("ll", "brier", "crps_u") else mask & pl)
        return r

    ones = np.ones(len(m), bool)
    res = {"season": season, "arm_b": arm_b, "arm_a": arm_a, "games": G, "overall": summ(ones),
           "lineup_ok": summ(m["lineup_ok"].to_numpy()), "starters": summ((m["starter"] == 1).to_numpy()),
           "affected_teammates": summ((m["abs_team"] & ~m["absent"]).to_numpy())}
    for t in R.TIERS:
        res[f"tier={t}"] = summ((m["role_tier"] == t).to_numpy())
    res["cold=COLD_NO_HISTORY"] = summ((m["cold_start_class"] == "COLD_NO_HISTORY").to_numpy())
    json.dump(res, open(RES / f"cmp_{season}_{arm_b}_vs_{arm_a}.json", "w"), indent=1)
    o = res["affected_teammates" if arm_b.startswith("R_") else "overall"]["delta"]
    log("report", season, arm_b, arm_a, {k: (round(o[k]["delta"], 5), [round(x, 5) for x in o[k]["ci"]]) for k in ("ll", "crps_u", "crps_c", "PTS", "PRA")})


if __name__ == "__main__":
    c = sys.argv[1]
    {"build": lambda: build(), "fit": lambda: fit(sys.argv[2]), "sim": lambda: sim(sys.argv[2], sys.argv[3]),
     "crncheck": lambda: crncheck(sys.argv[2]), "report": lambda: report(sys.argv[2], sys.argv[3], sys.argv[4])}[c]()
