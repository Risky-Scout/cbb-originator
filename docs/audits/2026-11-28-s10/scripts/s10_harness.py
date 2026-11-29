"""S10 reusable causal evaluation harness (Gate 1.3) + Gate 2 arms.

Design: ONE row table per evaluation population (Stage 09 eligible rows, identical for every arm), arm inputs added as
columns, then a per-game simulation with COMMON RANDOM NUMBERS (draws depend only on SEED and game id, never on the arm),
so each arm's row-level metric file is computed once, cached, and paired with any other arm later.

    s10_harness.py build                      -> WORK/rows.parquet (+ chronological Hook A/B fits, fit log)
    s10_harness.py sim ARM SEASON             -> WORK/eval_{SEASON}_{ARM}.parquet  (ARM in A0, S9C, M1_RAW, M1)
    s10_harness.py report SEASON ARM_B ARM_A  -> RESULTS/cmp_{SEASON}_{ARM_B}_vs_{ARM_A}.json
Paths are fixed below (research only; production never imports this file).
"""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from scipy.optimize import minimize
from scipy.special import ndtr, gammaln
from cbb_platform.prod import rotation_s9 as R

ROOT = Path(".")
S9W = ROOT / "data/qa/large/stage09_work"
WORK = ROOT / "data/qa/large/s10_work"
RES = ROOT / "docs/audits/2026-11-28-s10/results"
STRUCT = ROOT / "data/qa/large/stage08_mirror/models/2026-11-27/jm1_structural.json"
QMAP = ROOT / "cbb_platform/prod/minutes_state_qmap.json"
OOS = ROOT / "modeling/v2_oos/oos_forecasts_phase1b_v1ref.parquet"
SIMS, SEED, B = 400, 20261129, 1000
LAM_A, L2_B = 0.3, 10.0                       # fixed at the Stage 09 selections (no new grid)
ST = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV"]
COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"], "STOCKS": ["STL", "BLK"]}
ALLS = ST + list(COMBOS)
KMAX, NFFT, GRID = 80, 256, np.arange(0, 60.5, 0.5)
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)

struct = json.load(open(STRUCT))
P_OT, E_DUR = np.asarray(struct["structure"]["env"]["overtime"]["p"]), float(struct["e_dur"])
BETA = np.array([struct["structure"]["glm"]["stats"][s]["coef"]["log_minutes_ratio"] for s in ST])
PHI = np.array([struct["conditional_dispersion"][s]["phi"] for s in ST])
qm = json.load(open(QMAP))
EDG, PU, PQ = np.asarray(qm["edges"], float), np.asarray(qm["u"], float), [np.asarray(b["q"], float) for b in qm["bands"]]


# ============================================================================ primitives (identical to Stage 09 s9_chrono)
def band(mu):
    return np.clip(np.searchsorted(EDG, mu, side="right") - 1, 0, len(PQ) - 1)


def ps2_e(z, q):
    v = np.interp(ndtr(z), PU, q)
    v = np.where(z < -R.Z_KNOT, q[0] + (z + R.Z_KNOT), v)
    return np.where(z > R.Z_KNOT, q[-1] + (z - R.Z_KNOT), v)


def nb_pmf(lam, phi):
    k = np.arange(KMAX + 1)
    lam = np.maximum(lam, 1e-9)[..., None]
    if phi <= 0:
        return np.exp(k * np.log(lam) - lam - gammaln(k + 1))
    r = 1 / phi
    return np.exp(gammaln(k + r) - gammaln(r) - gammaln(k + 1) + r * np.log(r / (r + lam)) + k * np.log(lam / (r + lam)))


def crps_pmf(P, y):
    F = np.cumsum(P, -1)
    return ((F - (np.arange(P.shape[-1])[None] >= y[:, None])) ** 2).sum(-1)


