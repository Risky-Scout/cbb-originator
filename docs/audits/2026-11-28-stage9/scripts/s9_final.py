"""Stage 09 closure (PROTOCOL addendum_4): fit S9 components on TRAIN, ONE validation pass A0 vs S9_CORE vs S9_FINAL on the
Nov-Dec F2025 TRAIN pilot (2,155 games), apply the frozen selection rule, write the sealed parameter file of the winner.
    s9_final.py ROWS B2_PARQUET OOS_STORE PS2_QMAP STRUCT HOOKA_JSON HOOKB_JSON OUT_DIR
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.optimize import minimize
from scipy.special import ndtr, gammaln
from cbb_platform.prod import rotation_s9 as R
import s9_common as C

rows, b2_path, oos_path, qmap_path, struct_path, ha_path, hb_path, outdir = sys.argv[1:9]
SIMS, SEED, NQ, NBIN = 400, 20261129, 400, 30
PILOT = (pd.Timestamp("2024-11-01", tz="UTC"), pd.Timestamp("2025-01-01", tz="UTC"))
XCUT = pd.Timestamp("2025-01-01", tz="UTC")
LAMS_B2 = (1.0, 3.0, 10.0, 30.0, 100.0, 300.0)
SOFT_CAP_REG = 38.5
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)
struct = json.load(open(struct_path))
P_OT, E_DUR = np.asarray(struct["structure"]["env"]["overtime"]["p"]), float(struct["e_dur"])
ST = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV"]
COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"], "STOCKS": ["STL", "BLK"]}
BETA = np.array([struct["structure"]["glm"]["stats"][s]["coef"]["log_minutes_ratio"] for s in ST])
PHI = np.array([struct["conditional_dispersion"][s]["phi"] for s in ST])
KMAX, NFFT, GRID = 80, 256, np.arange(0, 60.5, 0.5)
qm = json.load(open(qmap_path))
EDG, PU, PQ = np.asarray(qm["edges"], float), np.asarray(qm["u"], float), [np.asarray(b["q"], float) for b in qm["bands"]]
SC = 40.0 / E_DUR
HA, HB = json.load(open(ha_path)), json.load(open(hb_path))
LAM_A, L2_B = float(HA["lambda"]), float(HB["l2"])
audit = {}


def band(mu):
    return np.clip(np.searchsorted(EDG, mu, side="right") - 1, 0, len(PQ) - 1)


def ps2_e(z, q):
    v = np.interp(ndtr(z), PU, q)
    v = np.where(z < -R.Z_KNOT, q[0] + (z + R.Z_KNOT), v)
    return np.where(z > R.Z_KNOT, q[-1] + (z - R.Z_KNOT), v)


# ============================================================================ data
d = pd.read_parquet(rows)
d = d[d["eligible"] & d["fold_id"].isin(["F2024", "F2025"])].copy()
d["tip"] = pd.to_datetime(d["tip"], utc=True)
ids = pd.read_parquet(oos_path, columns=["player_game_example_id", "fold_id", "game_id", "team_id", "player_id"])
b2 = pd.read_parquet(b2_path).merge(ids, on=["player_game_example_id", "fold_id"], how="left", validate="one_to_one")
keep = ["fold_id", "game_id", "team_id", "player_id", "rank_hf", "rkey", "p_hf", "mu_hf", "sigma_hf"] + [f"{s}_mu_hf" for s in ST]
d = d.merge(b2[keep], on=["fold_id", "game_id", "team_id", "player_id"], how="left", validate="one_to_one").reset_index(drop=True)
assert d["mu_hf"].notna().all()
d["role_tier"] = R.role_tier(d["rank_hf"])
d["key0"] = d["rkey"] == 0
d["month"] = d["tip"].dt.month
f24 = d[d["fold_id"] == "F2024"].copy()
f25 = d[(d["fold_id"] == "F2025") & d["p_hf"].notna()].copy()

# ============================================================================ B1 tables (F2024; identical to Step 2A)
f24p = f24[(f24["played"] == 1) & f24["y_min"].notna() & f24["ot"].notna()].copy()
f24p["res"] = (f24p["y_min"] * 40.0 / (40.0 + 5.0 * f24p["ot"]) - f24p["min_mu"] * SC) / (f24p["min_sigma"] * SC)
flo = f24p["min_mu"] <= 1.0 + 1e-9
EDGES = np.quantile(f24p.loc[~flo, "min_mu"].to_numpy() * SC, np.linspace(0, 1, NBIN + 1))[1:-1]
f24p["bin"] = R.b1_bin(f24p["min_mu"].to_numpy(), f24p["min_mu"].to_numpy() * SC, EDGES)
UQ = (np.arange(NQ) + 0.5) / NQ
QT = np.stack([np.quantile(f24p.loc[f24p["bin"] == k, "res"].to_numpy(), UQ) for k in range(NBIN + 1)])
FLOOR_T = float((f24p.loc[flo, "y_min"] * 40.0 / (40.0 + 5.0 * f24p.loc[flo, "ot"])).mean())


def b1_params(mu, sig):
    mu_reg = mu * SC
    bn = R.b1_bin(mu, mu_reg, EDGES)
    tgt = np.minimum(np.where(bn == 0, FLOOR_T, mu_reg), 39.999)
    return R.b1_solve(tgt, sig * SC, QT[bn]), sig * SC, bn


# ============================================================================ B2 unknown-role prior (wider grid, OOF)
nd = f24p[f24p["key0"] & f24p["month"].isin([11, 12])].copy()
prior = np.array([0.0, 1.0, 0.0, 0.0])


def Xu(df, mu):
    return np.column_stack([np.ones(len(df)), mu, (df["tgi"] == 0).to_numpy(float), (df["cold_start_class"] == "COLD_NO_HISTORY").to_numpy(float)])


def ridge(X, y, lam):
    return np.linalg.solve(X.T @ X + lam * np.eye(X.shape[1]), X.T @ y + lam * prior)


X2, y2 = Xu(nd, nd["mu_hf"].to_numpy()), nd["y_min"].to_numpy(float)
fold = pd.factorize(nd["game_id"])[0] % 5
cv = {lam: float(sum(((X2[fold == k] @ ridge(X2[fold != k], y2[fold != k], lam) - y2[fold == k]) ** 2).sum() for k in range(5)) / len(y2))
      for lam in LAMS_B2}
lamu = min(cv, key=cv.get)
cu = ridge(X2, y2, lamu)
bsu = np.array([ridge(X2[i], y2[i], lamu) for i in [np.random.default_rng(SEED + j).integers(0, len(y2), len(y2)) for j in range(200)]])
audit["B2_prior"] = {"n": int(len(y2)), "lambda_grid_cv_mse": {str(k): v for k, v in cv.items()}, "lambda": lamu,
                     "lambda_at_grid_edge": lamu in (LAMS_B2[0], LAMS_B2[-1]),
                     "coef[c0, c1 mu_hf, c2 opener, c3 cold_no_history]": cu.tolist(), "se_bootstrap": bsu.std(0).tolist(),
                     "mu_hf_range_of_fit_q05_q95": [float(nd["mu_hf"].quantile(.05)), float(nd["mu_hf"].quantile(.95))]}
log("B2 prior", lamu, np.round(cu, 3))


def mu_b2(df, coef):
    m = df["mu_hf"].to_numpy(float).copy()
    k = df["key0"].to_numpy()
    m[k] = R.unknown_role_mu(m[k], (df.loc[k, "tgi"] == 0).to_numpy(), (df.loc[k, "cold_start_class"] == "COLD_NO_HISTORY").to_numpy(), coef)
    return m


d["mu_core"] = mu_b2(d, cu)
# out-of-fold F2024 Nov-Dec prior predictions for the pooled COLD evaluation
f24["mu_core_oof"] = f24["mu_hf"].to_numpy(float)
nd_idx = {k: i for i, k in enumerate(zip(nd["game_id"], nd["team_id"], nd["player_id"]))}
gf = {g: i % 5 for i, g in enumerate(pd.unique(nd["game_id"]))}
coefs_oof = [ridge(X2[fold != k], y2[fold != k], lamu) for k in range(5)]
m24 = f24["key0"].to_numpy() & f24["month"].isin([11, 12]).to_numpy()
kf = np.array([gf.get(g, -1) for g in f24["game_id"]])
for k in range(5):
    sel = m24 & ((kf == k) | (kf == -1) & (k == 0))
    sub = f24[sel]
    c_ = coefs_oof[k] if k >= 0 else cu
    f24.loc[sel, "mu_core_oof"] = R.unknown_role_mu(sub["mu_hf"].to_numpy(), (sub["tgi"] == 0).to_numpy(),
                                                    (sub["cold_start_class"] == "COLD_NO_HISTORY").to_numpy(), c_)

# ============================================================================ Hook A clean (F2025; fixed lambda; cross-fit)
f25["p_base"] = f25["p_hf"]
f25["mu_core"] = d.loc[f25.index, "mu_core"]
yA = f25["played"].to_numpy(float)
late = (f25["tip"] >= XCUT).to_numpy()


def fitA(mask):
    X, st = R.designA(f25[mask])
    lam_eff = LAM_A * mask.sum() / 1e4
    b, H = R.ridge_logistic(X, yA[mask], 0.0, lam_eff)
    return b, H, st, lam_eff


bA, HA_, stA, leA = fitA(np.ones(len(f25), bool))
bAx, _, stAx, _ = fitA(late)
XAall, _ = R.designA(f25, stA)
f25["pA_clean"] = R.sigmoid(XAall @ bA)
XAx, _ = R.designA(f25, stAx)
f25["pA_cf"] = R.sigmoid(XAx @ bAx)
g25 = f25["game_id"].to_numpy(); ug, gi = np.unique(g25, return_inverse=True)
rng = np.random.default_rng(SEED)
bsA = np.array([R.ridge_logistic(XAall, yA, 0.0, leA, w=rng.multinomial(len(ug), np.full(len(ug), 1 / len(ug)))[gi].astype(float))[0]
                for _ in range(200)])
namesA = ["intercept", "logit_p_base"] + stA["cols"]
eigA = np.linalg.eigvalsh(HA_)
audit["hookA_clean"] = {"n": int(len(f25)), "lambda": LAM_A, "lambda_effective": leA, "coef": dict(zip(namesA, bA.tolist())),
                        "se_bootstrap_B200": dict(zip(namesA, bsA.std(0).tolist())), "condition_number": float(eigA.max() / eigA.min()),
                        "coef_hash_version": HA["coef"], "standardization": stA,
                        "crossfit": "fit on F2025 tips >= 2025-01-01 (n = %d), applied to the Nov-Dec pilot" % int(late.sum())}
log("Hook A clean fitted")

# ============================================================================ Hook B clean
lab = d[d["fold_id"] == "F2025"].groupby(["game_id", "team_id"])["starter"].sum().rename("n_start_all")


def hookB_fit(df, pa_col):
    tg = df.groupby(["game_id", "team_id"]).agg(n_elig=("player_id", "size"), n_start=("starter", "sum")).join(lab).reset_index()
    disp = np.select([tg["n_elig"] < 5, tg["n_start_all"] != 5, tg["n_start"] != 5],
                     ["INFEASIBLE_LT5_ELIGIBLE", "SOURCE_STARTERS_NOT_5", "LABELLED_STARTER_OUTSIDE_ELIGIBLE_SET"], "FIT")
    tg["disp"] = disp
    x = df.merge(tg.loc[tg["disp"] == "FIT", ["game_id", "team_id"]], on=["game_id", "team_id"])
    F = R.featB(x, x[pa_col])
    key = x["game_id"] + "|" + x["team_id"]
    Fd = F - F.groupby(key.to_numpy()).transform("mean")
    wsd = Fd.std()
    cols = [c for c in F.columns if wsd[c] > 1e-8]
    X, M, Y, _, _ = C.team_tensor(x, Fd[cols] / wsd[cols])
    nonfin = {"n": 0}

    def obj(beta):
        f, g = R.cl_negll(beta, X, M, Y, 5, L2_B)
        if not (np.isfinite(f) and np.isfinite(g).all()):
            nonfin["n"] += 1
            raise FloatingPointError("nonfinite objective")
        return f, g
    with np.errstate(divide="raise", invalid="raise", over="raise"):
        r = minimize(obj, np.zeros(X.shape[2]), jac=True, method="L-BFGS-B", options={"maxiter": 1000, "gtol": 1e-7, "ftol": 1e-13, "maxls": 40})
        fF, gF = obj(r.x)
        h = 1e-5
        Hs = np.array([(obj(r.x + h * e)[1] - obj(r.x - h * e)[1]) / (2 * h) for e in np.eye(len(r.x))])
    eig = np.linalg.eigvalsh(0.5 * (Hs + Hs.T))
    return {"coef": dict(zip(cols, r.x.tolist())), "within_team_sd": {c: float(wsd[c]) for c in cols},
            "dispositions": tg["disp"].value_counts().to_dict(), "success": bool(r.success), "nit": int(r.nit),
            "max_abs_gradient": float(np.abs(gF).max()), "condition_number": float(eig.max() / eig.min()),
            "nonfinite_trial_evaluations": nonfin["n"], "team_games": int(M.shape[0]), "_X": X, "_M": M, "_Y": Y, "_x": r.x}


hb_full = hookB_fit(f25, "pA_clean")
f25x = f25[late].copy()
f25x["pA_fit"] = f25x["pA_cf"]                        # Hook A of the cross-fit model, in-sample on its own fit period
hb_x = hookB_fit(f25x, "pA_fit")
bsB = []
gidT = np.arange(hb_full["_M"].shape[0])
rngB = np.random.default_rng(SEED + 1)
for _ in range(30):
    pick = rngB.integers(0, len(gidT), len(gidT))
    Xb, Mb, Yb = hb_full["_X"][pick], hb_full["_M"][pick], hb_full["_Y"][pick]
    rb = minimize(lambda b: R.cl_negll(b, Xb, Mb, Yb, 5, L2_B), hb_full["_x"], jac=True, method="L-BFGS-B",
                  options={"maxiter": 500, "gtol": 1e-6})
    bsB.append(rb.x)
bsB = np.array(bsB)
audit["hookB_clean"] = {k: v for k, v in hb_full.items() if not k.startswith("_")}
audit["hookB_clean"]["se_bootstrap_team_game_B30"] = dict(zip(hb_full["coef"].keys(), bsB.std(0).tolist()))
audit["hookB_clean"]["coef_hash_version"] = HB["coef"]
audit["hookB_crossfit"] = {k: v for k, v in hb_x.items() if not k.startswith("_")}
log("Hook B clean fitted", hb_full["success"], hb_full["nit"], f"{hb_full['max_abs_gradient']:.1e}")


def u_start(df, pa_col, hb):
    F = R.featB(df, df[pa_col])
    cols = list(hb["coef"])
    return F[cols].to_numpy() @ (np.array([hb["coef"][c] for c in cols]) / np.array([hb["within_team_sd"][c] for c in cols]))


# ============================================================================ status adapter (pre-cutoff non-PROTECTED)
obs = pd.DataFrame(columns=["status", "played", "p_model"])          # TRAIN seasons carry no availability feed
adapter = R.fit_status_adapter(obs)
adapter["data_inventory"] = {"pre_cutoff_non_PROTECTED_graded_observations": 0,
                             "note": "the only graded statuses on record are 2026-27 PROTECTED-window observations (GTD 25, "
                                     "QUESTIONABLE 2, ACTIVE 3, UNKNOWN 45), excluded by the owner's rule; prospective "
                                     "post-cutoff SHADOW observations will refit the adapter"}
audit["status_adapter"] = adapter

# ============================================================================ B4_shock fit (F2024)
f24["mu_core"] = f24["mu_core_oof"]
reg24 = f24[(f24["h_min_l3"].fillna(0) >= 20) & (f24["h_app_n"].fillna(0) >= 3)].copy()
reg24["bk"] = R.streak_bucket(reg24["h_miss_streak"].fillna(0))
reg24["res"] = reg24["y_min"] - reg24["mu_core"]
prate = reg24.groupby("bk")["played"].mean()
nb = reg24.groupby("bk").size()
rres = reg24[reg24["played"] == 1].groupby("bk")["res"].agg(["mean", "std", "size"])
ramp = {"1": float(rres.loc[1, "mean"] - rres.loc[0, "mean"]), "2_3": float(rres.loc[2, "mean"] - rres.loc[0, "mean"]),
        "4p": float(rres.loc[3, "mean"] - rres.loc[0, "mean"])}
ramp_se = {k: float(np.hypot(rres.loc[b, "std"] / np.sqrt(rres.loc[b, "size"]), rres.loc[0, "std"] / np.sqrt(rres.loc[0, "size"])))
           for k, b in (("1", 1), ("2_3", 2), ("4p", 3))}
S24 = R.shock_set(f24)
f24["bk"] = R.streak_bucket(f24["h_miss_streak"].fillna(0))
f24["tkey"] = f24["game_id"] + "|" + f24["team_id"]
rmp = np.array([0.0, ramp["1"], ramp["2_3"], ramp["4p"]])
mret24 = np.clip(f24["mu_core"].to_numpy() + rmp[f24["bk"].to_numpy()], 1, 45)
contrib = np.where(S24, f24["h_app_l5"].fillna(0) * f24["h_min_l3"].fillna(0) - prate.reindex(f24["bk"]).to_numpy() * mret24, 0.0)
f24["delta"] = pd.Series(contrib).groupby(f24["tkey"].to_numpy()).transform("sum").to_numpy()
f24["shock_team"] = pd.Series(S24).groupby(f24["tkey"].to_numpy()).transform("max").to_numpy()
tm8 = f24[f24["shock_team"] & ~S24 & (f24["played"] == 1)].copy()
tm8["head"] = np.maximum(40.0 - tm8["mu_core"], 0)
tm8["x"] = tm8["delta"] * tm8["head"] / tm8.groupby("tkey")["head"].transform("sum")
tm8["r"] = tm8["y_min"] - tm8["mu_core"]
kappa, kappa_se = {}, {}
for t in R.TIERS:
    z = tm8[tm8["role_tier"] == t]
    kappa[t] = float((z["x"] * z["r"]).sum() / (z["x"] ** 2).sum())
    gz, gzi = np.unique(z["game_id"], return_inverse=True)
    sxr = np.bincount(gzi, z["x"] * z["r"]); sxx = np.bincount(gzi, z["x"] ** 2)
    Wb = np.random.default_rng(SEED + 2).multinomial(len(gz), np.full(len(gz), 1 / len(gz)), size=500)
    kappa_se[t] = float(((Wb @ sxr) / (Wb @ sxx)).std())
audit["B4_shock"] = {"regulars_F2024": int(len(reg24)), "bucket_n": nb.astype(int).to_dict(), "play_rate_by_bucket": prate.to_dict(),
                     "ramp_vs_bucket0": ramp, "ramp_se": ramp_se, "kappa": kappa, "kappa_se_game_bootstrap_B500": kappa_se,
                     "teammate_rows_fit": tm8["role_tier"].value_counts().to_dict(),
                     "shock_team_games_F2024": int(f24.loc[f24["shock_team"], "tkey"].nunique()),
                     "mean_delta_F2024_shock_teams": float(f24.loc[f24["shock_team"]].groupby("tkey")["delta"].first().mean()),
                     "soft_cap_regulation": SOFT_CAP_REG}
log("B4 fit", kappa, ramp)

# ============================================================================ pilot
pil = f25[(f25["tip"] >= PILOT[0]) & (f25["tip"] < PILOT[1])].copy().reset_index(drop=True)
pil["pA"] = pil["pA_cf"]
pil["u_clean"] = u_start(pil, "pA_cf", hb_x)
tkey = (pil["game_id"] + "|" + pil["team_id"]).to_numpy()
# S9 participation per row (exact): pi from clean Hook B, q fill
pi_c = np.zeros(len(pil))
for k, ix in pd.Series(np.arange(len(pil))).groupby(tkey).indices.items():
    if len(ix) >= 5:
        pi_c[ix] = R.inclusion_probs(pil["u_clean"].to_numpy()[ix][None], np.ones((1, len(ix)), bool))[0]
pil["pi_clean"] = pi_c
q_c = np.clip((pil["pA"] - pi_c) / np.where(pi_c < 1, 1 - pi_c, 1), 0, 1)
pil["p_core"] = pi_c + (1 - pi_c) * q_c
mu_fin, delta = R.shock_adjust(pil["mu_core"].to_numpy(), pil["p_core"].to_numpy(), pil, tkey, ramp, kappa,
                               pil["role_tier"].to_numpy(), SOFT_CAP_REG / SC)
pil["mu_final"], pil["delta"] = mu_fin, delta
pil["S"] = R.shock_set(pil)
pil["shock_team"] = pd.Series(pil["S"].to_numpy()).groupby(tkey).transform("max").to_numpy()
assert np.array_equal(pil.loc[~pil["shock_team"], "mu_final"].to_numpy(), pil.loc[~pil["shock_team"], "mu_core"].to_numpy())
mC, sC, bC = b1_params(pil["mu_core"].to_numpy(), pil["sigma_hf"].to_numpy())
mF, sF, bF = b1_params(pil["mu_final"].to_numpy(), pil["sigma_hf"].to_numpy())
audit["pilot"] = {"games": int(pil["game_id"].nunique()), "rows": int(len(pil)), "played": int(pil["played"].sum()),
                  "shock_team_games": int(pd.unique(tkey[pil["shock_team"].to_numpy()]).size), "team_games": int(pd.unique(tkey).size),
                  "B1_infeasible_core": int(np.isnan(mC).sum()), "B1_infeasible_final": int(np.isnan(mF).sum()),
                  "rare_rows_0_lt_p_lt_0.025_core": int(((pil["p_core"] > 0) & (pil["p_core"] < 0.025)).sum()),
                  "mean_abs_mu_shift_shock_teams": float(np.abs(mu_fin - pil["mu_core"])[pil["shock_team"]].mean()),
                  "invariant_S_empty_teams_identical": True}
log("pilot prepared", audit["pilot"])


def nb_pmf(lam, phi):
    k = np.arange(KMAX + 1)
    lam = np.maximum(lam, 1e-9)[..., None]
    if phi <= 0:
        lp = k * np.log(lam) - lam - gammaln(k + 1)
    else:
        r = 1 / phi
        lp = gammaln(k + r) - gammaln(r) - gammaln(k + 1) + r * np.log(r / (r + lam)) + k * np.log(lam / (r + lam))
    return np.exp(lp)


def crps_pmf(P, y):
    F = np.cumsum(P, -1)
    k = np.arange(P.shape[-1])
    return ((F - (k[None] >= y[:, None])) ** 2).sum(-1)


def stat_block(M, mu, anchor, yst):
    """Conditional-on-play stat laws from the minutes draws (activity-independent laws -> exact, all rows defined)."""
    n = M.shape[1]
    idx = np.clip(np.round(M / 0.5).astype(int), 0, len(GRID) - 1)
    W = np.zeros((n, len(GRID)))
    for j in range(n):
        W[j] = np.bincount(idx[:, j], minlength=len(GRID))
    W /= W.sum(1, keepdims=True)
    used = W.sum(0) > 0
    g, Wu = GRID[used], W[:, used]
    ratio = np.maximum(g, 1.0)[None, :] / anchor[:, None]
    pm = {s: nb_pmf(mu[:, si, None] * ratio ** BETA[si], PHI[si]) for si, s in enumerate(ST)}
    out = {s: crps_pmf(np.einsum("ng,ngk->nk", Wu, pm[s]), yst[s]) for s in ST}
    fft = {s: np.fft.rfft(pm[s], NFFT, axis=-1) for s in ST}
    for c, parts in COMBOS.items():
        f = fft[parts[0]]
        for p_ in parts[1:]:
            f = f * fft[p_]
        out[c] = crps_pmf(np.einsum("ng,ngk->nk", Wu, np.clip(np.fft.irfft(f, NFFT, axis=-1), 0, None)), yst[c])
    return out


recs = []
for gid, gp in pil.groupby("game_id", sort=True):
    loc = gp.index.to_numpy(); n = len(loc)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
    dur = R.duration(rng.random(SIMS), P_OT)
    Z = rng.standard_normal((SIMS, n)); Up = rng.random((SIMS, n)); Us = rng.random((SIMS, n))
    U = ndtr(Z)
    E = np.empty_like(Z)
    b0 = band(gp["min_mu"].to_numpy())
    for k in np.unique(b0):
        E[:, b0 == k] = ps2_e(Z[:, b0 == k], PQ[k])
    MA0 = np.clip(gp["min_mu"].to_numpy() + gp["min_sigma"].to_numpy() * E, 0, 60) * (dur / E_DUR)[:, None]
    E2 = np.empty_like(Z)
    b2_ = band(gp["mu_core"].to_numpy())
    for k in np.unique(b2_):
        E2[:, b2_ == k] = ps2_e(Z[:, b2_ == k], PQ[k])
    fbC = np.clip(gp["mu_core"].to_numpy() + gp["sigma_hf"].to_numpy() * E2, 0, 60) * (dur / E_DUR)[:, None]
    MC = R.b1_draw(np.nan_to_num(mC[loc]), sC[loc], QT[bC[loc]], U, dur)
    MC = np.where(np.isfinite(mC[loc])[None], MC, fbC)
    MF = R.b1_draw(np.nan_to_num(mF[loc]), sF[loc], QT[bF[loc]], U, dur)
    MF = np.where(np.isfinite(mF[loc])[None], MF, fbC)
    team = gp["team_id"].to_numpy()
    act0 = Up < gp["p_play"].to_numpy()
    start = np.zeros((SIMS, n), bool)
    for t in np.unique(team):
        c = team == t
        if c.sum() >= 5:
            start[:, c] = R.cl_sample(gp.loc[c, "u_clean"].to_numpy(), np.ones(c.sum(), bool), Us[:, c])
    qq = np.clip((gp["pA"].to_numpy() - gp["pi_clean"].to_numpy()) / np.where(gp["pi_clean"] < 1, 1 - gp["pi_clean"], 1), 0, 1)
    actS = start | (~start & (Up < qq))
    yv = gp["y_min"].where(gp["played"] > 0, 0).fillna(0).to_numpy()
    pl = gp["played"].to_numpy() > 0
    yst = {s: gp[f"y_{s}"].fillna(0).to_numpy().astype(int) for s in ST}
    for c_, parts in COMBOS.items():
        yst[c_] = sum(yst[p_] for p_ in parts)
    out = gp[["game_id", "team_id", "player_id", "role_tier", "role_diagnostic", "cold_start_class", "tgi", "played", "starter",
              "p_play", "p_core", "pi_clean", "rank_hf", "role_l5_minutes_rank", "S", "shock_team", "delta", "min_mu", "mu_core",
              "mu_final"]].copy()
    out["y"] = yv
    cols = {}
    mus0 = np.column_stack([gp[f"{s}_mu"].to_numpy() for s in ST]); musH = np.column_stack([gp[f"{s}_mu_hf"].to_numpy() for s in ST])
    for name, M, act, p, mus, anc in (("A0", MA0, act0, gp["p_play"].to_numpy(), mus0, gp["min_mu"].to_numpy()),
                                      ("CORE", MC, actS, gp["p_core"].to_numpy(), musH, gp["mu_hf"].to_numpy()),
                                      ("FINAL", MF, actS, gp["p_core"].to_numpy(), musH, gp["mu_hf"].to_numpy())):
        X = act * M
        Ms = np.sort(M, 0); Xs = np.sort(X, 0); k = np.arange(1, SIMS + 1)[:, None]
        cols[f"{name}_Ecm"], cols[f"{name}_Vcm"] = M.mean(0), M.var(0)
        cols[f"{name}_crps_c"] = np.where(pl, np.abs(M - yv[None]).mean(0) - (Ms * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2, np.nan)
        cols[f"{name}_crps_u"] = np.abs(X - yv[None]).mean(0) - (Xs * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2
        cols[f"{name}_P0c"], cols[f"{name}_P02c"] = (M <= 0).mean(0), ((M > 0) & (M <= 2)).mean(0)
        cols[f"{name}_q10"], cols[f"{name}_q90"] = Ms[int(0.1 * SIMS)], Ms[int(0.9 * SIMS) - 1]
        pc = np.clip(p, 1e-12, 1 - 1e-12)
        cols[f"{name}_ll"] = -(pl * np.log(pc) + (~pl) * np.log1p(-pc))
        cols[f"{name}_brier"] = (p - pl) ** 2
        sb = stat_block(M, mus, anc, yst)
        for s, v in sb.items():
            cols[f"{name}_{s}"] = np.where(pl, v, np.nan)
    recs.append(pd.concat([out, pd.DataFrame(cols, index=out.index)], axis=1))
e = pd.concat(recs, ignore_index=True)
log("pilot simulated", len(e))

# ============================================================================ analysis + frozen selection rule
gcode, gi = np.unique(e["game_id"], return_inverse=True)
G = len(gcode)
Wb = np.random.default_rng(SEED).multinomial(G, np.full(G, 1 / G), size=1000).astype(float)


def boot(v, m):
    v = np.asarray(v, float); m = np.asarray(m, bool) & np.isfinite(v)
    s = np.bincount(gi[m], weights=v[m], minlength=G); n = np.bincount(gi[m], minlength=G).astype(float)
    if n.sum() == 0:
        return None
    b = (Wb @ s) / np.maximum(Wb @ n, 1e-12)
    return [float(s.sum() / n.sum()), float(np.quantile(b, .025)), float(np.quantile(b, .975)), int(n.sum())]


pl = (e["played"] > 0).to_numpy()
ALLS = ST + list(COMBOS)
METR = ["ll", "brier", "crps_u", "crps_c"] + ALLS


def summarize(mask, tag):
    out = {"levels": {}, "paired": {}}
    for a in ("A0", "CORE", "FINAL"):
        mp = mask & pl
        res2 = ((e["y"] - e[f"{a}_Ecm"]) ** 2)[mp].mean()
        out["levels"][a] = {"logloss": float(e.loc[mask, f"{a}_ll"].mean()), "brier": float(e.loc[mask, f"{a}_brier"].mean()),
                            "crps_u": float(e.loc[mask, f"{a}_crps_u"].mean()), "crps_c": float(e.loc[mp, f"{a}_crps_c"].mean()),
                            "bias_c": float((e[f"{a}_Ecm"] - e["y"])[mp].mean()), "mae_c": float(np.abs(e[f"{a}_Ecm"] - e["y"])[mp].mean()),
                            "var_ratio": float(e.loc[mp, f"{a}_Vcm"].mean() / res2),
                            "P0_forecast": float(e.loc[mp, f"{a}_P0c"].mean()), "P02_forecast": float(e.loc[mp, f"{a}_P02c"].mean()),
                            "cov_q10": float((e["y"] <= e[f"{a}_q10"])[mp].mean()), "cov_q90": float((e["y"] <= e[f"{a}_q90"])[mp].mean()),
                            "undefined_conditional_laws": int(e.loc[mp, f"{a}_crps_c"].isna().sum()),
                            **{s: float(e.loc[mp, f"{a}_{s}"].mean()) for s in ALLS}}
        out["levels"][a]["realized"] = {"P0": float((e["y"] == 0)[mp].mean()), "P02": float(((e["y"] > 0) & (e["y"] <= 2))[mp].mean())}
    for a, b in (("CORE", "A0"), ("FINAL", "A0"), ("FINAL", "CORE")):
        pr = {}
        for mtr in METR:
            mm = mask if mtr in ("ll", "brier", "crps_u") else mask & pl
            pr[mtr] = boot(e[f"{a}_{mtr}"] - e[f"{b}_{mtr}"], mm)
        pr["bias_c_change"] = boot(e[f"{a}_Ecm"] - e[f"{b}_Ecm"], mask & pl)
        out["paired"][f"{a}-{b}"] = pr
    return out


res = {"overall": summarize(np.ones(len(e), bool), "ALL")}
tm_mask = (e["shock_team"] & ~e["S"]).to_numpy()
res["shock_subset_teammates"] = summarize(tm_mask, "TEAMMATES")
res["shock_subset_shock_players"] = summarize(e["S"].to_numpy(), "SHOCK_PLAYERS")
for t in R.TIERS:
    res[f"tier={t}"] = summarize((e["role_tier"] == t).to_numpy(), t)
res["cold_no_history_pilot"] = summarize((e["cold_start_class"] == "COLD_NO_HISTORY").to_numpy(), "COLD")
# starters: top-5 accuracy on teams with 5 realized starters
st_rows = []
for k, gp in e.groupby(["game_id", "team_id"]):
    if gp["starter"].sum() != 5 or len(gp) < 5:
        continue
    real = set(gp.loc[gp["starter"] == 1, "player_id"])
    a0 = set(gp.nsmallest(5, "role_l5_minutes_rank")["player_id"])
    cl = set(gp.nlargest(5, "pi_clean")["player_id"])
    st_rows.append((len(real & a0), len(real & cl)))
st_rows = np.array(st_rows)
res["starters"] = {"team_games": int(len(st_rows)), "A0_rank_top5_exact": float((st_rows[:, 0] == 5).mean()),
                   "A0_rank_top5_overlap": float(st_rows[:, 0].mean()), "S9_hookB_clean_top5_exact": float((st_rows[:, 1] == 5).mean()),
                   "S9_hookB_clean_top5_overlap": float(st_rows[:, 1].mean()),
                   "S9_pi_brier": float(((e["pi_clean"] - e["starter"]) ** 2).mean())}
# pooled COLD_NO_HISTORY conditional minutes: F2024 Nov-Dec (OOF prior) + pilot
cold24 = f24[(f24["cold_start_class"] == "COLD_NO_HISTORY") & (f24["played"] == 1) & f24["month"].isin([11, 12]) & f24["ot"].notna()].reset_index(drop=True)
rngc = np.random.default_rng(SEED + 3)
Zc = rngc.standard_normal((SIMS, len(cold24))); durc = R.duration(rngc.random(SIMS), P_OT)
Ec = np.empty_like(Zc); bc = band(cold24["min_mu"].to_numpy())
for k in np.unique(bc):
    Ec[:, bc == k] = ps2_e(Zc[:, bc == k], PQ[k])
MA = np.clip(cold24["min_mu"].to_numpy() + cold24["min_sigma"].to_numpy() * Ec, 0, 60) * (durc / E_DUR)[:, None]
mc_, sc_, bc_ = b1_params(cold24["mu_core_oof"].to_numpy(), cold24["sigma_hf"].to_numpy())
MCc = R.b1_draw(np.nan_to_num(mc_), sc_, QT[bc_], ndtr(Zc), durc)
yc = cold24["y_min"].to_numpy()


def crps_draws(M, y):
    Ms = np.sort(M, 0); k = np.arange(1, SIMS + 1)[:, None]
    return np.abs(M - y[None]).mean(0) - (Ms * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2


dc24 = crps_draws(MCc, yc) - crps_draws(MA, yc)
dpl = (e["CORE_crps_c"] - e["A0_crps_c"])[(e["cold_start_class"] == "COLD_NO_HISTORY") & pl].to_numpy()
pool = np.r_[dc24, dpl]
gpool = np.r_[pd.factorize(cold24["game_id"])[0], 10 ** 6 + pd.factorize(e.loc[(e["cold_start_class"] == "COLD_NO_HISTORY") & pl, "game_id"])[0]]
ugp, gpi = np.unique(gpool, return_inverse=True)
sp, npp = np.bincount(gpi, pool), np.bincount(gpi).astype(float)
Wp = np.random.default_rng(SEED + 4).multinomial(len(ugp), np.full(len(ugp), 1 / len(ugp)), size=1000)
bp = (Wp @ sp) / (Wp @ npp)
res["cold_no_history_pooled_opener_pool"] = {"n_played": int(len(pool)), "n_F2024_oof": int(len(dc24)), "n_pilot": int(len(dpl)),
    "CORE_minus_A0_conditional_crps": [float(pool.mean()), float(np.quantile(bp, .025)), float(np.quantile(bp, .975))],
    "upper_bound_le_0.02": bool(np.quantile(bp, .975) <= 0.02)}
# frozen selection rule (addendum_4)
pFC = res["overall"]["paired"]["FINAL-CORE"]; tFC = res["shock_subset_teammates"]["paired"]["FINAL-CORE"]
rule = {"teammate_crps_c_FINAL_minus_CORE": tFC["crps_c"][0], "overall_crps_c_FINAL_minus_CORE": pFC["crps_c"][0],
        "overall_crps_u_FINAL_minus_CORE": pFC["crps_u"][0]}
rule["SEAL"] = "S9_FINAL" if (rule["teammate_crps_c_FINAL_minus_CORE"] <= 0 and rule["overall_crps_c_FINAL_minus_CORE"] <= 0.001
                              and rule["overall_crps_u_FINAL_minus_CORE"] <= 0.001) else "S9_CORE"
res["selection"] = rule
audit["validation"] = res
log("SELECTION", rule)

# ============================================================================ sealed parameters of the winner
prm = {"id": R.ID, "candidate": rule["SEAL"], "protocol": "CBB-S09-ROTATION-PROTOCOL-1 addendum_4",
       "train": {"hookA_hookB": "F2025 (all games)", "B1_B2_B4": "F2024"},
       "hookA": {"coef": audit["hookA_clean"]["coef"], "standardization": stA, "lambda": LAM_A},
       "hookB": {"coef": hb_full["coef"], "within_team_sd": hb_full["within_team_sd"], "l2": L2_B},
       "B1": {"edges_mu_reg": EDGES.tolist(), "q": QT.tolist(), "floor_target_reg": FLOOR_T, "nq": NQ, "e_dur": E_DUR,
              "p_ot": P_OT.tolist()},
       "B2": {"unknown_role_coef": cu.tolist(), "lambda": lamu},
       "status_adapter": {k: v for k, v in adapter.items() if k != "data_inventory"}}
if rule["SEAL"] == "S9_FINAL":
    prm["B4_shock"] = {"kappa": kappa, "ramp": ramp, "soft_cap_regulation": SOFT_CAP_REG, "regular_min_l3": 20.0, "regular_apps": 3}
json.dump(prm, open(f"{outdir}/rotation_s9_params.json", "w"), indent=1, sort_keys=True)
e.to_parquet(f"{outdir}/final_rows.parquet", index=False)
json.dump(audit, open(f"{outdir}/final_audit.json", "w"), indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x))
log("written")
