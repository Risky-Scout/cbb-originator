"""Stage 09 paired arm simulator (common random numbers; one shared game duration draw per simulation for both teams).

Arms
  INC  p0; conditional minutes clip(mu + sigma PS2(z), 0, 60) D / E[D] (production draw), independent participation
  A    pA (Hook A); minutes as INC
  B    A + exact-5 starters (Hook B) + non-starter participation q = clip((pA - pi)/(1 - pi), 0, 1); minutes as INC
  C    B + start-conditioned raw minutes (Hook C quantiles) + bounded weighted projection sum m + R = 5 D (w = sigma^(2 gamma))
  D    C + status-specific projection weights (non-starter multiplier kappa): replacement allocation
Downstream (all 12 stats, production mechanisms fixed): conditional mean mu_s (max(M, 1) / min_mu)^beta_s (the frozen
JM1 log_minutes_ratio term, alpha = 1 anchor = identity), NB(phi_s) counts (production conditional_dispersion), combos by
exact convolution given minutes. Omitted in every arm alike: environment shocks and residual J2 dependence (stated).

    s9_eval.py MODE ROWS PA HOOKB HOOKC PS2_QMAP STRUCT_JSON OUT_PARQUET [games_limit] [gamma] [kappa]
    MODE = select (F2025 sample; minutes only, C/D grid) | inner (F2026; all arms, all stats)
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.special import gammaln, ndtr
from cbb_platform.prod import rotation_s9 as R

mode, rows, pa_path, hb_path, hc_path, qmap_path, struct_path, out = sys.argv[1:9]
limit = int(sys.argv[9]) if len(sys.argv) > 9 else 0
GAMMA = float(sys.argv[10]) if len(sys.argv) > 10 else 1.0
KAPPA = float(sys.argv[11]) if len(sys.argv) > 11 else 1.0
WR = sys.argv[12] if len(sys.argv) > 12 else "emp"           # "emp" = empirical reservoir variance, else x team-mean player weight
SIMS = 400
SEED = 20261129
ST = ["PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV"]
COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"], "STOCKS": ["STL", "BLK"]}
KMAX = 80
NFFT = 256
GRID = np.arange(0, 60.5, 0.5)                    # minutes grid for the conditional stat mixture

t0 = time.time()
struct = json.load(open(struct_path))
BETA = np.array([struct["structure"]["glm"]["stats"][s]["coef"]["log_minutes_ratio"] for s in ST])
PHI = np.array([struct["conditional_dispersion"][s]["phi"] for s in ST])
P_OT = np.asarray(struct["structure"]["env"]["overtime"]["p"])
E_DUR = float(struct["e_dur"])
qm = json.load(open(qmap_path))
PS2_EDGES, PS2_U = np.asarray(qm["edges"], float), np.asarray(qm["u"], float)
PS2_Q = [np.asarray(b["q"], float) for b in qm["bands"]]
hb, hc = json.load(open(hb_path)), json.load(open(hc_path))
BCOLS = list(hb["coef"].keys())
BB = np.array([hb["coef"][c] for c in BCOLS]) / np.array([hb["within_team_sd"][c] for c in BCOLS])
CQ = {tuple(int(x) for x in k.split("|")): np.asarray(v, float) for k, v in hc["q"].items()}
RES_M, RES_V = hc["reservoir_per40"]["mean"], hc["reservoir_per40"]["var"]

import s9_common as C
fold = {"select": "F2025", "inner": "F2026", "protected": "LIVE"}[mode]
d = pd.read_parquet(rows)
d = d[(d["fold_id"] == fold) & d["eligible"] & d["p_play"].notna()].copy()
d = d.merge(pd.read_parquet(pa_path)[["game_id", "team_id", "player_id", "pA"]], on=["game_id", "team_id", "player_id"])
d["band"] = np.clip(np.searchsorted(PS2_EDGES, d["min_mu"].to_numpy(), side="right") - 1, 0, len(PS2_EDGES) - 1)
FB = C.featB(d, d["pA"])
d["u_start"] = FB[BCOLS].to_numpy() @ BB
games = d["game_id"].drop_duplicates().sort_values()
if mode == "select":
    games = games.sample(n=min(limit or 1000, len(games)), random_state=SEED).sort_values()
elif limit:
    games = games.iloc[:limit]
d = d[d["game_id"].isin(set(games))]
print(f"[{time.time()-t0:.0f}s] {mode}: {len(games)} games, {len(d)} rows, gamma {GAMMA}, kappa {KAPPA}, wR {WR}", flush=True)


def ps2_eps(min_mu, z):
    b = np.clip(np.searchsorted(PS2_EDGES, min_mu, side="right") - 1, 0, len(PS2_Q) - 1)
    u = ndtr(z)
    out = np.empty_like(z)
    for k, q in enumerate(PS2_Q):
        c = b == k
        if c.any():
            zz = z[:, c]
            v = np.interp(u[:, c], PS2_U, q)
            v = np.where(zz < -R.Z_KNOT, q[0] + (zz + R.Z_KNOT), v)
            out[:, c] = np.where(zz > R.Z_KNOT, q[-1] + (zz - R.Z_KNOT), v)
    return out


def crps_samples(X, y, w=None):
    """Per-column CRPS of the (weighted) sample X (S x n) at y (n): E|X - y| - 0.5 E|X - X'|."""
    if w is None:
        w = np.ones_like(X)
    ws = w.sum(0)
    ok = ws > 0
    wn = np.where(ok, w / np.where(ok, ws, 1), 0)
    o = np.argsort(X, axis=0)
    Xs = np.take_along_axis(X, o, 0)
    Ws = np.take_along_axis(wn, o, 0)
    Fc = np.cumsum(Ws, 0)
    e1 = (wn * np.abs(X - y[None])).sum(0)
    e2 = 2 * (Ws * Xs * (Fc - Ws - (1 - Fc))).sum(0)
    return np.where(ok, e1 - 0.5 * e2, np.nan)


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