def stat_block(M, mu, anchor, yst):
    n = M.shape[1]
    idx = np.clip(np.round(M / 0.5).astype(int), 0, len(GRID) - 1)
    W = np.stack([np.bincount(idx[:, j], minlength=len(GRID)) for j in range(n)]).astype(float)
    W /= W.sum(1, keepdims=True)
    used = W.sum(0) > 0
    g, Wu = GRID[used], W[:, used]
    ratio = np.maximum(g, 1.0)[None, :] / np.maximum(anchor, 1e-6)[:, None]
    pm = {s: nb_pmf(mu[:, si, None] * ratio ** BETA[si], PHI[si]) for si, s in enumerate(ST)}
    out = {s: crps_pmf(np.einsum("ng,ngk->nk", Wu, pm[s]), yst[s]) for s in ST}
    fft = {s: np.fft.rfft(pm[s], NFFT, axis=-1) for s in ST}
    for c, parts in COMBOS.items():
        f = fft[parts[0]]
        for p_ in parts[1:]:
            f = f * fft[p_]
        out[c] = crps_pmf(np.einsum("ng,ngk->nk", Wu, np.clip(np.fft.irfft(f, NFFT, axis=-1), 0, None)), yst[c])
    return out


def team_tensor(d, F):
    key = d["game_id"] + "|" + d["team_id"]
    codes, uk = pd.factorize(key)
    pos = d.groupby(codes).cumcount().to_numpy()
    T, N, P = len(uk), int(pos.max()) + 1, F.shape[1]
    X = np.zeros((T, N, P)); M = np.zeros((T, N), bool); Y = np.zeros((T, N))
    X[codes, pos] = F.to_numpy(); M[codes, pos] = True; Y[codes, pos] = d["starter"].to_numpy()
    return X, M, Y


# ============================================================================ B1 sealed law (Stage 09 accepted component)
PRM = R.params()
SC = 40.0 / PRM["B1"]["e_dur"]
B1_EDGES, B1_Q = np.asarray(PRM["B1"]["edges_mu_reg"]), np.asarray(PRM["B1"]["q"])


def b1_params(mu, sigma):
    bn = R.b1_bin(mu, mu * SC, B1_EDGES)
    tgt = np.minimum(np.where(bn == 0, PRM["B1"]["floor_target_reg"], mu * SC), 40.0 - 1e-3)
    s = sigma * SC
    return R.b1_solve(tgt, s, B1_Q[bn]), s, bn


# ============================================================================ chronological Hook A / Hook B on native inputs
def fit_hookA(tr):
    X, st = R.designA(tr)
    lam_eff = LAM_A * len(tr) / 1e4
    b, H = R.ridge_logistic(X, tr["played"].to_numpy(float), 0.0, lam_eff)
    return {"b": b, "st": st, "n": int(len(tr)), "lam_eff": lam_eff}


def apply_hookA(h, d):
    X, _ = R.designA(d, h["st"])
    return R.sigmoid(X @ h["b"])


def fit_hookB(tr, pa):
    tr = tr.assign(_pa=pa)
    tg = tr.groupby(["game_id", "team_id"]).agg(n=("player_id", "size"), ns=("starter", "sum")).reset_index()
    ok = tg[(tg["n"] >= 5) & (tg["ns"] == 5)][["game_id", "team_id"]]
    x = tr.merge(ok, on=["game_id", "team_id"])
    F = R.featB(x, x["_pa"])
    key = (x["game_id"] + "|" + x["team_id"]).to_numpy()
    Fd = F - F.groupby(key).transform("mean")
    wsd = Fd.std()
    cols = [c for c in F.columns if wsd[c] > 1e-8]
    X, M, Y = team_tensor(x, Fd[cols] / wsd[cols])
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        r = minimize(lambda b: R.cl_negll(b, X, M, Y, 5, L2_B), np.zeros(X.shape[2]), jac=True, method="L-BFGS-B",
                     options={"maxiter": 1000, "gtol": 1e-7, "ftol": 1e-13, "maxls": 40})
        f, g = R.cl_negll(r.x, X, M, Y, 5, L2_B)
    return {"coef": dict(zip(cols, r.x.tolist())), "within_team_sd": {c: float(wsd[c]) for c in cols}, "success": bool(r.success),
            "nit": int(r.nit), "max_abs_grad": float(np.abs(g).max()), "team_games": int(M.shape[0]), "finite": bool(np.isfinite(f))}


