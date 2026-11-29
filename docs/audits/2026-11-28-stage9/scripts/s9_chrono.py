"""Stage 09 addendum_5: ONE chronological check of the FROZEN S9_CORE (sealed params, shadow_score, no refit) vs A0 on
F2026, plus structural invariants measured on the evaluation draws.
    s9_chrono.py ROWS B2_2026 OOS_STORE PS2_QMAP STRUCT OUT_DIR
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.special import ndtr, gammaln
from cbb_platform.prod import rotation_s9 as R

rows, b2_path, oos_path, qmap_path, struct_path, outdir = sys.argv[1:7]
SIMS, SEED = 400, 20261129
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)
prm = R.params()                                                    # sha256-verified
assert prm["candidate"] == "S9_CORE"
struct = json.load(open(struct_path))
P_OT, E_DUR = np.asarray(struct["structure"]["env"]["overtime"]["p"]), float(struct["e_dur"])
assert abs(E_DUR - prm["B1"]["e_dur"]) < 1e-12 and np.allclose(P_OT, prm["B1"]["p_ot"])
ST = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV"]
COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"], "STOCKS": ["STL", "BLK"]}
BETA = np.array([struct["structure"]["glm"]["stats"][s]["coef"]["log_minutes_ratio"] for s in ST])
PHI = np.array([struct["conditional_dispersion"][s]["phi"] for s in ST])
KMAX, NFFT, GRID = 80, 256, np.arange(0, 60.5, 0.5)
qm = json.load(open(qmap_path))
EDG, PU, PQ = np.asarray(qm["edges"], float), np.asarray(qm["u"], float), [np.asarray(b["q"], float) for b in qm["bands"]]
QT = np.asarray(prm["B1"]["q"])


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


# ---------------------------------------------------------------------------- data + frozen scorer
d = pd.read_parquet(rows)
d = d[d["eligible"] & (d["fold_id"] == "F2026") & d["p_play"].notna()].copy()
ids = pd.read_parquet(oos_path, columns=["player_game_example_id", "fold_id", "game_id", "team_id", "player_id"])
b2 = pd.read_parquet(b2_path).merge(ids, on=["player_game_example_id", "fold_id"], how="left", validate="one_to_one")
d = d.merge(b2[["fold_id", "game_id", "team_id", "player_id", "rank_hf", "rkey", "p_hf", "mu_hf", "sigma_hf"] + [f"{s}_mu_hf" for s in ST]],
            on=["fold_id", "game_id", "team_id", "player_id"], how="left", validate="one_to_one").reset_index(drop=True)
assert d["mu_hf"].notna().all() and d["p_hf"].notna().all()
inp = d.rename(columns={"p_hf": "p_base", "rank_hf": "role_rank_hf"})
sc = R.shadow_score(inp)
d = pd.concat([d, sc.drop(columns=["game_id", "team_id", "player_id"]).add_prefix("S_")], axis=1)
log(f"scored {len(d)} rows, {d['game_id'].nunique()} games; dispositions {d['S_s9_disposition'].value_counts().to_dict()}")
inv = {"population": {"rows": int(len(d)), "games": int(d["game_id"].nunique()), "played": int(d["played"].sum())},
       "scorer_dispositions": d["S_s9_disposition"].value_counts().to_dict(),
       "b1_location_nan": int(d["S_b1_location"].isna().sum())}

# identity permutation on the actual population (300 games)
rng0 = np.random.default_rng(SEED)
gs = rng0.choice(d["game_id"].unique(), 300, replace=False)
sub = inp[d["game_id"].isin(gs)].copy()
ref = R.shadow_score(sub)
perm = rng0.permutation(len(sub))
sub2 = sub.iloc[perm].copy()
sub2["player_id"] = [f"X{rng0.integers(10**12):012d}" for _ in range(len(sub2))]
o2 = R.shadow_score(sub2).set_index(sub2.index).loc[sub.index]
inv["identity_permutation_real_population"] = {"rows": int(len(sub)), "games": 300,
    "max_abs_diff": {c: float(np.nanmax(np.abs(o2[c].to_numpy(float) - ref.set_index(sub.index)[c].to_numpy(float))))
                     for c in ("p_play_A", "p_start", "p_play", "mu_minutes", "b1_location", "u_start")}}

# ---------------------------------------------------------------------------- simulation
recs, teams = [], []
q_distort = []
for gid, gp in d.groupby("game_id", sort=True):
    gp = gp.reset_index(drop=True)
    n = len(gp)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
    dur = R.duration(rng.random(SIMS), P_OT)                    # one OT state per game, both teams
    Z = rng.standard_normal((SIMS, n)); Up = rng.random((SIMS, n)); Us = rng.random((SIMS, n))
    U = ndtr(Z)
    E = np.empty_like(Z); b0 = band(gp["min_mu"].to_numpy())
    for k in np.unique(b0):
        E[:, b0 == k] = ps2_e(Z[:, b0 == k], PQ[k])
    MA0 = np.clip(gp["min_mu"].to_numpy() + gp["min_sigma"].to_numpy() * E, 0, 60) * (dur / E_DUR)[:, None]
    MC = R.b1_draw(gp["S_b1_location"].to_numpy(), gp["S_b1_scale"].to_numpy(), QT[gp["S_b1_bin"].to_numpy()], U, dur)
    team = gp["team_id"].to_numpy()
    act0 = Up < gp["p_play"].to_numpy()
    pi = gp["S_p_start"].to_numpy(); pA = gp["S_p_play_A"].to_numpy()
    start = np.zeros((SIMS, n), bool)
    for t in np.unique(team):
        c = team == t
        if (gp.loc[c, "S_s9_disposition"] == "FIT").all() and c.sum() >= 5:
            start[:, c] = R.cl_sample(gp.loc[c, "S_u_start"].to_numpy(), np.ones(c.sum(), bool), Us[:, c])
    q = np.clip((pA - pi) / np.where(pi < 1, 1 - pi, 1), 0, 1)
    actC = start | (~start & (Up < q))
    yv = gp["y_min"].where(gp["played"] > 0, 0).fillna(0).to_numpy(); pl = gp["played"].to_numpy() > 0
    yst = {s: gp[f"y_{s}"].fillna(0).to_numpy().astype(int) for s in ST}
    for c_, parts in COMBOS.items():
        yst[c_] = sum(yst[p_] for p_ in parts)
    out = gp[["game_id", "team_id", "player_id", "role_diagnostic", "cold_start_class", "tgi", "played", "starter",
              "role_l5_minutes_rank", "p_play", "S_p_play", "S_p_start", "S_p_play_A", "min_mu", "S_mu_minutes"]].copy()
    out["role_tier_hf"] = R.role_tier(gp["rank_hf"])
    out["y"] = yv
    # structural invariants on the draws
    out["act_freq_C"] = actC.mean(0)
    out["start_implies_active"] = (~start | actC).all(0)
    out["uncond_mean_C"] = (actC * MC).mean(0)
    out["mix_mean_C"] = gp["S_p_play"].to_numpy() * MC.mean(0)
    out["maxM_over_D"] = (MC / dur[:, None]).max(0)
    out["minM"] = MC.min(0)
    cols = {}
    for name, M, act, p, mus, anc in (("A0", MA0, act0, gp["p_play"].to_numpy(), np.column_stack([gp[f"{s}_mu"] for s in ST]), gp["min_mu"].to_numpy()),
                                      ("CORE", MC, actC, gp["S_p_play"].to_numpy(), np.column_stack([gp[f"{s}_mu_hf"] for s in ST]), gp["mu_hf"].to_numpy())):
        X = act * M
        Ms, Xs = np.sort(M, 0), np.sort(X, 0); k = np.arange(1, SIMS + 1)[:, None]
        cols[f"{name}_Ecm"], cols[f"{name}_Vcm"] = M.mean(0), M.var(0)
        cols[f"{name}_crps_c"] = np.where(pl, np.abs(M - yv[None]).mean(0) - (Ms * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2, np.nan)
        cols[f"{name}_crps_u"] = np.abs(X - yv[None]).mean(0) - (Xs * (2 * k - SIMS - 1)).sum(0) / SIMS ** 2
        cols[f"{name}_P0c"] = (M <= 0).mean(0)
        pc = np.clip(p, 1e-12, 1 - 1e-12)
        cols[f"{name}_ll"] = -(pl * np.log(pc) + (~pl) * np.log1p(-pc)); cols[f"{name}_brier"] = (p - pl) ** 2
        for s, v in stat_block(M, mus, anc, yst).items():
            cols[f"{name}_{s}"] = np.where(pl, v, np.nan)
    recs.append(pd.concat([out, pd.DataFrame(cols, index=out.index)], axis=1))
    for t in np.unique(team):
        c = team == t
        ok = (gp.loc[c, "S_s9_disposition"] == "FIT").all() and c.sum() >= 5
        regsum = (actC[:, c] * MC[:, c] * (40.0 / dur)[:, None]).sum(1)
        teams.append({"game_id": gid, "team_id": t, "fit": bool(ok), "starters_eq5_all_sims": bool((start[:, c].sum(1) == 5).all()) if ok else None,
                      "reg_sum_mean": float(regsum.mean()), "reg_sum_sd": float(regsum.std()),
                      "share_within1_of_200": float((np.abs(regsum - 200) <= 1).mean()),
                      "share_within10_of_200": float((np.abs(regsum - 200) <= 10).mean()),
                      "team_total_mean": float((actC[:, c] * MC[:, c]).sum(1).mean()), "team_5D_mean": float((5 * dur).mean()),
                      "realized": float(yv[c].sum()), "ot": gp["ot"].iat[0]})
e = pd.concat(recs, ignore_index=True); tm = pd.DataFrame(teams)
log("simulated")

# ---------------------------------------------------------------------------- metrics
gcode, gi = np.unique(e["game_id"], return_inverse=True); G = len(gcode)
Wb = np.random.default_rng(SEED).multinomial(G, np.full(G, 1 / G), size=1000).astype(float)


def boot(v, m):
    v = np.asarray(v, float); m = np.asarray(m, bool) & np.isfinite(v)
    s = np.bincount(gi[m], weights=v[m], minlength=G); n = np.bincount(gi[m], minlength=G).astype(float)
    b = (Wb @ s) / np.maximum(Wb @ n, 1e-12)
    return [float(s.sum() / n.sum()), float(np.quantile(b, .025)), float(np.quantile(b, .975)), int(n.sum())]


pl = (e["played"] > 0).to_numpy()
ALLS = ST + list(COMBOS)


def summ(mask):
    r = {"levels": {}, "CORE-A0": {}}
    for a in ("A0", "CORE"):
        mp = mask & pl
        r["levels"][a] = {"logloss": float(e.loc[mask, f"{a}_ll"].mean()), "brier": float(e.loc[mask, f"{a}_brier"].mean()),
                          "crps_u": float(e.loc[mask, f"{a}_crps_u"].mean()), "crps_c": float(e.loc[mp, f"{a}_crps_c"].mean()),
                          "bias_c": float((e[f"{a}_Ecm"] - e["y"])[mp].mean()),
                          "var_ratio": float(e.loc[mp, f"{a}_Vcm"].mean() / ((e["y"] - e[f"{a}_Ecm"]) ** 2)[mp].mean()),
                          "P0_forecast": float(e.loc[mp, f"{a}_P0c"].mean()),
                          "undefined_conditional_laws": int(e.loc[mp, f"{a}_crps_c"].isna().sum()), **{s: float(e.loc[mp, f"{a}_{s}"].mean()) for s in ALLS}}
    r["realized_P0_given_played"] = float((e["y"] == 0)[mask & pl].mean())
    for mtr in ["ll", "brier", "crps_u", "crps_c"] + ALLS:
        r["CORE-A0"][mtr] = boot(e[f"CORE_{mtr}"] - e[f"A0_{mtr}"], mask if mtr in ("ll", "brier", "crps_u") else mask & pl)
    return r


res = {"overall": summ(np.ones(len(e), bool))}
for t in R.TIERS:
    res[f"tier_hf={t}"] = summ((e["role_tier_hf"] == t).to_numpy())
res["cold_no_history"] = summ((e["cold_start_class"] == "COLD_NO_HISTORY").to_numpy())
res["openers_tgi_le_2"] = summ((e["tgi"] <= 2).to_numpy())
st = []
for k, gp in e.groupby(["game_id", "team_id"]):
    if gp["starter"].sum() == 5 and len(gp) >= 5:
        real = set(gp.loc[gp["starter"] == 1, "player_id"])
        st.append((len(real & set(gp.nsmallest(5, "role_l5_minutes_rank")["player_id"])), len(real & set(gp.nlargest(5, "S_p_start")["player_id"]))))
st = np.array(st)
res["starters"] = {"team_games": int(len(st)), "A0_rank_top5_exact": float((st[:, 0] == 5).mean()), "A0_overlap": float(st[:, 0].mean()),
                   "CORE_top5_exact": float((st[:, 1] == 5).mean()), "CORE_overlap": float(st[:, 1].mean())}
o = res["overall"]["CORE-A0"]
res["supports_if_rule"] = {"crps_c_ub": o["crps_c"][2], "crps_u_ub": o["crps_u"][2], "ll_ub": o["ll"][2],
                           "SUPPORTS": bool(o["crps_c"][2] < 0 and o["crps_u"][2] < 0 and o["ll"][2] < 0)}
# structural invariants (evaluation draws)
z = (e["act_freq_C"] - e["S_p_play"]) / np.sqrt(np.maximum(e["S_p_play"] * (1 - e["S_p_play"]), 1e-12) / SIMS)
fit = tm[tm["fit"]]
reg = tm[(tm["ot"] == 0)]
inv.update({
    "exactly_5_starters": {"fit_team_games": int(len(fit)), "all_sims_exactly_5": int(fit["starters_eq5_all_sims"].sum()),
                           "non_fit_team_games": int((~tm["fit"]).sum()), "start_implies_active_all_rows": bool(e["start_implies_active"].all())},
    "individual_bounds": {"min_M": float(e["minM"].min()), "max_M_over_D": float(e["maxM_over_D"].max())},
    "shared_OT": "one duration draw per game feeds both teams (construction, R.duration per game)",
    "joint_regulation_conservation": {"team_games": int(len(tm)), "mean_reg_equivalent_team_sum": float(tm["reg_sum_mean"].mean()),
        "mean_within_draw_sd": float(tm["reg_sum_sd"].mean()), "share_draws_within_1_of_200": float(tm["share_within1_of_200"].mean()),
        "share_draws_within_10_of_200": float(tm["share_within10_of_200"].mean()),
        "realized_regulation_candidate_sum_mean": float(reg["realized"].mean()),
        "verdict": "NOT ENFORCED: S9_CORE draws players' minutes independently; no joint allocation"},
    "unmodeled_player_minutes": "NOT REPRESENTED (no reservoir in S9_CORE); out-of-set minutes measured in Step 2A only",
    "positive_minutes_given_participation": {"forecast_P0_given_play": res["overall"]["levels"]["CORE"]["P0_forecast"],
        "realized_P0_given_played": res["overall"]["realized_P0_given_played"],
        "semantics": "PLAYED label includes recorded-0 appearances; B1 reproduces the empirical rate, it does not force 0"},
    "mixture_consistency": {"activity_frequency_vs_p_play_abs_z_max": float(np.abs(z).max()), "share_abs_z_gt_3.5": float((np.abs(z) > 3.5).mean()),
        "uncond_mean_vs_p_times_cond_mean_mean_abs": float(np.abs(e["uncond_mean_C"] - e["mix_mean_C"]).mean()),
        "q_fill_distortion_rows_pi_gt_pA": int((e["S_p_start"] > e["S_p_play_A"] + 1e-12).sum()),
        "q_fill_mean_abs_p_play_minus_pA": float(np.abs(e["S_p_play"] - e["S_p_play_A"]).mean())},
    "twin_pass": {"rows_0_lt_p_lt_0.025": int(((e["S_p_play"] > 0) & (e["S_p_play"] < 0.025)).sum()),
                  "invoked": False, "reason": "S9_CORE conditional minutes / stat laws do not depend on teammates' activity, so the "
                  "400 draws are the exact conditional law for every row; undefined conditional laws = 0"}})
json.dump({"results": res, "invariants": inv}, open(f"{outdir}/chrono_audit.json", "w"), indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x))
tm.to_parquet(f"{outdir}/chrono_teams.parquet", index=False)
log("SUPPORTS", res["supports_if_rule"])
