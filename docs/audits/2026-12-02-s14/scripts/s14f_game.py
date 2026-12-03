"""S14-FINAL corrected game-mean challengers (PROTOCOL_S14F_GAME.json, 6adf7b8). Droplet; read-only on production and the
S12 GSP cache; writes S14_WORK (gwork) / S14_RES (results) only.

    s14f_game.py wu2l          V1/V2 verification + WU2-L (lam_s 2.5, lam_l 6.1) walk 2022-2027 -> gwork/f_wu2l.parquet
    s14f_game.py wu1c_feat     factor-specific shrinkage / persistence matchup z, 2022-2027 -> gwork/f_z.parquet
    s14f_game.py wu1c BASE     WU1-C rule fitted on BASE's 2022-2023 residuals, applied 2024-2027 -> gwork/f_wu1c[_BASE].parquet
    s14f_game.py wu3c_fit      q_O, q_D, q_mu (NM) and q_P, q_pi (NM) by pregame predictive ML 2022-2023
    s14f_game.py wu3c_pred     WU3-C walk 2022-2027 -> gwork/f_wu3c.parquet (+ zero-process-variance report)
    s14f_game.py eval TAG      G_DEV development evaluation of gwork/f_TAG.parquet -> results/s14f_eval_TAG.json
    s14f_game.py holm TAG...   Holm across candidates -> results/s14f_holm.json
"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import s14_game as SG  # noqa: E402

W, RES, S12 = SG.W, SG.RES, SG.S12
rp, RP, T, BT, GR = SG.rp, SG.RP, SG.T, SG.BT, SG.GR
log = SG.log
LAM_S, LAM_L = 2.5, 6.1
FF = SG.FF
ALL = (2022, 2023, 2024, 2025, 2026, 2027)


def base_frame(name):
    """2021-2027 base expectations (exp_home, exp_away, poss) for a base walk."""
    if name == "inc":
        a = pd.read_parquet(W / "inc_hist_poss.parquet")
        b = pd.read_parquet(S12 / "inc.parquet").rename(columns={"inc_home": "exp_home", "inc_away": "exp_away", "inc_poss": "poss"})
        return pd.concat([a, b[["game_id", "exp_home", "exp_away", "poss"]]], ignore_index=True).drop_duplicates("game_id")
    d = pd.read_parquet(W / f"f_{name}.parquet")
    return d.merge(SG.poss_map().rename("poss").reset_index(), on="game_id") if "poss" not in d else d


# ============================================================================ WU2-L
def wu2l():
    Gm = SG.G(); ch = SG.chain(Gm); pm = SG.poss_map(); out = {}
    seasons = (2021,) + ALL
    wk = {s: SG.SLWalk(Gm[Gm.season == s], SG.prior_of(s, ch), pm) for s in seasons}
    P0 = pd.concat([wk[s].predict(2.5, 2.5) for s in seasons], ignore_index=True)
    PL = pd.concat([wk[s].predict(LAM_S, LAM_L) for s in seasons], ignore_index=True)
    h = pd.read_parquet(S12 / "inc_hist.parquet").merge(P0, on="game_id", suffixes=("_i", ""))
    out["V1_reproduction_2021_2023"] = {"rows": len(h), "max_abs_diff": float(max((h.exp_home - h.exp_home_i).abs().max(), (h.exp_away - h.exp_away_i).abs().max()))}
    inc = pd.read_parquet(S12 / "inc.parquet").merge(P0, on="game_id")
    out["reproduction_2024_2027_vs_inc_parquet"] = {"rows": len(inc), "max_abs_diff": float(max((inc.exp_home - inc.inc_home).abs().max(), (inc.exp_away - inc.inc_away).abs().max()))}
    d = P0.merge(PL, on="game_id", suffixes=("_0", "_L"))
    dm = ((d.exp_home_L - d.exp_away_L) - (d.exp_home_0 - d.exp_away_0)).abs()
    dt = ((d.exp_home_L + d.exp_away_L) - (d.exp_home_0 + d.exp_away_0))
    out["V2a_margin_separability_incumbent_chain"] = {"rows": len(d), "max_abs_margin_diff": float(dm.max()), "mean_total_diff": float(dt.mean()),
                                                      "sd_total_diff": float(dt.std()), "max_abs_total_diff": float(dt.abs().max())}
    # V2b: WU2-L-built prior chain (season_final with fit_sl + GC3 prior_for)
    pri, chL = None, {}
    for s in range(RP["prior_chain_first_season"], 2027):
        chL[s] = pri; g = Gm[Gm.season == s]
        fin = SG.fit_sl(g, g["knowable_at"].max() + pd.Timedelta(seconds=1), pri, rp, LAM_S, LAM_L)
        pri = fin.prior_for(rp.rho_carry, rp.carry_level, rp.carry_pace)
    Pc = pd.concat([SG.SLWalk(Gm[Gm.season == s], chL[s], pm).predict(LAM_S, LAM_L) for s in range(2022, 2027)], ignore_index=True)
    e = P0.merge(Pc, on="game_id", suffixes=("_0", "_c"))
    out["V2b_margin_separability_wu2l_chain_2022_2026"] = {"rows": len(e), "max_abs_margin_diff": float(((e.exp_home_c - e.exp_away_c) - (e.exp_home_0 - e.exp_away_0)).abs().max()),
                                                          "mean_total_diff": float(((e.exp_home_c + e.exp_away_c) - (e.exp_home_0 + e.exp_away_0)).mean())}
    out["V3_documented"] = {"Q": "[[lam_s+lam_l, lam_l-lam_s],[lam_l-lam_s, lam_s+lam_l]] on (o_t, d_t) = lam_s (s-s0)^2 + lam_l (l-l0)^2, s = o - d, l = o + d (d = points allowed: exp_home = mu + o_home + d_away + h loc)",
                            "prior": "th0 = (o0, d0) from the prior Ratings => s0 = o0 - d0, l0 = o0 + d0 implicitly", "intercept": "mu prior lam_league; hca enters only margins; soft sum-to-zero 1e3/n on the o and d blocks (= on s and l)",
                            "scaling": "lam in the incumbent's weight units (w = decay * poss / 70); lam_s = lam_l = 2.5 <=> lam_off = lam_def = 5",
                            "rho_carry": rp.rho_carry, "carry_level": rp.carry_level, "carry_pace": rp.carry_pace}
    ok = out["V1_reproduction_2021_2023"]["max_abs_diff"] < 1e-6 and out["V2a_margin_separability_incumbent_chain"]["max_abs_margin_diff"] < 1e-9 \
        and out["V2b_margin_separability_wu2l_chain_2022_2026"]["max_abs_margin_diff"] < 1e-9
    out["verification_pass"] = bool(ok)
    json.dump(out, open(RES / "s14f_wu2l_verify.json", "w"), indent=1); log(json.dumps(out)[:1500])
    if not ok:
        raise SystemExit("WU2L_VERIFICATION_FAILED")
    PL[PL.game_id.isin(SG.G().query("season >= 2021").game_id)].to_parquet(W / "f_wu2l.parquet", index=False)


# ============================================================================ WU1-C
def wu1_params():
    r = json.load(open(RES / "s14r_wu1_diag.json"))["factor_snr"]; P = {}
    for f in FF:
        v = r[f]
        P[f] = {"lam_off": float(np.mean([v[s]["implied_lambda_off"] for s in ("2021", "2022", "2023")])),
                "lam_def": float(np.mean([v[s]["implied_lambda_def"] for s in ("2021", "2022", "2023")])),
                "p_prev": float(np.mean([v[s][k] for s in ("2022", "2023") for k in ("yoy_corr_off", "yoy_corr_def")]))}
    return P


def factor_fit2(h, cut, f, season, P):
    h = h[np.isfinite(h[f"v_{f}"]) & (h[f"e_{f}"] > 0)]
    tset = sorted(set(h.o) | set(h.d)); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    age = ((cut - h.knowable_at).dt.total_seconds() / 86400.0).to_numpy()
    e = h[f"e_{f}"].to_numpy(float)
    w = e / e.mean() * np.exp(-age / 150.0) * np.where(h.season.to_numpy() < season, P[f]["p_prev"], 1.0)
    y = h[f"v_{f}"].to_numpy(float)
    oi, di = h.o.map(ix).to_numpy(), h.d.map(ix).to_numpy(); loc = h["loc"].to_numpy(float)
    m = 2 * n + 2
    cols = np.stack([oi, n + di, np.full(len(h), 2 * n), np.full(len(h), 2 * n + 1)], 1)
    vals = np.stack([np.ones(len(h)), np.ones(len(h)), np.ones(len(h)), loc], 1)
    A = np.zeros((m, m)); b = np.zeros(m)
    for a in range(4):
        for c in range(4):
            np.add.at(A, (cols[:, a], cols[:, c]), w * vals[:, a] * vals[:, c])
        np.add.at(b, cols[:, a], w * vals[:, a] * y)
    lam = np.concatenate([np.full(n, P[f]["lam_off"]), np.full(n, P[f]["lam_def"]), [1e-6, 1e-6]])
    A[np.diag_indices(m)] += lam
    for blk in (slice(0, n), slice(n, 2 * n)):
        A[blk, blk] += 1e3 / n
    th = np.linalg.solve(A, b)
    return ix, th[:n], th[n:2 * n], float(th[2 * n + 1])


def wu1c_feat():
    P = wu1_params(); Gm = SG.G(); L = SG.side_long(Gm); out = []
    for s in ALL:
        g = Gm[Gm.season == s]; hs = L[L.season.isin([s - 1, s])]
        for cut, day in SG.days(g):
            h = hs[hs.knowable_at < cut]
            rows = {"game_id": np.repeat(day.game_id.to_numpy(), 2), "side": np.tile(["h", "a"], len(day))}
            o = np.ravel(np.column_stack([day.home.to_numpy(), day.away.to_numpy()]))
            dd = np.ravel(np.column_stack([day.away.to_numpy(), day.home.to_numpy()]))
            loc = np.where(np.repeat(day.neutral.astype(bool).to_numpy(), 2), 0.0, np.tile([1.0, -1.0], len(day)))
            for f in FF:
                ix, a, bb, hf = factor_fit2(h, cut, f, s, P)
                rows[f"z_{f}"] = np.array([a[ix[t]] if t in ix else 0.0 for t in o]) + np.array([bb[ix[t]] if t in ix else 0.0 for t in dd]) + hf * loc
            out.append(pd.DataFrame(rows))
        log("wu1c feat", s)
    pd.concat(out, ignore_index=True).to_parquet(W / "f_z.parquet", index=False)
    json.dump(P, open(RES / "s14f_wu1c_factor_params.json", "w"), indent=1)


def side_frame(base, seasons):
    Gm = SG.G()[["game_id", "season", "home_pts", "away_pts"]]
    d = base.merge(Gm, on="game_id"); d = d[d.season.isin(seasons)]
    x = pd.concat([d.assign(side=s, pts=d.home_pts if s == "h" else d.away_pts, exp=d.exp_home if s == "h" else d.exp_away) for s in ("h", "a")],
                  ignore_index=True).merge(pd.read_parquet(W / "f_z.parquet"), on=["game_id", "side"], how="inner")
    x["y"] = 100.0 * (x.pts - x.exp) / x.poss; x["w"] = x.poss / 70.0; x["c"] = 100.0 * x.exp / x.poss
    return x


ZC = [f"z_{f}" for f in FF]


def fit_rule(a, lam, use_z):
    w = a.w.to_numpy(float); c = a.c.to_numpy(float); C1 = np.column_stack([np.ones(len(a)), c])
    pr = {"use_z": bool(use_z), "lam_beta": lam}
    cols = [np.ones(len(a)), c]
    if use_z:
        Z = a[ZC].to_numpy(float)
        G = np.linalg.solve(C1.T @ (C1 * w[:, None]), C1.T @ (Z * w[:, None]))           # 2 x 4 orthogonalization
        Zt = Z - C1 @ G; m, sd = Zt.mean(0), Zt.std(0)
        pr.update(G=G.tolist(), m=m.tolist(), sd=sd.tolist()); cols += list(((Zt - m) / sd).T)
    X = np.column_stack(cols); A = X.T @ (X * w[:, None])
    if use_z:
        A[2:, 2:] += lam * np.eye(4)
    pr["coef"] = np.linalg.solve(A, X.T @ (w * a.y.to_numpy(float))).tolist()
    return pr


def apply_rule(pr, b):
    co = np.array(pr["coef"]); c = b.c.to_numpy(float); p = co[0] + co[1] * c
    if pr["use_z"]:
        C1 = np.column_stack([np.ones(len(b)), c]); Zt = b[ZC].to_numpy(float) - C1 @ np.array(pr["G"])
        p = p + ((Zt - np.array(pr["m"])) / np.array(pr["sd"])) @ co[2:]
    return p


def wu1c(base_name="inc"):
    base = base_frame(base_name); x = side_frame(base, SG.EST)
    cv = {}
    for lam in (0, 10, 100, 1000, 10000):
        cv[lam] = []
        for tr, te in ((2022, 2023), (2023, 2022)):
            a, b = x[x.season == tr], x[x.season == te]
            cv[lam].append(float((b.w * (b.y - apply_rule(fit_rule(a, lam, True), b)) ** 2).sum()))
    cal = []
    for tr, te in ((2022, 2023), (2023, 2022)):
        a, b = x[x.season == tr], x[x.season == te]
        cal.append(float((b.w * (b.y - apply_rule(fit_rule(a, 0, False), b)) ** 2).sum()))
    inc0 = [float((x[x.season == te].w * x[x.season == te].y ** 2).sum()) for te in (2023, 2022)]
    lam = min(cv, key=lambda k: sum(cv[k]))
    include = all(cv[lam][i] < cal[i] for i in range(2))
    pr = fit_rule(x, lam, include); prc = fit_rule(x, 0, False)
    out = {"base": base_name, "rows": len(x), "cv_wsse_full_by_lambda": cv, "cv_wsse_calibration_only": cal, "cv_wsse_incumbent": inc0,
           "lambda_beta": lam, "factor_block_included": bool(include), "rule": pr, "calibration_only_rule": prc,
           "cv_reduction_pct_full": 100 * (sum(inc0) - sum(cv[lam])) / sum(inc0), "cv_reduction_pct_calibration": 100 * (sum(inc0) - sum(cal)) / sum(inc0)}
    if include:
        out["beta_std"] = dict(zip(FF, pr["coef"][2:]))
    tag = "wu1c" if base_name == "inc" else f"wu1c_{base_name}"
    json.dump(out, open(RES / f"s14f_{tag}_fit.json", "w"), indent=1); log(json.dumps({k: v for k, v in out.items() if k not in ("rule", "calibration_only_rule")}))
    xe = side_frame(base, ALL)
    for rule, t in ((pr, tag), (prc, tag + "_calonly")):
        xe["dpts"] = xe.poss * apply_rule(rule, xe) / 100.0
        p = xe.pivot_table(index="game_id", columns="side", values=["exp", "dpts"], aggfunc="first")
        o = pd.DataFrame({"game_id": p.index, "exp_home": (p[("exp", "h")] + p[("dpts", "h")]).to_numpy(), "exp_away": (p[("exp", "a")] + p[("dpts", "a")]).to_numpy()}).dropna()
        o.to_parquet(W / f"f_{t}.parquet", index=False); log(t, len(o), "mean dpts", float(xe.dpts.mean()), "mean |dpts|", float(xe.dpts.abs().mean()))


# ============================================================================ WU3-C
def kf2(g, pri, qo, qd, qmu, qp, qpi, predict_days=True, lam_sl=None, track=None):
    tset = sorted(set(g.home) | set(g.away) | (set(pri.teams) if pri else set())); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    pr_ix = pri.index() if pri else {}
    o0 = np.array([pri.off[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    d0 = np.array([pri.dfn[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    p0 = np.array([pri.pace[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    mu0, h0, pi0 = (pri.mu, pri.hca, pri.pi) if pri else (100.0, 3.0, 68.0)
    m = 2 * n + 2
    Lam = np.diag(np.concatenate([np.full(n, rp.lam_off), np.full(n, rp.lam_def), [rp.lam_league, rp.lam_league]]).astype(float))
    if lam_sl is not None:
        ls, ll = lam_sl; io, idf = np.arange(n), n + np.arange(n)
        Lam[io, io] = ls + ll; Lam[idf, idf] = ls + ll; Lam[io, idf] = ll - ls; Lam[idf, io] = ll - ls
    for blk in (slice(0, n), slice(n, 2 * n)):
        Lam[blk, blk] += 1e3 / n
    x = np.concatenate([o0, d0, [mu0, h0]]); P = np.linalg.inv(Lam)
    Lp = np.diag(np.concatenate([np.full(n, rp.lam_pace), [rp.lam_league]]).astype(float)); Lp[:n, :n] += 1e3 / n
    xp = np.concatenate([p0, [pi0]]); Pp = np.linalg.inv(Lp)
    qv = np.concatenate([np.full(n, qo), np.full(n, qd), [qmu, 0.0]]).astype(float); qpv = np.concatenate([np.full(n, qp), [qpi]]).astype(float)
    g = g.sort_values("knowable_at")
    ll_ = [0.0, 0.0, 0, 0.0, 0.0, 0]; preds, trk = [], []; last_t = None; pos = 0
    for cut, day in list(SG.days(g)):
        end = int((g.knowable_at < cut).sum()); batch = g.iloc[pos:end]; pos = end
        if last_t is not None:
            dt = (cut - last_t).total_seconds() / 86400.0
            P[np.diag_indices(m)] += qv * dt; Pp[np.diag_indices(n + 1)] += qpv * dt
        last_t = cut
        if len(batch):
            hi, ai = batch.home.map(ix).to_numpy(), batch.away.map(ix).to_numpy()
            loc = np.where(batch.neutral.to_numpy(bool), 0.0, 1.0); k = len(batch)
            oi = np.concatenate([hi, ai]); di = np.concatenate([ai, hi]); sg = np.concatenate([loc, -loc])
            y = 100.0 * np.concatenate([batch.home_pts.to_numpy(float), batch.away_pts.to_numpy(float)]) / np.tile(batch.poss_game.to_numpy(float), 2)
            R = 70.0 / np.tile(batch.poss.to_numpy(float), 2)
            PH = P[:, oi] + P[:, n + di] + P[:, [2 * n]] + P[:, [2 * n + 1]] * sg
            S = PH[oi, :] + PH[n + di, :] + PH[[2 * n], :] + PH[[2 * n + 1], :] * sg[:, None]
            S[np.diag_indices(2 * k)] += R
            v = y - (x[oi] + x[n + di] + x[2 * n] + sg * x[2 * n + 1])
            Lc = np.linalg.cholesky(S); a = np.linalg.solve(Lc, v)
            ll_[0] += float(a @ a); ll_[1] += 2 * float(np.log(np.diag(Lc)).sum()); ll_[2] += 2 * k
            Kt = np.linalg.solve(Lc, PH.T)
            if track is not None:
                track.append({"cut": str(cut), "games": k, "P_mu_prior": float(P[2 * n, 2 * n]), "gain_mu_sum": float((Kt.T @ np.linalg.solve(Lc, np.ones(2 * k)))[2 * n]),
                              "mu": float(x[2 * n]), "pi": float(xp[n])})
            x = x + Kt.T @ a; P = P - Kt.T @ Kt; P = (P + P.T) / 2
            yp = batch.poss.to_numpy(float)
            PHp = Pp[:, hi] + Pp[:, ai] + Pp[:, [n]]
            Sp = PHp[hi, :] + PHp[ai, :] + PHp[[n], :]; Sp[np.diag_indices(k)] += 1.0
            vp = yp - (xp[hi] + xp[ai] + xp[n])
            Lpc = np.linalg.cholesky(Sp); ap = np.linalg.solve(Lpc, vp)
            ll_[3] += float(ap @ ap); ll_[4] += 2 * float(np.log(np.diag(Lpc)).sum()); ll_[5] += k
            Ktp = np.linalg.solve(Lpc, PHp.T)
            xp = xp + Ktp.T @ ap; Pp = Pp - Ktp.T @ Ktp; Pp = (Pp + Pp.T) / 2
        if predict_days:
            r = GR.Ratings(tset, x[:n].copy(), x[n:2 * n].copy(), xp[:n].copy(), float(x[2 * n]), float(x[2 * n + 1]), float(xp[n]))
            pr = r.predict(day.home.to_numpy(), day.away.to_numpy(), day.neutral.to_numpy())
            preds.append(pd.DataFrame({"game_id": day.game_id.to_numpy(), "exp_home": pr.exp_home.to_numpy(), "exp_away": pr.exp_away.to_numpy(), "poss": pr.poss.to_numpy()}))
    return ll_, (pd.concat(preds, ignore_index=True) if preds else None)


def lik(Gm, ch, q, lam_sl=None):
    tot = np.zeros(6)
    for s in SG.EST:
        tot += np.array(kf2(Gm[Gm.season == s], SG.prior_of(s, ch), *q, predict_days=False, lam_sl=lam_sl)[0], float)
    return SG.conc_ll(tot[0], tot[2], tot[1]), SG.conc_ll(tot[3], tot[5], tot[4]), tot


def wu3c_fit(tag="wu3c", lam_sl=None):
    Gm = SG.G(); ch = SG.chain(Gm); f0 = json.load(open(RES / "wu3_fit.json")); lo, hi = np.log(1e-7), np.log(1e-1); path, ppath = [], []
    cl = lambda z: float(np.exp(np.clip(z, lo, hi)))  # noqa: E731

    def fe(z):
        q = (cl(z[0]), cl(z[1]), cl(z[2]), f0["q_P"], 0.0); le, _, tot = lik(Gm, ch, q, lam_sl)
        path.append({"q_O": q[0], "q_D": q[1], "q_mu": q[2], "ll_eff": le, "sigma2": tot[0] / tot[2]}); log(path[-1]); return -le
    SG.nelder_mead(fe, np.log([f0["q_O"], f0["q_D"], 1e-3]), step=1.0, maxev=40, xatol=0.05, fatol=0.5)
    be = max(path, key=lambda r: r["ll_eff"])

    def fp(z):
        q = (be["q_O"], be["q_D"], be["q_mu"], cl(z[0]), cl(z[1])); _, lp, tot = lik(Gm, ch, q, lam_sl)
        ppath.append({"q_P": q[3], "q_pi": q[4], "ll_pace": lp, "sigma2_p": tot[3] / tot[5]}); log(ppath[-1]); return -lp
    SG.nelder_mead(fp, np.log([f0["q_P"], 1e-3]), step=1.0, maxev=30, xatol=0.05, fatol=0.5)
    bp = max(ppath, key=lambda r: r["ll_pace"])
    q0 = (f0["q_O"], f0["q_D"], 0.0, f0["q_P"], 0.0); l0e, l0p, _ = lik(Gm, ch, q0, lam_sl)
    out = {"q_O": be["q_O"], "q_D": be["q_D"], "q_mu": be["q_mu"], "q_P": bp["q_P"], "q_pi": bp["q_pi"], "ll_eff": be["ll_eff"], "ll_pace": bp["ll_pace"],
           "ll_eff_wu3_static": l0e, "ll_pace_wu3_static": l0p, "lam_sl": lam_sl, "eff_path": path, "pace_path": ppath}
    json.dump(out, open(RES / f"s14f_{tag}_fit.json", "w"), indent=1); log({k: v for k, v in out.items() if "path" not in k})


def wu3c_pred(tag="wu3c", lam_sl=None):
    f = json.load(open(RES / f"s14f_{tag}_fit.json")); Gm = SG.G(); ch = SG.chain(Gm); P, rep = [], {}
    q = (f["q_O"], f["q_D"], f["q_mu"], f["q_P"], f["q_pi"])
    for s in ALL:
        trk = [] if s in (2023, 2025) else None
        P.append(kf2(Gm[Gm.season == s], SG.prior_of(s, ch), *q, lam_sl=lam_sl, track=trk)[1])
        if trk is not None:
            t0 = []; kf2(Gm[Gm.season == s], SG.prior_of(s, ch), q[0], q[1], 0.0, q[3], 0.0, predict_days=False, lam_sl=lam_sl, track=t0)
            pick = lambda tr, md: min(tr, key=lambda r: abs(pd.Timestamp(r["cut"]).dayofyear - pd.Timestamp(md).dayofyear))  # noqa: E731
            rep[s] = {md: {"fitted": pick(trk, f"{s - 1 if md[:2] in ('11', '12') else s}-{md}"), "q_mu_0": pick(t0, f"{s - 1 if md[:2] in ('11', '12') else s}-{md}")}
                      for md in ("11-30", "01-15", "02-15")}
    pd.concat(P, ignore_index=True).to_parquet(W / f"f_{tag}.parquet", index=False)
    json.dump(rep, open(RES / f"s14f_{tag}_zero_q_report.json", "w"), indent=1); log(json.dumps(rep)[:2000])


# ============================================================================ development evaluation (G_DEV)
_erf = np.vectorize(math.erf)


def Phi(z):
    return 0.5 * (1 + _erf(np.asarray(z, float) / math.sqrt(2)))


def crps_n(mu, sd, y):
    z = (y - mu) / sd
    return sd * (z * (2 * Phi(z) - 1) + 2 * np.exp(-0.5 * z * z) / math.sqrt(2 * math.pi) - 1 / math.sqrt(math.pi))


def bp(dd, k, x):
    k = k & np.isfinite(x)
    if k.sum() < 30:
        return None
    r = T.boot(dd[k], x[k])
    u, inv = np.unique(dd[k], return_inverse=True); xx = x[k]
    s_, n_ = np.bincount(inv, xx, len(u)), np.bincount(inv, None, len(u))
    idx = np.random.default_rng(20261130).integers(0, len(u), (2000, len(u)))
    r["p"] = float(((s_[idx].sum(1) / n_[idx].sum(1)) >= 0).mean())
    return r


def evaluate(tag, primary):
    G = SG.G()[["game_id", "season", "game_date_et", "home_pts", "away_pts", "conference_game"]]
    I = pd.read_parquet(S12 / "inc.parquet"); C = pd.read_parquet(W / f"f_{tag}.parquet")[["game_id", "exp_home", "exp_away"]]
    L = pd.read_parquet(S12 / "lines.parquet")[["game_id", "spread", "total", "hml", "aml"]]
    d = I.merge(C, on="game_id").merge(G, on="game_id").merge(L, on="game_id", how="left")
    d = d[d.season.isin([2024, 2025, 2026, 2027])].reset_index(drop=True)
    ym, yt = (d.home_pts - d.away_pts).to_numpy(float), (d.home_pts + d.away_pts).to_numpy(float)
    pmi, pmc = (d.inc_home - d.inc_away).to_numpy(), (d.exp_home - d.exp_away).to_numpy()
    eti, etc = (d.inc_home + d.inc_away).to_numpy(), (d.exp_home + d.exp_away).to_numpy()
    sdm, sdti = d.inc_sd_m.to_numpy(), d.inc_sd_t.to_numpy(); sdtc = sdti * np.sqrt(etc / eti)
    X = {"dseM": (ym - pmc) ** 2 - (ym - pmi) ** 2, "dseT": (yt - etc) ** 2 - (yt - eti) ** 2,
         "dcrpsM": crps_n(pmc, sdm, ym) - crps_n(pmi, sdm, ym), "dcrpsT": crps_n(etc, sdtc, yt) - crps_n(eti, sdti, yt),
         "dseH": (d.home_pts - d.exp_home) ** 2 - (d.home_pts - d.inc_home) ** 2, "dseA": (d.away_pts - d.exp_away) ** 2 - (d.away_pts - d.inc_away) ** 2}
    X = {k: np.asarray(v, float) for k, v in X.items()}
    sp, tl = d.spread.to_numpy(float), d.total.to_numpy(float)
    cov = np.where(ym + sp == 0, np.nan, (ym + sp > 0).astype(float)); ovr = np.where(yt == tl, np.nan, (yt > tl).astype(float))
    pc_i, pc_c = Phi((pmi + sp) / sdm), Phi((pmc + sp) / sdm); po_i, po_c = 1 - Phi((tl - eti) / sdti), 1 - Phi((tl - etc) / sdtc)
    X["dbrierATS"] = (pc_c - cov) ** 2 - (pc_i - cov) ** 2; X["dbrierOU"] = (po_c - ovr) ** 2 - (po_i - ovr) ** 2
    win = np.where(ym == 0, np.nan, (ym > 0).astype(float)); eps = 1e-12
    pwi, pwc = np.clip(Phi(pmi / sdm), eps, 1 - eps), np.clip(Phi(pmc / sdm), eps, 1 - eps)
    X["dllML"] = -(win * np.log(pwc) + (1 - win) * np.log(1 - pwc)) + (win * np.log(pwi) + (1 - win) * np.log(1 - pwi))
    dd = d.game_date_et.dt.date.astype(str).to_numpy(); out = {"tag": tag, "primary": primary, "seasons": {}}
    for s in (2024, 2025, 2026, 2027):
        k = (d.season == s).to_numpy(); rec = {"n": int(k.sum())}
        for nm, x in X.items():
            rec[nm] = bp(dd, k, x)
        rec["subsets"] = {}
        for nm, kk in (("ngp0_3", k & (d.ngp.fillna(99) <= 3).to_numpy()), ("abs_spread_ge12", k & (np.abs(sp) >= 12)),
                       ("conference", k & d.conference_game.fillna(False).astype(bool).to_numpy()),
                       ("nonconference", k & ~d.conference_game.fillna(False).astype(bool).to_numpy())):
            rec["subsets"][nm] = {"n": int(kk.sum()), "dseM": float(X["dseM"][kk].mean()) if kk.sum() else None, "dseT": float(X["dseT"][kk].mean()) if kk.sum() else None}
        km = k & np.isfinite(sp) & np.isfinite(tl)
        if km.sum() >= 30:
            rec["close_market"] = {"n": int(km.sum()), "inc_minus_close_mse_margin": float((((ym - pmi) ** 2 - (ym + sp) ** 2)[km]).mean()),
                                   "cand_minus_close_mse_margin": float((((ym - pmc) ** 2 - (ym + sp) ** 2)[km]).mean()),
                                   "inc_minus_close_mse_total": float((((yt - eti) ** 2 - (yt - tl) ** 2)[km]).mean()),
                                   "cand_minus_close_mse_total": float((((yt - etc) ** 2 - (yt - tl) ** 2)[km]).mean()),
                                   "cand_minus_inc_total_vs_close_bias": {"inc_mean_eti_minus_close": float((eti - tl)[km].mean()), "cand_mean_etc_minus_close": float((etc - tl)[km].mean())}}
        rec["total_bias"] = {"inc": float((yt - eti)[k].mean()), "cand": float((yt - etc)[k].mean())}
        out["seasons"][str(s)] = rec
    S = out["seasons"]; oth = {"dseM": "dseT", "dseT": "dseM"}
    primary = {"total": "dseT", "margin": "dseM"}.get(primary, primary)
    if primary == "either":
        cand = [c for c in ("dseM", "dseT") if all(S[s][c]["hi"] < 0 for s in ("2024", "2025"))]
        pc = {c: max(S[s][c]["p"] for s in ("2024", "2025")) for c in ("dseM", "dseT")}
        primary = min(cand, key=pc.get) if cand else min(pc, key=pc.get)
    P = primary
    g = {"1_primary_ub_lt0": all(S[s][P]["hi"] < 0 for s in ("2024", "2025")),
         "2_other_ub_le_0.5": all((S[s][oth[P]]["hi"] <= 0.5) for s in ("2024", "2025")),
         "3_crps_points_le0": all(S[s][m]["d"] <= 0 for s in ("2024", "2025", "2027") for m in ("dcrpsM", "dcrpsT")),
         "4_market_brier_ll": all(S[s][m]["hi"] <= 0.001 for s in ("2024", "2025") for m in ("dbrierATS", "dbrierOU", "dllML")),
         "5_2027_mse_points_le0": S["2027"]["dseM"]["d"] <= 0 and S["2027"]["dseT"]["d"] <= 0,
         "6_protected_subsets": all(v[m] is None or v[m] <= 1.0 for s in ("2024", "2025") for v in S[s]["subsets"].values() for m in ("dseM", "dseT"))}
    out["primary_resolved"] = P; out["primary_p"] = max(S[s][P]["p"] for s in ("2024", "2025")); out["gate_1_6"] = g; out["pass_1_6"] = bool(all(g.values()))
    json.dump(out, open(RES / f"s14f_eval_{tag}.json", "w"), indent=1, default=float)
    log(tag, "primary", P, "p", out["primary_p"], g, json.dumps({s: {m: [round(S[s][m]["d"], 4), round(S[s][m]["lo"], 4), round(S[s][m]["hi"], 4)] for m in ("dseM", "dseT", "dcrpsM", "dcrpsT")} for s in S}))


def holm(tags):
    ps = {t: json.load(open(RES / f"s14f_eval_{t}.json")) for t in tags}
    order = sorted(tags, key=lambda t: ps[t]["primary_p"]); adj, run = {}, 0.0
    for i, t in enumerate(order):
        run = max(run, min(1.0, (len(tags) - i) * ps[t]["primary_p"])); adj[t] = run
    out = {t: {"primary_p": ps[t]["primary_p"], "holm_adj": adj[t], "pass_1_6": ps[t]["pass_1_6"], "G_DEV_pass": bool(ps[t]["pass_1_6"] and adj[t] < 0.05)} for t in tags}
    json.dump(out, open(RES / "s14f_holm.json", "w"), indent=1); log(out)


if __name__ == "__main__":
    c = sys.argv[1]
    {"wu2l": wu2l, "wu1c_feat": wu1c_feat, "wu1c": lambda: wu1c(sys.argv[2] if len(sys.argv) > 2 else "inc"),
     "wu3c_fit": wu3c_fit, "wu3c_pred": wu3c_pred,
     "eval": lambda: evaluate(sys.argv[2], sys.argv[3]), "holm": lambda: holm(sys.argv[2:])}[c]()