def u_start(h, d, pa):
    F = R.featB(d, pa)
    cols = list(h["coef"])
    return F[cols].to_numpy() @ (np.array([h["coef"][c] for c in cols]) / np.array([h["within_team_sd"][c] for c in cols]))


def starters_fill(d, pA, u):
    """exact-5 inclusion probabilities per team, q fill preserving pA where feasible (S9 rule)."""
    key = (d["game_id"] + "|" + d["team_id"]).to_numpy()
    pi = np.zeros(len(d)); disp = np.full(len(d), "FIT", dtype=object)
    for ix in pd.Series(np.arange(len(key))).groupby(key).indices.values():
        try:
            pi[ix] = R.inclusion_probs_clamped(u[ix], np.zeros(len(ix), bool), np.zeros(len(ix), bool))
        except R.InfeasibleTeamState:
            disp[ix] = "INFEASIBLE_STARTER_STATE"
    q = np.clip((pA - pi) / np.where(pi < 1, 1 - pi, 1.0), 0.0, 1.0)
    p = np.where(disp == "FIT", pi + (1 - pi) * q, pA)
    return pi, q, p, disp


# ============================================================================ build
def build():
    d = pd.read_parquet(S9W / "s9_rows.parquet")
    d = d[d["eligible"] & d["fold_id"].isin(["F2025", "F2026"])].copy()
    d["tip"] = pd.to_datetime(d["tip"], utc=True)
    ids = pd.read_parquet(OOS, columns=["player_game_example_id", "fold_id", "game_id", "team_id", "player_id"])
    nat = pd.read_parquet(WORK / "native_oos.parquet").merge(ids, on=["player_game_example_id", "fold_id"], how="left", validate="one_to_one")
    keepn = ["fold_id", "game_id", "team_id", "player_id", "rank_hf", "rkey", "p_nat", "mu_nat", "sigma_nat", "p_inc_repro", "mu_inc_repro"] + \
            [f"{s}_mu_nat" for s in ST]
    d = d.merge(nat[keepn], on=["fold_id", "game_id", "team_id", "player_id"], how="left", validate="one_to_one")
    assert d["mu_nat"].notna().all()
    assert np.nanmax(np.abs(d["mu_inc_repro"] - d["min_mu"])) < 1e-8 and np.nanmax(np.abs(d["p_inc_repro"] - d["p_play"])) < 1e-8
    b2 = pd.concat([pd.read_parquet(S9W / "phase2a/b2_repredict.parquet"), pd.read_parquet(S9W / "chrono/b2_repredict_2026.parquet")])
    b2 = b2.merge(ids, on=["player_game_example_id", "fold_id"], how="left", validate="one_to_one")
    b2 = b2[["fold_id", "game_id", "team_id", "player_id", "p_hf", "mu_hf", "sigma_hf"] + [f"{s}_mu_hf" for s in ST]].drop_duplicates(["fold_id", "game_id", "team_id", "player_id"])
    d = d.merge(b2, on=["fold_id", "game_id", "team_id", "player_id"], how="left", validate="one_to_one")
    d = d[d["p_nat"].notna()].reset_index(drop=True)                    # F2025 / F2026 rows with OOS participation
    d["role_tier"] = R.role_tier(d["rank_hf"])
    d["p_base"], d["mu_core"] = d["p_nat"], d["mu_nat"]
    d["month_start"] = pd.to_datetime(d["tip"].dt.strftime("%Y-%m-01"), utc=True)
    # ---- M1_RAW: native + B1
    m, s, bn = b1_params(d["mu_nat"].to_numpy(float), d["sigma_nat"].to_numpy(float))
    d["M1_loc"], d["M1_scale"], d["M1_bin"] = m, s, bn
    # ---- M1 hooks, expanding monthly
    fits = []
    d["M1_pA"], d["M1_u"] = d["p_nat"], np.nan
    for ms in sorted(d["month_start"].unique()):
        tr, ev = d[d["tip"] < ms], d["month_start"] == ms
        if len(tr) < 20000:
            fits.append({"month": str(ms), "train_rows": int(len(tr)), "hooks": "IDENTITY_INSUFFICIENT_PRIOR_ROWS"})
            continue
        hA = fit_hookA(tr)
        hB = fit_hookB(tr, apply_hookA(hA, tr))
        d.loc[ev, "M1_pA"] = apply_hookA(hA, d[ev])
        d.loc[ev, "M1_u"] = u_start(hB, d[ev], d.loc[ev, "M1_pA"].clip(1e-12, 1 - 1e-12))
        fits.append({"month": str(ms), "train_rows": int(len(tr)), "train_max_tip": str(tr["tip"].max()), "hookA_n": hA["n"],
                     "hookA_coef": dict(zip(["intercept", "logit_p_base"] + hA["st"]["cols"], hA["b"].tolist())),
                     "hookB": hB, "eval_rows": int(ev.sum())})
        log("hooks", ms.date(), len(tr), hB["success"], hB["nit"], f"{hB['max_abs_grad']:.1e}")
    hk = d["M1_u"].notna()
    d["M1_pstart"], d["M1_q"], d["M1_p"], d["M1_disp"] = 0.0, np.nan, d["M1_pA"], "HOOKS_IDENTITY"
    pi, q, p, disp = starters_fill(d[hk], d.loc[hk, "M1_pA"].to_numpy(), d.loc[hk, "M1_u"].to_numpy())
    d.loc[hk, "M1_pstart"], d.loc[hk, "M1_q"], d.loc[hk, "M1_p"], d.loc[hk, "M1_disp"] = pi, q, p, disp
    # ---- S9C frozen (F2026 only; chronological there)
    s26 = d["fold_id"] == "F2026"
    inp = d[s26].drop(columns=["p_base", "mu_core"]).rename(columns={"p_hf": "p_base", "rank_hf": "role_rank_hf"})
    sc = R.shadow_score(inp)
    for c in ("p_play", "p_start", "u_start", "b1_location", "b1_scale", "b1_bin", "mu_minutes", "s9_disposition"):
        d.loc[s26, f"S9C_{c}"] = sc[c].to_numpy()
    d.to_parquet(WORK / "rows.parquet", index=False)
    json.dump({"hook_fits": fits, "rows": int(len(d)), "rows_by_fold": d["fold_id"].value_counts().to_dict(),
               "M1_dispositions": d["M1_disp"].value_counts().to_dict()}, open(RES / "gate2_hook_fits.json", "w"), indent=1, default=str)
    log("built", len(d))