def stat_block(M, act, mu, min_mu, yst):
    """Conditional (on playing) stat PMFs from the minutes draws via the minutes grid; returns per-row CRPS (12) and
    P(PTS = 0 | play) and E[PTS | play]."""
    n = M.shape[1]
    idx = np.clip(np.round(M / 0.5).astype(int), 0, len(GRID) - 1)
    W = np.zeros((n, len(GRID)))
    for j in range(n):
        W[j] = np.bincount(idx[:, j], weights=act[:, j].astype(float), minlength=len(GRID))
    defined = W.sum(1) > 0                                  # no simulated participation -> conditional law undefined
    W[defined] /= W[defined].sum(1, keepdims=True)
    used = W.sum(0) > 0
    g = GRID[used]
    Wu = W[:, used]
    ratio = np.maximum(g, 1.0)[None, :] / min_mu[:, None]
    pm = {}
    for si, s in enumerate(ST):
        pm[s] = nb_pmf(mu[:, si, None] * ratio ** BETA[si], PHI[si])        # n x G x K
    out = {}
    for s in ST:
        out[s] = crps_pmf(np.einsum("ng,ngk->nk", Wu, pm[s]), yst[s])
    fft = {s: np.fft.rfft(pm[s], NFFT, axis=-1) for s in ST}
    for c, parts in COMBOS.items():
        f = fft[parts[0]]
        for p_ in parts[1:]:
            f = f * fft[p_]
        P = np.clip(np.fft.irfft(f, NFFT, axis=-1), 0, None)
        out[c] = crps_pmf(np.einsum("ng,ngk->nk", Wu, P), yst[c])
    pts = np.einsum("ng,ngk->nk", Wu, pm["PTS"])
    out["P_PTS0"] = pts[:, 0]
    out["E_PTS"] = pts @ np.arange(KMAX + 1)
    return {k: np.where(defined, v, np.nan) for k, v in out.items()}


