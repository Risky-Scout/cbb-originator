"""Stage 09 JM2 correction — PHASE 1 ONLY (instrumentation, clipping / lower-tail audit, cold-start audit; ablations A0, A1, A2).

PILOT (frozen, deterministic, chronological TRAIN slice): F2025 games with 2024-12-01 <= tip < 2025-01-01 (eligible rows with
OOS p0). PARAMETERS of A1 / A2 are fitted on F2024 only (strictly earlier), never on the pilot.

A0  exact incumbent law: P(play) = p0 (independent); M = clip(mu + sigma * PS2(z), 0, 60) * D / E[D]  (production draw)
A1  A0 + doubly-bounded moment inversion and lower-tail fix:
      mu' = mu, except rows at the minutes_clip floor (mu == 1) -> E[y | A = 1, floor row] estimated on F2024 (by tier,
      partially pooled with n0 = 200 pseudo-rows toward the pooled floor mean);
      latent location a solves E[clip(a + sigma * e, 0, 40)] = mu' * 40 / E[D] (e = the PS2 standardized residual law of the
      row's band, evaluated exactly by quadrature; the Gaussian identity of the directive is reported alongside);
      M = clip(a + sigma * PS2(z), 0, 40) * D / 40  (regulation cap 40; OT scaled by the shared game D).
A2  A1 + cold-start regularization for COLD_NO_HISTORY rows (role label = canonical-id-hash rank, see the audit):
      mu'' = ridge-pooled calibration of realized played minutes on F2024 COLD_NO_HISTORY played rows:
      y = c0 + c1 * mu' + c2 * [arbitrary high-role label] + c3 * [tgi == 0], ridge toward (c0, c1, c2, c3) = (0, 1, 0, 0)
      with lambda chosen by 5-fold game-grouped CV on F2024 (grid declared here: 1, 10, 100, 1000 pseudo-rows).
The JM2 candidate sampler instrumented beside A0 is Stage 09 arm C (Hook A/B participation, exact-5 starters,
start-conditioned raw minutes, bounded projection, gamma 0, wR empirical) on the same draws.

    s9_phase1.py ROWS PA HOOKB HOOKC PS2_QMAP STRUCT OUT_DIR
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.optimize import brentq
from scipy.special import ndtr
from scipy.stats import norm
from cbb_platform.prod import rotation_s9 as R
import s9_common as C

rows, pa_path, hb_path, hc_path, qmap_path, struct_path, outdir = sys.argv[1:8]
SIMS, SEED = 400, 20261129
PILOT = (pd.Timestamp("2024-12-01", tz="UTC"), pd.Timestamp("2025-01-01", tz="UTC"))
t0 = time.time()
st = json.load(open(struct_path))
P_OT, E_DUR = np.asarray(st["structure"]["env"]["overtime"]["p"]), float(st["e_dur"])
qm = json.load(open(qmap_path))
EDG, PU, PQ = np.asarray(qm["edges"], float), np.asarray(qm["u"], float), [np.asarray(b["q"], float) for b in qm["bands"]]
hb, hc = json.load(open(hb_path)), json.load(open(hc_path))
BC = list(hb["coef"].keys())
BB = np.array([hb["coef"][c] for c in BC]) / np.array([hb["within_team_sd"][c] for c in BC])
CQ = {tuple(int(x) for x in k.split("|")): np.asarray(v, float) for k, v in hc["q"].items()}
RES_M, RES_V = hc["reservoir_per40"]["mean"], hc["reservoir_per40"]["var"]
FLOOR = 1.0


def band(mu):
    return np.clip(np.searchsorted(EDG, mu, side="right") - 1, 0, len(PQ) - 1)


def ps2_e(z, q):
    v = np.interp(ndtr(z), PU, q)
    v = np.where(z < -R.Z_KNOT, q[0] + (z + R.Z_KNOT), v)
    return np.where(z > R.Z_KNOT, q[-1] + (z - R.Z_KNOT), v)


ZG = np.linspace(-9, 9, 6001)
WZ = norm.pdf(ZG) * (ZG[1] - ZG[0])
WZ /= WZ.sum()
EG = [ps2_e(ZG, q) for q in PQ]                       # PS2 residual law per band on the quadrature grid


def e_clip(a, s, b, U=40.0):
    return float((np.clip(a + s * EG[b], 0.0, U) * WZ).sum())


def gauss_clip_mean(a, s, L=0.0, U=40.0):
    al, be = (L - a) / s, (U - a) / s
    return L * norm.cdf(al) + a * (norm.cdf(be) - norm.cdf(al)) - s * (norm.pdf(be) - norm.pdf(al)) + U * (1 - norm.cdf(be))


def invert(mu_t, s, b, fn):
    """Latent location with E[clip(a + s e, 0, 40)] = mu_t. Returns NaN (explicit disposition
    INFEASIBLE_UNDER_REGULATION_CAP) when mu_t is not attainable inside the bracket: E[clip] < 40 for every finite a."""
    lo, hi = -60.0 * s - 60.0, 100.0 + 60.0 * s
    flo, fhi = fn(lo, s, b) - mu_t, fn(hi, s, b) - mu_t
    if not (flo < 0 < fhi):
        return np.nan
    return brentq(lambda a: fn(a, s, b) - mu_t, lo, hi, xtol=1e-10, rtol=1e-12, maxiter=200)


# ---------------------------------------------------------------------------- data
d = pd.read_parquet(rows)
d = d[d["eligible"]].copy()
d["tip"] = pd.to_datetime(d["tip"], utc=True)
f24 = d[(d["fold_id"] == "F2024") & (d["played"] == 1) & d["y_min"].notna()].copy()
pil = d[(d["fold_id"] == "F2025") & d["p_play"].notna() & (d["tip"] >= PILOT[0]) & (d["tip"] < PILOT[1])].copy()
pil = pil.merge(pd.read_parquet(pa_path)[["game_id", "team_id", "player_id", "pA"]], on=["game_id", "team_id", "player_id"])
pil["band"] = band(pil["min_mu"].to_numpy())
pil["u_start"] = C.featB(pil, pil["pA"])[BC].to_numpy() @ BB
print(f"[{time.time()-t0:.0f}s] pilot {pil['game_id'].nunique()} games {len(pil)} rows; F2024 played rows {len(f24)}", flush=True)

audit = {"training_target": {
    "finding": "conditional expectation E[M | A = 1, X]: weighted ridge (MSE, intercept free, alpha 1e-4 * sum w) on y_min of PLAYED rows "
               "with a box row and minutes label (cbb_platform/v2/marginal.py:123-127, 204-210; props_v0.fit), then clipped to "
               "minutes_clip [1, 45]; sigma = weighted RMS residual by min_mu band [0,10,20,30,inf) (props_v0._sigma_bands). "
               "Not a latent / censored (Tobit) location.",
    "implication": "the production draw clip(mu + sigma e, 0, 60) has mean > mu wherever the lower bound binds (Jensen)"}}

# ---------------------------------------------------------------------------- A1 parameters (F2024)
fl = f24["min_mu"] <= FLOOR + 1e-9
pooled = float(f24.loc[fl, "y_min"].mean())
floor_tab = {}
for t in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS"):
    m = fl & (f24["role_diagnostic"] == t)
    n = int(m.sum())
    ybar = float(f24.loc[m, "y_min"].mean()) if n else pooled
    floor_tab[t] = {"n": n, "raw_mean": ybar if n else None, "pooled_mean": pooled,
                    "estimate": (n * ybar + 200.0 * pooled) / (n + 200.0)}
lt = f24[f24["role_diagnostic"] == "BENCH_9PLUS"]
audit["lower_tail_F2024"] = {
    "floor_rows_played": int(fl.sum()), "floor_rows_share_of_played": float(fl.mean()), "floor_estimates": floor_tab,
    "bench_played_minutes_quantiles": {str(q): float(lt["y_min"].quantile(q)) for q in (.01, .05, .1, .25, .5)},
    "bench_played_P_le_2": float((lt["y_min"] <= 2).mean()), "bench_played_P_le_5": float((lt["y_min"] <= 5).mean()),
    "floor_rows_played_minutes_quantiles": {str(q): float(f24.loc[fl, "y_min"].quantile(q)) for q in (.1, .25, .5, .75, .9)}}

# ---------------------------------------------------------------------------- A2 parameters (F2024 COLD_NO_HISTORY)
cn = f24[f24["cold_start_class"] == "COLD_NO_HISTORY"].copy()
allcn = d[(d["fold_id"] == "F2024") & (d["cold_start_class"] == "COLD_NO_HISTORY")]


def mu_A1(df):
    mu = df["min_mu"].to_numpy(float).copy()
    f = mu <= FLOOR + 1e-9
    mu[f] = df.loc[f, "role_diagnostic"].map({k: v["estimate"] for k, v in floor_tab.items()}).to_numpy()
    return mu


def design2(df, mu1):
    hi = df["role_diagnostic"].isin(["TOP5_MINUTES", "ROTATION_6_8"]).to_numpy(float)
    return np.column_stack([np.ones(len(df)), mu1, hi, (df["tgi"] == 0).to_numpy(float)])


X2 = design2(cn, mu_A1(cn))
y2 = cn["y_min"].to_numpy(float)
prior = np.array([0.0, 1.0, 0.0, 0.0])


def ridge_prior(X, y, lam):
    A = X.T @ X + lam * np.eye(X.shape[1])
    return np.linalg.solve(A, X.T @ y + lam * prior)


g2 = pd.factorize(cn["game_id"])[0] % 5
cv = {}
for lam in (1.0, 10.0, 100.0, 1000.0):
    err = []
    for k in range(5):
        b = ridge_prior(X2[g2 != k], y2[g2 != k], lam)
        err.append(((X2[g2 == k] @ b - y2[g2 == k]) ** 2).sum())
    cv[lam] = float(np.sum(err) / len(y2))
lam2 = min(cv, key=cv.get)
c2 = ridge_prior(X2, y2, lam2)
bs = np.array([ridge_prior(X2[i], y2[i], lam2) for i in
               [np.random.default_rng(SEED + j).integers(0, len(y2), len(y2)) for j in range(200)]])
hi_lab = allcn["role_diagnostic"].isin(["TOP5_MINUTES", "ROTATION_6_8"])
audit["cold_no_history"] = {
    "role_assignment_path": "cbb_platform/stage3/player_state.py:199-200 rank() OVER (PARTITION BY game, team ORDER BY "
                            "coalesce(pr_l5_min_per_app * pr_l5_appearances, 0) DESC, canonical_player_id): every player with no "
                            "L5 minutes is ordered by canonical_player_id (a hash) -> on teams with < 5 (< 8) players with L5 "
                            "minutes, cold players receive TOP5 / ROTATION labels arbitrarily; marginal.role_of maps rank -> tier; "
                            "the rank is a linear input of the minutes ridge (minutes_features) and of the participation logistic",
    "all_folds_high_role_rows": int(d[(d["cold_start_class"] == "COLD_NO_HISTORY") & d["role_diagnostic"].isin(["TOP5_MINUTES", "ROTATION_6_8"])].shape[0]),
    "F2024_rows": int(len(allcn)), "F2024_high_role_rows": int(hi_lab.sum()),
    "F2024_by_role": {t: {"n": int((allcn["role_diagnostic"] == t).sum()),
                          "realized_play_rate": float(allcn.loc[allcn["role_diagnostic"] == t, "played"].mean()),
                          "mean_min_mu": float(allcn.loc[allcn["role_diagnostic"] == t, "min_mu"].mean()),
                          "played_mean_minutes": float(allcn.loc[(allcn["role_diagnostic"] == t) & (allcn["played"] == 1), "y_min"].mean()),
                          "played_minutes_q": {str(q): float(allcn.loc[(allcn["role_diagnostic"] == t) & (allcn["played"] == 1), "y_min"].quantile(q))
                                               for q in (.1, .5, .9)},
                          "realized_starter_rate": float(allcn.loc[allcn["role_diagnostic"] == t, "starter"].mean()),
                          "opener_share": float((allcn.loc[allcn["role_diagnostic"] == t, "tgi"] == 0).mean())}
                      for t in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS")},
    "prior_fit": {"population": "F2024 COLD_NO_HISTORY played rows", "n": int(len(y2)), "lambda_cv": {str(k): v for k, v in cv.items()},
                  "lambda": lam2, "coef[c0, c1 mu', c2 high_role_label, c3 opener]": c2.tolist(),
                  "se_bootstrap": bs.std(0).tolist(), "authorized_features_absent": "returning team-minute share, recruiting / "
                  "transfer tier, curated starter signals are not in the incumbent OOS rows -> deferred to Stage 10"}}
print(f"[{time.time()-t0:.0f}s] A1 floor {floor_tab}; A2 lambda {lam2} coef {np.round(c2, 3)}", flush=True)

# ---------------------------------------------------------------------------- per-row parameters on the pilot
mu0, sg = pil["min_mu"].to_numpy(float), pil["min_sigma"].to_numpy(float)
b_ = pil["band"].to_numpy()
mu1 = mu_A1(pil)
mu2 = mu1.copy()
cnm = (pil["cold_start_class"] == "COLD_NO_HISTORY").to_numpy()
mu2[cnm] = np.clip(design2(pil[cnm], mu1[cnm]) @ c2, FLOOR, 45.0)
a1 = np.array([invert(m * 40 / E_DUR, s, b, e_clip) for m, s, b in zip(mu1, sg, b_)])
a2 = np.array([invert(m * 40 / E_DUR, s, b, e_clip) for m, s, b in zip(mu2, sg, b_)])
ag = np.array([invert(m * 40 / E_DUR, s, b, lambda a, s_, b__: gauss_clip_mean(a, s_)) for m, s, b in zip(mu1, sg, b_)])
inf1, inf2 = ~np.isfinite(a1), ~np.isfinite(a2)
okk = np.flatnonzero(~inf1)[:2000]
chk = np.array([e_clip(a1[i], sg[i], b_[i]) for i in okk]) - (mu1[okk] * 40 / E_DUR)
audit["inversion"] = {"rows": int(len(a1)), "max_abs_moment_error_2000_rows": float(np.abs(chk).max()),
                      "INFEASIBLE_UNDER_REGULATION_CAP_A1": int(inf1.sum()), "INFEASIBLE_UNDER_REGULATION_CAP_A2": int(inf2.sum()),
                      "infeasible_rows_min_mu_range": [float(mu1[inf1].min()), float(mu1[inf1].max())] if inf1.any() else None,
                      "infeasible_disposition": "row keeps the unmodified A0 draw (counted; no epsilon clamp)",
                      "mean_shift_a_minus_mu_reg": float(np.nanmean(a1 - mu1 * 40 / E_DUR)),
                      "gaussian_identity_vs_ps2_law_mean_abs_location_diff": float(np.nanmean(np.abs(ag - a1))),
                      "rows_with_downshift_gt_1min": int(np.nansum((mu1 * 40 / E_DUR) - a1 > 1))}

# ---------------------------------------------------------------------------- simulation (common random numbers)
recs, teams, dist = [], [], []
regime_of = {}
for gid, gp in pil.groupby("game_id", sort=True):
    ix = gp.index.to_numpy()
    n = len(ix)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
    dur = R.duration(rng.random(SIMS), P_OT)
    Z = rng.standard_normal((SIMS, n))
    Up = rng.random((SIMS, n))
    Us = rng.random((SIMS, n))
    loc = pil.index.get_indexer(ix)
    p0 = gp["p_play"].to_numpy()
    E = np.empty_like(Z)
    for k in np.unique(b_[loc]):
        c = b_[loc] == k
        E[:, c] = ps2_e(Z[:, c], PQ[k])
    pre = mu0[loc] + sg[loc] * E                                        # raw sampled, before clipping
    A0 = np.clip(pre, 0, 60) * (dur / E_DUR)[:, None]
    A1 = np.clip(a1[loc] + sg[loc] * E, 0, 40) * (dur / 40.0)[:, None]
    A2 = np.clip(a2[loc] + sg[loc] * E, 0, 40) * (dur / 40.0)[:, None]
    A1 = np.where(np.isfinite(a1[loc])[None, :], A1, A0)                # INFEASIBLE_UNDER_REGULATION_CAP -> A0 draw
    A2 = np.where(np.isfinite(a2[loc])[None, :], A2, A0)
    act0 = Up < p0
    # JM2-style candidate (Stage 09 arm C) on the same draws
    team = gp["team_id"].to_numpy()
    pA = gp["pA"].to_numpy()
    start = np.zeros((SIMS, n), bool)
    pi = np.zeros(n)
    for t in np.unique(team):
        c = team == t
        if c.sum() >= 5:
            u = gp.loc[c, "u_start"].to_numpy()
            pi[c] = R.inclusion_probs(u[None], np.ones((1, c.sum()), bool))[0]
            start[:, c] = R.cl_sample(u, np.ones(c.sum(), bool), Us[:, c])
    q = np.clip((pA - pi) / np.where(pi < 1, 1 - pi, 1), 0, 1)
    actC = start | (~start & (Up < q))
    U = ndtr(Z)
    eps = np.empty_like(Z)
    for j in range(n):
        for sf in (0, 1):
            cc = start[:, j] == bool(sf)
            if cc.any():
                eps[cc, j] = R.map_q(U[cc, j], Z[cc, j], CQ[(int(b_[loc][j]), sf)])
    rawC = np.clip(mu0[loc] + sg[loc] * eps, 0, 60) * (dur / E_DUR)[:, None]
    projC = np.zeros_like(rawC)
    wbar = float(np.mean(sg[loc] ** 2))
    for t in np.unique(team):
        c = team == t
        m_, _ = R.project(rawC[:, c], np.full((SIMS, c.sum()), wbar), actC[:, c], dur, RES_M * dur / 40.0, RES_V)
        projC[:, c] = m_
    # pregame team regime (knowable history only)
    est = (gp["h_min_l3"].fillna(0) >= 15) & (gp["h_app_n"].fillna(0) >= 3)
    for t in np.unique(team):
        c = (team == t)
        cs = pd.Series(c, index=gp.index)
        fresh = (est & cs & (gp["h_miss_streak"] == 1)).any()
        ret = (est & cs & (gp["h_miss_streak"] >= 2)).any()
        regime = "FRESH_SHOCK" if fresh else ("RETURN_CANDIDATE" if ret else "NORMAL")
        regime_of[(gid, t)] = regime
        yt = gp.loc[c, "y_min"].where(gp.loc[c, "played"] > 0, 0).fillna(0).to_numpy()
        teams.append({"game_id": gid, "team_id": t, "regime": regime, "ot": gp["ot"].iat[0],
                      "T_base_p_mu": float((p0[c] * mu0[loc][c]).sum()),
                      "T_A0_raw_unclipped": float((act0[:, c] * pre[:, c]).sum(1).mean()),
                      "T_A0_clipped_scaled": float((act0[:, c] * A0[:, c]).sum(1).mean()),
                      "T_A1": float((act0[:, c] * A1[:, c]).sum(1).mean()), "T_A2": float((act0[:, c] * A2[:, c]).sum(1).mean()),
                      "T_C_raw": float((actC[:, c] * rawC[:, c]).sum(1).mean()), "T_C_proj": float((actC[:, c] * projC[:, c]).sum(1).mean()),
                      "T_5D": float((5 * dur).mean()), "T_realized_candidates": float(yt.sum()),
                      "cons_A0_within1": float((np.abs((act0[:, c] * A0[:, c]).sum(1) - 5 * dur) <= 1).mean()),
                      "cons_A1_within1": float((np.abs((act0[:, c] * A1[:, c]).sum(1) - 5 * dur) <= 1).mean()),
                      "cons_A2_within1": float((np.abs((act0[:, c] * A2[:, c]).sum(1) - 5 * dur) <= 1).mean()),
                      "cons_C_within1": float((np.abs((actC[:, c] * projC[:, c]).sum(1) + 0 - 5 * dur) <= 1).mean())})
    y = gp["y_min"].where(gp["played"] > 0, 0).fillna(0).to_numpy()
    pl = gp["played"].to_numpy() > 0
    out = gp[["game_id", "team_id", "player_id", "role_diagnostic", "cold_start_class", "tgi", "played", "starter", "h_miss_streak",
              "h_app_n", "p_play", "pA", "min_mu", "min_sigma"]].copy()
    out["y"] = y
    out["regime"] = [regime_of[(gid, t)] for t in team]
    out["mu_A1"], out["mu_A2"], out["a_A1"], out["a_A2"] = mu1[loc], mu2[loc], a1[loc], a2[loc]
    out["raw_unclipped_mean"] = pre.mean(0)
    out["A0_post_clip_mean"] = np.clip(pre, 0, 60).mean(0)
    out["C_proj_transfer"] = (actC * (projC - rawC)).mean(0)             # net minutes moved by projection (unconditional)
    cols = {}
    for name, M, act, p, w_ in (("A0", A0, act0, p0, None), ("A1", A1, act0, p0, None), ("A2", A2, act0, p0, None),
                                ("C", projC, actC, pi + (1 - pi) * q, actC)):
        cw = np.ones_like(M) if w_ is None else w_.astype(float)
        ok = cw.sum(0) > 0
        wn = np.where(ok, cw / np.where(ok, cw.sum(0), 1), 0)
        em = (wn * M).sum(0)
        var = (wn * (M - em) ** 2).sum(0)
        X = act * M
        cols[f"{name}_Ecm"] = np.where(ok, em, np.nan)
        cols[f"{name}_Vcm"] = np.where(ok, var, np.nan)
        cols[f"{name}_Eum"] = X.mean(0)
        cols[f"{name}_Vum"] = X.var(0)
        cols[f"{name}_P0c"] = np.where(ok, (wn * (M <= 0)).sum(0), np.nan)
        cols[f"{name}_P2c"] = np.where(ok, (wn * (M <= 2)).sum(0), np.nan)
        o = np.argsort(M, axis=0)
        Ms, Ws = np.take_along_axis(M, o, 0), np.take_along_axis(wn, o, 0)
        Fc = np.cumsum(Ws, 0)
        q10 = Ms[np.argmax(Fc >= 0.1, axis=0), np.arange(n)]
        q90 = Ms[np.argmax(Fc >= 0.9, axis=0), np.arange(n)]
        cols[f"{name}_q10"], cols[f"{name}_q90"] = q10, q90
        e1 = (wn * np.abs(M - y[None])).sum(0)
        e2 = 2 * (Ws * Ms * (Fc - Ws - (1 - Fc))).sum(0)
        cols[f"{name}_crps_c"] = np.where(ok & pl, e1 - 0.5 * e2, np.nan)
        Xs = np.sort(X, 0)
        k = np.arange(1, SIMS + 1)[:, None]
        cols[f"{name}_crps_u"] = np.abs(X - y[None]).mean(0) - (Xs * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2
        cols[f"{name}_p"] = p
    recs.append(pd.concat([out, pd.DataFrame(cols, index=out.index)], axis=1))
e = pd.concat(recs)
tm = pd.DataFrame(teams)
e.to_parquet(f"{outdir}/phase1_rows.parquet", index=False)
tm.to_parquet(f"{outdir}/phase1_teams.parquet", index=False)
json.dump(audit, open(f"{outdir}/phase1_audit.json", "w"), indent=1, default=float)
print(f"[{time.time()-t0:.0f}s] wrote {len(e)} rows, {len(tm)} team-games", flush=True)