# ============================================================================ simulation (common random numbers)
def arm_inputs(gp, arm):
    if arm == "A0":
        return dict(kind="A0", p=gp["p_play"].to_numpy(), mus=np.column_stack([gp[f"{s}_mu"] for s in ST]), anc=gp["min_mu"].to_numpy())
    if arm == "M1_RAW":
        return dict(kind="B1", p=gp["p_nat"].to_numpy(), loc=gp["M1_loc"].to_numpy(), sc=gp["M1_scale"].to_numpy(), bn=gp["M1_bin"].to_numpy().astype(int),
                    mus=np.column_stack([gp[f"{s}_mu_nat"] for s in ST]), anc=gp["mu_nat"].to_numpy())
    if arm == "M1":
        return dict(kind="B1", p=gp["M1_p"].to_numpy(), loc=gp["M1_loc"].to_numpy(), sc=gp["M1_scale"].to_numpy(), bn=gp["M1_bin"].to_numpy().astype(int),
                    mus=np.column_stack([gp[f"{s}_mu_nat"] for s in ST]), anc=gp["mu_nat"].to_numpy(),
                    u=gp["M1_u"].to_numpy(), pi=gp["M1_pstart"].to_numpy(), q=gp["M1_q"].to_numpy(), disp=gp["M1_disp"].to_numpy())
    if arm == "S9C":
        return dict(kind="B1", p=gp["S9C_p_play"].to_numpy(float), loc=gp["S9C_b1_location"].to_numpy(float), sc=gp["S9C_b1_scale"].to_numpy(float),
                    bn=gp["S9C_b1_bin"].to_numpy(float).astype(int), mus=np.column_stack([gp[f"{s}_mu_hf"] for s in ST]), anc=gp["mu_hf"].to_numpy(),
                    u=gp["S9C_u_start"].to_numpy(float), pi=gp["S9C_p_start"].to_numpy(float),
                    q=np.clip((gp["S9C_p_play"].to_numpy(float) - gp["S9C_p_start"].to_numpy(float)) / np.where(gp["S9C_p_start"] < 1, 1 - gp["S9C_p_start"], 1), 0, 1),
                    disp=gp["S9C_s9_disposition"].to_numpy())
    raise ValueError(arm)