recs, team_recs = [], []
for gk, (gid, gp) in enumerate(d.groupby("game_id", sort=True)):
    gp = gp.reset_index(drop=True)
    n = len(gp)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, int(gid.encode().hex()[-12:], 16)]))
    dur = R.duration(rng.random(SIMS), P_OT)
    Z = rng.standard_normal((SIMS, n))
    Uplay = rng.random((SIMS, n))
    Ust = rng.random((SIMS, n))
    mu_m, sg = gp["min_mu"].to_numpy(), gp["min_sigma"].to_numpy()
    y_play = gp["played"].to_numpy()
    y_min = np.where(y_play > 0, gp["y_min"].fillna(0).to_numpy(), 0.0)
    team = gp["team_id"].to_numpy()
    M_inc = np.clip(mu_m + sg * ps2_eps(mu_m, Z), 0, 60) * (dur / E_DUR)[:, None]
    p0, pA = gp["p_play"].to_numpy(), gp["pA"].to_numpy()
    arms = {"INC": {"act": Uplay < p0, "M": M_inc, "p": p0}, "A": {"act": Uplay < pA, "M": M_inc, "p": pA}}
    # Hook B (per team)
    start = np.zeros((SIMS, n), bool)
    pi = np.full(n, np.nan)
    feasible = {}
    for t in np.unique(team):
        c = team == t
        if c.sum() < 5:
            feasible[t] = False
            continue
        feasible[t] = True
        u = gp.loc[c, "u_start"].to_numpy()
        pi[c] = R.inclusion_probs(u[None], np.ones((1, c.sum()), bool))[0]
        start[:, c] = R.cl_sample(u, np.ones(c.sum(), bool), Ust[:, c])
    pif = np.where(np.isfinite(pi), pi, 0.0)              # infeasible team (< 5 candidates): no starters -> arm A law
    q = np.clip((pA - pif) / np.where(pif < 1, 1 - pif, 1), 0, 1)
    actB = start | (~start & (Uplay < q))
    pB = pif + (1 - pif) * q
    arms["B"] = {"act": actB, "M": M_inc, "p": pB}
    # Hook C / D
    U = ndtr(Z)
    eps = np.empty_like(Z)
    for j in range(n):
        for sflag in (0, 1):
            cc = start[:, j] == bool(sflag)
            if cc.any():
                eps[cc, j] = R.map_q(U[cc, j], Z[cc, j], CQ[(int(gp["band"].iat[j]), sflag)])
    raw = np.clip(mu_m + sg * eps, 0, 60) * (dur / E_DUR)[:, None]
    rR = np.full(SIMS, RES_M) * dur / 40.0
    w_base = np.broadcast_to((sg ** 2) ** GAMMA if GAMMA > 0 else np.full(n, float(np.mean(sg ** 2))), (SIMS, n))
    arms["C0"] = {"act": actB, "M": raw, "p": pB}                # diagnostic: start-conditioned raw, no projection
    for arm, kap in (("C", 1.0), ("D", KAPPA)):
        if mode == "select" and arm == "C":
            continue
        w = w_base * np.where(start, 1.0, kap)
        Mc = np.zeros((SIMS, n))
        Rr = {}
        for t in np.unique(team):
            c = team == t
            wr = RES_V if WR == "emp" else float(WR) * float(w[:, c].mean())
            m_, R_ = R.project(raw[:, c], w[:, c], actB[:, c], dur, rR, wr)
            Mc[:, c] = m_
            Rr[t] = R_
        arms[arm] = {"act": actB, "M": Mc, "p": pB, "R": Rr}
    for t in np.unique(team):
        c = team == t
        rec_t = {"game_id": gid, "team_id": t, "feasible": feasible.get(t, False), "n_cand": int(c.sum()),
                 "y_n_play": int(y_play[c].sum()), "y_min_sum": float(y_min[c].sum()), "ot": gp["ot"].iat[0],
                 "y_starters": int(gp.loc[c, "starter"].sum())}
        for a, v in arms.items():
            npl = v["act"][:, c].sum(1)
            rec_t[f"{a}_n_play_mean"] = float(npl.mean())
            rec_t[f"{a}_n_play_crps"] = float(crps_samples(npl[:, None].astype(float), np.array([float(y_play[c].sum())]))[0])
            tot = (v["act"][:, c] * v["M"][:, c]).sum(1)
            rec_t[f"{a}_min_sum_dev_mean"] = float((tot - 5 * dur).mean())
            rec_t[f"{a}_conservation_viol_10"] = float((np.abs(tot + (v["R"][t] if "R" in v else 0) - 5 * dur) > 10).mean())
        if c.sum() >= 5 and np.isfinite(pi[c]).all():
            top = np.argsort(-pi[c])[:5]
            ys = gp.loc[c, "starter"].to_numpy()
            rec_t["start_top5_exact"] = float(ys[top].sum() == 5 and ys.sum() == 5)
            rec_t["start_top5_overlap"] = float(ys[top].sum())
        team_recs.append(rec_t)
    base = gp[["game_id", "team_id", "player_id", "role_diagnostic", "cold_start_class", "tgi", "starter", "played",
               "p_play", "pA", "min_mu", "min_sigma", "h_miss_streak", "h_app_n", "y_PTS"]].copy()
    cols = {}
    base["pi_start"] = pi
    base["y_min0"] = y_min
    played = y_play > 0
    yst = {s: gp[f"y_{s}"].to_numpy() for s in ST}
    for c_, parts in COMBOS.items():
        yst[c_] = sum(gp[f"y_{p_}"].to_numpy() for p_ in parts)
    mu = gp[[f"{s}_mu" for s in ST]].to_numpy()
    stat_done = {}
    for a, v in arms.items():
        X = v["act"] * v["M"]
        cols[f"{a}_p"] = v["p"]
        cols[f"{a}_crps_unc"] = crps_samples(X, y_min)
        indep = a in ("INC", "A", "B")                       # conditional law independent of act -> exact, unweighted
        cw = np.ones_like(X) if indep else v["act"].astype(float)
        cols[f"{a}_crps_cond"] = np.where(played, crps_samples(v["M"], y_min, cw), np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            em = (v["M"] * cw).sum(0) / cw.sum(0)
            cols[f"{a}_p_low5"] = ((v["M"] < 5) * cw).sum(0) / cw.sum(0)
        cols[f"{a}_emin_cond"] = em
        cols[f"{a}_emin_unc"] = X.mean(0)
        cols[f"{a}_n_active_sims"] = cw.sum(0)
        if mode in ("inner", "protected") and played.any():
            key = "INC" if a in ("A", "B") else a              # A and B share INC's conditional minutes law
            if key not in stat_done:
                idxp = np.flatnonzero(played)
                with np.errstate(invalid="ignore", divide="ignore"):
                    stat_done[key] = stat_block(v["M"][:, idxp], np.ones((SIMS, len(idxp)), bool) if key == "INC" else v["act"][:, idxp],
                                                mu[idxp], mu_m[idxp], {k_: yy[idxp] for k_, yy in yst.items()})
            sb = stat_done[key]
            idxp = np.flatnonzero(played)
            for k_, vv in sb.items():
                col = np.full(n, np.nan)
                col[idxp] = vv
                cols[f"{a}_{k_}"] = col
    recs.append(pd.concat([base, pd.DataFrame(cols, index=base.index)], axis=1))
    if gk % 250 == 0:
        print(f"[{time.time()-t0:.0f}s] {gk} games", flush=True)
pd.concat(recs).to_parquet(out, index=False)
pd.DataFrame(team_recs).to_parquet(out.replace(".parquet", "_team.parquet"), index=False)
print(f"[{time.time()-t0:.0f}s] wrote {out}", flush=True)