def sim(arm, season):
    d = pd.read_parquet(WORK / "rows.parquet")
    d = d[d["fold_id"] == season].reset_index(drop=True)
    recs = []
    for gid, gp in d.groupby("game_id", sort=True):
        gp = gp.reset_index(drop=True)
        n = len(gp)
        rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
        dur = R.duration(rng.random(SIMS), P_OT)
        Z = rng.standard_normal((SIMS, n)); Up = rng.random((SIMS, n)); Us = rng.random((SIMS, n))
        a = arm_inputs(gp, arm)
        if a["kind"] == "A0":
            E = np.empty_like(Z); b0 = band(gp["min_mu"].to_numpy())
            for k in np.unique(b0):
                E[:, b0 == k] = ps2_e(Z[:, b0 == k], PQ[k])
            M = np.clip(gp["min_mu"].to_numpy() + gp["min_sigma"].to_numpy() * E, 0, 60) * (dur / E_DUR)[:, None]
        else:
            M = R.b1_draw(a["loc"], a["sc"], B1_Q[a["bn"]], ndtr(Z), dur)
        p = a["p"]
        if "u" in a:
            team = gp["team_id"].to_numpy()
            start = np.zeros((SIMS, n), bool)
            for t in np.unique(team):
                c = team == t
                if (a["disp"][c] == "FIT").all() and c.sum() >= 5 and np.isfinite(a["u"][c]).all():
                    start[:, c] = R.cl_sample(a["u"][c], np.ones(c.sum(), bool), Us[:, c])
            fit = np.isin(a["disp"], ["FIT"]) & np.isfinite(a["u"])
            q = np.where(fit, a["q"], p)
            act = np.where(fit[None], start | (~start & (Up < q[None])), Up < p[None])
            pst = np.where(fit, a["pi"], np.nan)
        else:
            act = Up < p[None]
            pst = np.full(n, np.nan)
        yv = gp["y_min"].where(gp["played"] > 0, 0).fillna(0).to_numpy(); pl = gp["played"].to_numpy() > 0
        yst = {s: gp[f"y_{s}"].fillna(0).to_numpy().astype(int) for s in ST}
        for c_, parts in COMBOS.items():
            yst[c_] = sum(yst[p_] for p_ in parts)
        X = act * M
        Ms, Xs = np.sort(M, 0), np.sort(X, 0); k = np.arange(1, SIMS + 1)[:, None]
        pc = np.clip(p, 1e-12, 1 - 1e-12)
        out = {"game_id": gp["game_id"], "team_id": gp["team_id"], "player_id": gp["player_id"],
               "Ecm": M.mean(0), "Vcm": M.var(0), "P0c": (M <= 0).mean(0), "p": p, "p_start": pst,
               "crps_c": np.where(pl, np.abs(M - yv[None]).mean(0) - (Ms * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2, np.nan),
               "crps_u": np.abs(X - yv[None]).mean(0) - (Xs * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2,
               "ll": -(pl * np.log(pc) + (~pl) * np.log1p(-pc)), "brier": (p - pl) ** 2}
        for s, v in stat_block(M, a["mus"], a["anc"], yst).items():
            out[s] = np.where(pl, v, np.nan)
        recs.append(pd.DataFrame(out))
    e = pd.concat(recs, ignore_index=True)
    e.to_parquet(WORK / f"eval_{season}_{arm}.parquet", index=False)
    log("sim", arm, season, len(e))


# ============================================================================ paired comparison
def report(season, arm_b, arm_a):
    d = pd.read_parquet(WORK / "rows.parquet")
    d = d[d["fold_id"] == season].sort_values(["game_id"], kind="mergesort").reset_index(drop=True)
    ea = pd.read_parquet(WORK / f"eval_{season}_{arm_a}.parquet")
    eb = pd.read_parquet(WORK / f"eval_{season}_{arm_b}.parquet")
    keys = ["game_id", "team_id", "player_id"]
    m = d[keys + ["played", "y_min", "role_tier", "role_diagnostic", "cold_start_class", "tgi", "p_play", "starter", "tip",
                  "role_l5_minutes_rank", "h_miss_streak", "h_app_n"]].merge(ea, on=keys).merge(eb, on=keys, suffixes=("_a", "_b"))
    assert len(m) == len(d) == len(ea) == len(eb)
    gcode, gi = np.unique(m["game_id"], return_inverse=True); G = len(gcode)
    dcode, di = np.unique(m["tip"].dt.tz_convert("UTC").dt.date.astype(str), return_inverse=True); D = len(dcode)
    Wg = np.random.default_rng(SEED).multinomial(G, np.full(G, 1 / G), size=B).astype(float)
    Wd = np.random.default_rng(SEED + 7).multinomial(D, np.full(D, 1 / D), size=B).astype(float)

    def boot(v, mask):
        v = np.asarray(v, float); mask = np.asarray(mask, bool) & np.isfinite(v)
        out = {}
        for nm, idx, W, K in (("game", gi, Wg, G), ("date", di, Wd, D)):
            s = np.bincount(idx[mask], weights=v[mask], minlength=K); n = np.bincount(idx[mask], minlength=K).astype(float)
            b = (W @ s) / np.maximum(W @ n, 1e-12)
            out[nm] = [float(np.quantile(b, .025)), float(np.quantile(b, .975))]
        return {"delta": float(v[mask].mean()) if mask.any() else None, "ci_game": out["game"], "ci_date": out["date"], "n": int(mask.sum())}

    pl = (m["played"] > 0).to_numpy()
    y = m["y_min"].where(pl, 0).fillna(0).to_numpy()

    def summ(mask):
        r = {"rows": int(mask.sum()), "played": int((mask & pl).sum()), "levels": {}, "delta_b_minus_a": {}}
        for t, sfx in (("a", "_a"), ("b", "_b")):
            mp = mask & pl
            r["levels"][t] = {"ll": float(m.loc[mask, "ll" + sfx].mean()), "brier": float(m.loc[mask, "brier" + sfx].mean()),
                              "crps_u": float(m.loc[mask, "crps_u" + sfx].mean()), "crps_c": float(m.loc[mp, "crps_c" + sfx].mean()),
                              "bias_c": float((m["Ecm" + sfx] - y)[mp].mean()),
                              "var_ratio": float(m.loc[mp, "Vcm" + sfx].mean() / ((y - m["Ecm" + sfx]) ** 2)[mp].mean()),
                              "P0_forecast": float(m.loc[mp, "P0c" + sfx].mean()), "p_mean": float(m.loc[mask, "p" + sfx].mean()),
                              **{s: float(m.loc[mp, s + sfx].mean()) for s in ALLS}}
        r["realized_play_rate"] = float(pl[mask].mean()) if mask.any() else None
        for mtr in ["ll", "brier", "crps_u", "crps_c"] + ALLS:
            r["delta_b_minus_a"][mtr] = boot(m[mtr + "_b"] - m[mtr + "_a"], mask if mtr in ("ll", "brier", "crps_u") else mask & pl)
        return r

    ones = np.ones(len(m), bool)
    res = {"season": season, "arm_b": arm_b, "arm_a": arm_a, "games": G, "dates": D, "overall": summ(ones)}
    for t in R.TIERS:
        res[f"tier_hf={t}"] = summ((m["role_tier"] == t).to_numpy())
    for c in ("COLD_NO_HISTORY", "COLD_EARLY_SEASON", "COLD_TRANSFER_IN"):
        res[f"cold={c}"] = summ((m["cold_start_class"] == c).to_numpy())
    res["openers_tgi_le_2"] = summ((m["tgi"] <= 2).to_numpy())
    res["p0_gt_0.97"] = summ((m["p_play"] > 0.97).to_numpy())
    res["return_from_absence(miss_streak>=1, h_app_n>=1)"] = summ(((m["h_miss_streak"].fillna(0) >= 1) & (m["h_app_n"].fillna(0) >= 1)).to_numpy())
    for mo, g in m.groupby(m["tip"].dt.tz_convert("UTC").dt.month):
        res[f"month={mo:02d}"] = summ((m["tip"].dt.tz_convert("UTC").dt.month == mo).to_numpy())
    # starters
    st = {}
    for t, sfx in (("a", "_a"), ("b", "_b")):
        ps = m["p_start" + sfx].to_numpy(float)
        ok = np.isfinite(ps)
        if ok.any():
            pc = np.clip(ps[ok], 1e-9, 1 - 1e-9); ys = m["starter"].to_numpy()[ok]
            ex = []
            for _, g in m[ok].groupby(["game_id", "team_id"]):
                if g["starter"].sum() == 5 and len(g) >= 5:
                    ex.append(len(set(g.loc[g["starter"] == 1, "player_id"]) & set(g.nlargest(5, "p_start" + sfx)["player_id"])))
            ex = np.array(ex)
            st[t] = {"rows": int(ok.sum()), "logloss": float(-(ys * np.log(pc) + (1 - ys) * np.log(1 - pc)).mean()),
                     "brier": float(((pc - ys) ** 2).mean()), "team_games": int(len(ex)), "top5_exact": float((ex == 5).mean()), "overlap": float(ex.mean())}
    ex = []
    for _, g in m.groupby(["game_id", "team_id"]):
        if g["starter"].sum() == 5 and len(g) >= 5:
            ex.append(len(set(g.loc[g["starter"] == 1, "player_id"]) & set(g.nsmallest(5, "role_l5_minutes_rank")["player_id"])))
    ex = np.array(ex)
    st["incumbent_rank_top5"] = {"team_games": int(len(ex)), "top5_exact": float((ex == 5).mean()), "overlap": float(ex.mean())}
    res["starters"] = st
    o = res["overall"]["delta_b_minus_a"]
    res["improve_rule"] = {"crps_c_ub": o["crps_c"]["ci_game"][1], "crps_u_ub": o["crps_u"]["ci_game"][1], "ll_ub": o["ll"]["ci_game"][1],
                           "PASS": bool(o["crps_c"]["ci_game"][1] < 0 and o["crps_u"]["ci_game"][1] < 0 and o["ll"]["ci_game"][1] < 0)}
    prot = {}
    for t in R.TIERS + ("COLD_NO_HISTORY",):
        k = f"tier_hf={t}" if t in R.TIERS else "cold=COLD_NO_HISTORY"
        dd = res[k]["delta_b_minus_a"]
        prot[k] = {"crps_c_ub": dd["crps_c"]["ci_game"][1], "crps_c_ok": bool(dd["crps_c"]["ci_game"][1] <= 0.02),
                   "ll_ub": dd["ll"]["ci_game"][1], "ll_ok": bool(dd["ll"]["ci_game"][1] <= 0.002)}
    for k in ("openers_tgi_le_2", "p0_gt_0.97"):
        lv = res[k]["levels"]
        prot[k] = {"bias_a": lv["a"]["bias_c"], "bias_b": lv["b"]["bias_c"], "ok": bool(abs(lv["b"]["bias_c"]) - abs(lv["a"]["bias_c"]) <= 0.10)}
    for s in ALLS:
        ub = o[s]["ci_game"][1]
        prot[f"stat={s}"] = {"ub": ub, "limit": 0.005 * res["overall"]["levels"]["a"][s], "ok": bool(ub <= 0.005 * res["overall"]["levels"]["a"][s])}
    res["protected"] = prot
    res["ACCEPT"] = bool(res["improve_rule"]["PASS"] and all(v.get("ok", True) and v.get("crps_c_ok", True) and v.get("ll_ok", True) for v in prot.values()))
    json.dump(res, open(RES / f"cmp_{season}_{arm_b}_vs_{arm_a}.json", "w"), indent=1)
    log("report", season, arm_b, arm_a, "improve", res["improve_rule"], "ACCEPT", res["ACCEPT"])


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "build":
        build()
    elif cmd == "sim":
        sim(sys.argv[2], sys.argv[3])
    elif cmd == "report":
        report(sys.argv[2], sys.argv[3], sys.argv[4])
