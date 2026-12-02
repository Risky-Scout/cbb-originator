"""S14 WU1-WU3 game research harness (PROTOCOL_S14_GAME.json, 4505f3f). Droplet; read-only on production and the S12
GSP cache (GSP_OUT); writes S14_WORK / S14_RES only.

    s14_game.py wu2_verify          lam_s = lam_l = 2.5 walk 2022-2023 == inc_hist (else exit); saves poss for WU1
    s14_game.py wu2_fit             Nelder-Mead (log lam_s, log lam_l) on 2022-2023 margin + total SSE
    s14_game.py wu2_pred            walk 2024-2027 at the fitted lam -> WORK/wu2.parquet
    s14_game.py wu1_feat            point-in-time opponent-adjusted four-factor matchup z, 2022-2027
    s14_game.py wu1_fit             ridge beta (2-fold season CV for lambda) on 2022-2023 incumbent residuals
    s14_game.py wu1_pred            incumbent + beta . z, 2024-2027 -> WORK/wu1.parquet
    s14_game.py wu3_fit             q_O, q_D (NM) and q_P (golden) by concentrated Gaussian ML on 2022-2023
    s14_game.py wu3_pred            Kalman dynamic ridge walk 2024-2027 -> WORK/wu3.parquet (+ stability)
    s14_game.py screen TAG          P1 screen + subsets + early/late + market tables -> RES/screen_TAG.json
"""
import json
import os
import sys
import time
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd

S12 = Path(os.environ["GSP_OUT"]); W = Path(os.environ["S14_WORK"]); RES = Path(os.environ["S14_RES"])
sys.path.insert(0, os.environ["S12_GSP_SCRIPTS"])
import s12_t as T  # noqa: E402
from cbb_platform.game import forecast as GF, ratings as GR  # noqa: E402
from cbb_platform.game.research import backtest as BT  # noqa: E402
from cbb_platform.walkforward import config as WC  # noqa: E402

RP, rp = T.RP, T.rp
EST, EVAL = (2022, 2023), (2024, 2025, 2026, 2027)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def G():
    return pd.read_parquet(S12 / "games.parquet")


def chain(Gm):
    return BT.prior_chain(Gm[Gm.season <= 2026], RP["prior_chain_first_season"], 2026, rp)


def prior_of(s, ch):
    return GF.prior(2027) if s == 2027 else ch[s]


def days(g):
    for d, day in g.groupby(g["game_date_et"].dt.date):
        cut = pd.Timestamp(WC.refit_cutoff(d))
        day = day[day["tip_utc"] >= cut]
        if len(day):
            yield cut, day


# ============================================================================ WU2: strength / level penalty
def fit_sl(games, cutoff, prior, p, lam_s, lam_l):
    """GR.fit with the O/D ridge replaced by lam_s (s - s0)^2 + lam_l (l - l0)^2 (pace block from GR.fit unchanged)."""
    r0 = GR.fit(games, cutoff, prior, p)
    cutoff = pd.Timestamp(cutoff)
    g = games[games["knowable_at"] < cutoff]
    tset = list(r0.teams); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    pr_ix = prior.index() if prior else {}
    o0 = np.array([prior.off[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if prior else np.zeros(n)
    d0 = np.array([prior.dfn[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if prior else np.zeros(n)
    mu0, h0 = (prior.mu, prior.hca) if prior else (100.0, 3.0)
    age = ((cutoff - g["knowable_at"]).dt.total_seconds() / 86400.0).to_numpy()
    dec = np.exp(-age / p.tau_days) if np.isfinite(p.tau_days) else np.ones(len(g))
    hi, ai = g["home"].map(ix).to_numpy(), g["away"].map(ix).to_numpy()
    loc = np.where(g["neutral"].to_numpy(bool), 0.0, 1.0)
    poss = g["poss"].to_numpy(float)
    m = 2 * n + 2
    A = np.zeros((m, m)); b = np.zeros(m)
    for off_i, def_i, pts, sgn in ((hi, ai, g["home_pts"].to_numpy(float), 1.0), (ai, hi, g["away_pts"].to_numpy(float), -1.0)):
        y = 100.0 * pts / g["poss_game"].to_numpy(float)
        w = dec * poss / 70.0
        cols = np.stack([off_i, n + def_i, np.full(len(g), 2 * n), np.full(len(g), 2 * n + 1)], axis=1)
        vals = np.stack([np.ones(len(g)), np.ones(len(g)), np.ones(len(g)), sgn * loc], axis=1)
        for a in range(4):
            for c in range(4):
                np.add.at(A, (cols[:, a], cols[:, c]), w * vals[:, a] * vals[:, c])
            np.add.at(b, cols[:, a], w * vals[:, a] * y)
    Lam = np.zeros((m, m)); io, idf = np.arange(n), n + np.arange(n)
    Lam[io, io] = lam_s + lam_l; Lam[idf, idf] = lam_s + lam_l
    Lam[io, idf] = lam_l - lam_s; Lam[idf, io] = lam_l - lam_s
    Lam[2 * n, 2 * n] = p.lam_league; Lam[2 * n + 1, 2 * n + 1] = p.lam_league
    th0 = np.concatenate([o0, d0, [mu0, h0]])
    A += Lam; b += Lam @ th0
    for blk in (slice(0, n), slice(n, 2 * n)):
        A[blk, blk] += 1e3 / n
    th = np.linalg.solve(A, b)
    return GR.Ratings(tset, th[:n], th[n:2 * n], np.asarray(r0.pace, float), float(th[2 * n]), float(th[2 * n + 1]), r0.pi,
                      dict(r0.meta))


def walk_fit(Gm, ch, seasons, fitter, keep_poss=False):
    out = []
    for s in seasons:
        g = Gm[Gm.season == s]; pri = prior_of(s, ch)
        for cut, day in days(g):
            r = fitter(g, cut, pri)
            pr = r.predict(day.home.to_numpy(), day.away.to_numpy(), day.neutral.to_numpy())
            d = {"game_id": day.game_id.to_numpy(), "exp_home": pr.exp_home.to_numpy(), "exp_away": pr.exp_away.to_numpy()}
            if keep_poss:
                d["poss"] = pr.poss.to_numpy()
            out.append(pd.DataFrame(d))
    return pd.concat(out, ignore_index=True)


def sse(pred, Gm):
    d = pred.merge(Gm[["game_id", "home_pts", "away_pts"]], on="game_id")
    return (float((((d.home_pts - d.away_pts) - (d.exp_home - d.exp_away)) ** 2).sum()),
            float((((d.home_pts + d.away_pts) - (d.exp_home + d.exp_away)) ** 2).sum()), len(d))


def wu2_verify():
    Gm = G(); ch = chain(Gm)
    p = walk_fit(Gm, ch, (2021,) + EST, lambda g, c, pri: fit_sl(g, c, pri, rp, 2.5, 2.5), keep_poss=True)
    h = pd.read_parquet(S12 / "inc_hist.parquet")
    d = p.merge(h, on="game_id", suffixes=("", "_i"))
    diff = float(max((d.exp_home - d.exp_home_i).abs().max(), (d.exp_away - d.exp_away_i).abs().max()))
    res = {"rows": len(p), "matched": len(d), "inc_hist_rows": len(h), "max_abs_diff_pts": diff, "lam_original": rp.lam_off}
    json.dump(res, open(RES / "wu2_verify.json", "w"), indent=1); log(res)
    if diff >= 1e-6 or len(d) != len(h):
        raise SystemExit("WU2_REPRODUCTION_FAILED")
    p.to_parquet(W / "inc_hist_poss.parquet", index=False)


def poss_map():
    a = pd.read_parquet(W / "inc_hist_poss.parquet")[["game_id", "poss"]]
    b = pd.read_parquet(S12 / "inc.parquet").rename(columns={"inc_poss": "poss"})[["game_id", "poss"]]
    return pd.concat([a, b]).drop_duplicates("game_id").set_index("game_id")["poss"]


class SLWalk:
    """Exact incremental form of the fit_sl walk for many (lam_s, lam_l): the data block of the efficiency normal
    equations does not depend on lam, and exp(-(cut - t)/tau) = exp(-(cut - ref)/tau) * exp((t - ref)/tau), so per cutoff
    A(cut) = scale(cut) * cumulative sum. Built once per season; each evaluation only adds the penalty and solves.
    Team set per cutoff = prior teams + teams of games knowable before the cutoff (as GR.fit); poss = incumbent pace."""

    def __init__(self, g, pri, pm):
        g = g.sort_values("knowable_at"); allt = sorted(set(g.home) | set(g.away) | set(pri.teams)); N = len(allt)
        ix = {t: i for i, t in enumerate(allt)}; M = 2 * N + 2; tau = rp.tau_days
        cuts = list(days(g)); ref = cuts[0][0]
        self.M = M; pos = 0; seen = set(pri.teams); self.steps = []
        pr_ix = pri.index()
        for cut, day in cuts:
            end = int((g.knowable_at < cut).sum()); bt = g.iloc[pos:end]; pos = end
            if len(bt):
                u = np.exp(((bt.knowable_at - ref).dt.total_seconds() / 86400.0).to_numpy() / tau)
                hi, ai = bt.home.map(ix).to_numpy(), bt.away.map(ix).to_numpy()
                loc = np.where(bt.neutral.to_numpy(bool), 0.0, 1.0); w = u * bt.poss.to_numpy(float) / 70.0
                obs = []
                for off_i, def_i, pts, sgn in ((hi, ai, bt.home_pts.to_numpy(float), 1.0), (ai, hi, bt.away_pts.to_numpy(float), -1.0)):
                    y = 100.0 * pts / bt.poss_game.to_numpy(float)
                    cols = np.stack([off_i, N + def_i, np.full(len(bt), 2 * N), np.full(len(bt), 2 * N + 1)], 1)
                    vals = np.stack([np.ones(len(bt)), np.ones(len(bt)), np.ones(len(bt)), sgn * loc], 1)
                    obs.append((cols, vals, w, y))
                seen |= set(bt.home) | set(bt.away)
            else:
                obs = []
            act = sorted(seen); idx = np.array([ix[t] for t in act]); n = len(act)
            sel = np.concatenate([idx, N + idx, [2 * N, 2 * N + 1]])
            sc = float(np.exp(-((cut - ref).total_seconds() / 86400.0) / tau))
            th0 = np.concatenate([[pri.off[pr_ix[t]] if t in pr_ix else 0.0 for t in act],
                                  [pri.dfn[pr_ix[t]] if t in pr_ix else 0.0 for t in act], [pri.mu, pri.hca]])
            aix = {t: i for i, t in enumerate(act)}
            hh = np.array([aix.get(t, -1) for t in day.home]); aa = np.array([aix.get(t, -1) for t in day.away])
            self.steps.append((obs, sel, sc, th0, n, hh, aa,
                               np.where(day.neutral.to_numpy(bool), 0.0, 1.0), pm.reindex(day.game_id).to_numpy(float),
                               day.game_id.to_numpy()))

    def predict(self, lam_s, lam_l):
        out = []; Ac = np.zeros((self.M, self.M)); bc = np.zeros(self.M)
        for obs, sel, sc, th0, n, hh, aa, loc, poss, gid in self.steps:
            for cols, vals, w, y in obs:
                for a_ in range(4):
                    for c_ in range(4):
                        np.add.at(Ac, (cols[:, a_], cols[:, c_]), w * vals[:, a_] * vals[:, c_])
                    np.add.at(bc, cols[:, a_], w * vals[:, a_] * y)
            A, b = Ac[np.ix_(sel, sel)] * sc, bc[sel] * sc
            m = 2 * n + 2; Lam = np.zeros((m, m)); io, idf = np.arange(n), n + np.arange(n)
            Lam[io, io] = lam_s + lam_l; Lam[idf, idf] = lam_s + lam_l; Lam[io, idf] = lam_l - lam_s; Lam[idf, io] = lam_l - lam_s
            Lam[2 * n, 2 * n] = Lam[2 * n + 1, 2 * n + 1] = rp.lam_league
            AA = A + Lam
            for blk in (slice(0, n), slice(n, 2 * n)):
                AA[blk, blk] += 1e3 / n
            th = np.linalg.solve(AA, b + Lam @ th0)
            o, d, mu, h = th[:n], th[n:2 * n], th[2 * n], th[2 * n + 1]
            g_ = lambda v, i: np.where(i >= 0, v[np.clip(i, 0, None)], 0.0)  # noqa: E731
            eh = mu + g_(o, hh) + g_(d, aa) + h * loc; ea = mu + g_(o, aa) + g_(d, hh) - h * loc
            out.append(pd.DataFrame({"game_id": gid, "exp_home": poss * eh / 100.0, "exp_away": poss * ea / 100.0}))
        return pd.concat(out, ignore_index=True)


def wu2_walkers(Gm, ch, seasons):
    pm = poss_map()
    return [SLWalk(Gm[Gm.season == s], prior_of(s, ch), pm) for s in seasons]


def wu2_fit():
    Gm = G(); ch = chain(Gm); path = []
    wk = wu2_walkers(Gm, ch, EST)
    p0 = pd.concat([w.predict(2.5, 2.5) for w in wk], ignore_index=True)
    h = pd.read_parquet(S12 / "inc_hist.parquet").merge(p0, on="game_id", suffixes=("_i", ""))
    fast_diff = float(max((h.exp_home - h.exp_home_i).abs().max(), (h.exp_away - h.exp_away_i).abs().max()))
    log("fast-path reproduction", len(h), len(p0), fast_diff)
    if fast_diff >= 1e-6 or len(h) != len(p0):
        raise SystemExit("WU2_FAST_PATH_REPRODUCTION_FAILED")

    def obj(x):
        ls, ll = float(np.exp(np.clip(x[0], np.log(.25), np.log(100)))), float(np.exp(np.clip(x[1], np.log(.25), np.log(100))))
        p = pd.concat([w.predict(ls, ll) for w in wk], ignore_index=True)
        m, t, n = sse(p, Gm); path.append({"lam_s": ls, "lam_l": ll, "sse_m": m, "sse_t": t, "n": n}); log(path[-1])
        return m + t

    nelder_mead(obj, np.log([2.5, 2.5]), step=0.5, maxev=40, xatol=0.02, fatol=1.0)
    best = min(path, key=lambda z: z["sse_m"] + z["sse_t"])
    out = {"lam_s": best["lam_s"], "lam_l": best["lam_l"], "best": best, "start": path[0], "evaluations": len(path),
           "fast_path_reproduction_max_abs_diff": fast_diff, "path": path}
    json.dump(out, open(RES / "wu2_fit.json", "w"), indent=1); log("WU2", best)


def wu2_pred():
    f = json.load(open(RES / "wu2_fit.json")); Gm = G(); ch = chain(Gm)
    p = pd.concat([w.predict(f["lam_s"], f["lam_l"]) for w in wu2_walkers(Gm, ch, EVAL)], ignore_index=True)
    p.to_parquet(W / "wu2.parquet", index=False); log("wu2 pred", len(p))


def nelder_mead(f, x0, step, maxev, xatol, fatol):
    """Deterministic Nelder-Mead (standard coefficients), bounded evaluation budget."""
    k = len(x0); X = [np.array(x0, float)] + [np.array(x0, float) + step * np.eye(k)[i] for i in range(k)]
    F = [f(x) for x in X]; ev = k + 1
    while ev < maxev:
        o = np.argsort(F); X = [X[i] for i in o]; F = [F[i] for i in o]
        if max(np.abs(X[i] - X[0]).max() for i in range(1, k + 1)) < xatol and F[-1] - F[0] < fatol:
            break
        c = np.mean(X[:-1], 0); xr = c + (c - X[-1]); fr = f(xr); ev += 1
        if fr < F[0]:
            xe = c + 2 * (c - X[-1]); fe = f(xe); ev += 1
            X[-1], F[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < F[-2]:
            X[-1], F[-1] = xr, fr
        else:
            xc = c + 0.5 * (X[-1] - c); fc = f(xc); ev += 1
            if fc < F[-1]:
                X[-1], F[-1] = xc, fc
            else:
                for i in range(1, k + 1):
                    X[i] = X[0] + 0.5 * (X[i] - X[0]); F[i] = f(X[i]); ev += 1
    return X[int(np.argmin(F))]


# ============================================================================ WU1: four-factor matchup correction
FF = ("efg", "tov", "orb", "ftr")


def side_long(Gm):
    """Two rows per game: offense o, defense d, loc_side, factor values and exposures."""
    out = []
    for o, d, s in (("h", "a", 1.0), ("a", "h", -1.0)):
        x = pd.DataFrame({"game_id": Gm.game_id, "season": Gm.season, "knowable_at": Gm.knowable_at,
                          "o": Gm["home" if o == "h" else "away"], "d": Gm["away" if o == "h" else "home"],
                          "loc": np.where(Gm.neutral.astype(bool), 0.0, s)})
        fga, fgm, tpm, fta = (Gm[f"{o}_{c}"].astype(float) for c in ("fga", "fgm", "three_pm", "fta"))
        orb, tov, drb_d = Gm[f"{o}_orb"].astype(float), Gm[f"{o}_tov_total"].astype(float), Gm[f"{d}_drb"].astype(float)
        poss = fga - orb + tov + 0.475 * fta
        x["e_efg"], x["v_efg"] = fga, (fgm + 0.5 * tpm) / fga.where(fga > 0)
        x["e_tov"], x["v_tov"] = poss, tov / poss.where(poss > 0)
        x["e_orb"], x["v_orb"] = orb + drb_d, orb / (orb + drb_d).where((orb + drb_d) > 0)
        x["e_ftr"], x["v_ftr"] = fga, fta / fga.where(fga > 0)
        x["side"] = o
        out.append(x)
    return pd.concat(out, ignore_index=True)


def factor_fit(h, cut, f):
    h = h[np.isfinite(h[f"v_{f}"]) & (h[f"e_{f}"] > 0)]
    tset = sorted(set(h.o) | set(h.d)); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    age = ((cut - h.knowable_at).dt.total_seconds() / 86400.0).to_numpy()
    e = h[f"e_{f}"].to_numpy(float); w = e / e.mean() * np.exp(-age / 150.0)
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
    lam = np.concatenate([np.full(2 * n, 5.0), [1e-6, 1e-6]])
    A[np.diag_indices(m)] += lam
    for blk in (slice(0, n), slice(n, 2 * n)):
        A[blk, blk] += 1e3 / n
    th = np.linalg.solve(A, b)
    return ix, th[:n], th[n:2 * n], float(th[2 * n + 1])


def wu1_feat():
    Gm = G(); L = side_long(Gm); out = []
    for s in (2022,) + EST[1:] + EVAL:
        g = Gm[Gm.season == s]; hs = L[L.season.isin([s - 1, s])]
        for cut, day in days(g):
            h = hs[hs.knowable_at < cut]
            rows = {"game_id": np.repeat(day.game_id.to_numpy(), 2), "side": np.tile(["h", "a"], len(day))}
            o = np.ravel(np.column_stack([day.home.to_numpy(), day.away.to_numpy()]))
            dd = np.ravel(np.column_stack([day.away.to_numpy(), day.home.to_numpy()]))
            neu = np.repeat(day.neutral.astype(bool).to_numpy(), 2)
            loc = np.where(neu, 0.0, np.tile([1.0, -1.0], len(day)))
            for f in FF:
                ix, a, bb, hf = factor_fit(h, cut, f)
                ga = np.array([a[ix[t]] if t in ix else 0.0 for t in o]); gb = np.array([bb[ix[t]] if t in ix else 0.0 for t in dd])
                rows[f"z_{f}"] = ga + gb + hf * loc
            out.append(pd.DataFrame(rows))
        log("wu1 feat", s)
    pd.concat(out, ignore_index=True).to_parquet(W / "wu1_z.parquet", index=False)


def wu1_frame(seasons):
    Gm = G()[["game_id", "season", "game_date_et", "home_pts", "away_pts"]]
    inc = pd.concat([pd.read_parquet(W / "inc_hist_poss.parquet"),
                     pd.read_parquet(S12 / "inc.parquet").rename(columns={"inc_home": "exp_home", "inc_away": "exp_away", "inc_poss": "poss"})
                     [["game_id", "exp_home", "exp_away", "poss"]]], ignore_index=True).drop_duplicates("game_id")
    z = pd.read_parquet(W / "wu1_z.parquet")
    d = inc.merge(Gm, on="game_id"); d = d[d.season.isin(seasons)]
    sides = []
    for s in ("h", "a"):
        x = d.assign(side=s, pts=d.home_pts if s == "h" else d.away_pts, exp=d.exp_home if s == "h" else d.exp_away)
        sides.append(x)
    x = pd.concat(sides, ignore_index=True).merge(z, on=["game_id", "side"], how="inner")
    x["y"] = 100.0 * (x.pts - x.exp) / x.poss; x["w"] = x.poss / 70.0; x["c"] = 100.0 * x.exp / x.poss
    return x


def ridge_fit(x, lam, mu=None, sd=None):
    Z = x[[f"z_{f}" for f in FF]].to_numpy(float)
    mu = Z.mean(0) if mu is None else mu; sd = Z.std(0) if sd is None else sd
    X = np.column_stack([np.ones(len(x)), x.c.to_numpy(float), (Z - mu) / sd]); w = x.w.to_numpy(float)
    A = X.T @ (X * w[:, None]); A[2:, 2:] += lam * np.eye(4)
    coef = np.linalg.solve(A, X.T @ (w * x.y.to_numpy(float)))
    return coef, mu, sd


def wu1_fit():
    x = wu1_frame(EST); cv = {}
    for lam in (0, 10, 100, 1000, 10000):
        s = 0.0
        for tr, te in ((2022, 2023), (2023, 2022)):
            a, b = x[x.season == tr], x[x.season == te]
            coef, mu, sd = ridge_fit(a, lam)
            Zb = (b[[f"z_{f}" for f in FF]].to_numpy(float) - mu) / sd
            pred = coef[0] + coef[1] * b.c.to_numpy(float) + Zb @ coef[2:]
            s += float((b.w * (b.y - pred) ** 2).sum())
        cv[lam] = s
    lam = min(cv, key=cv.get)
    coef, mu, sd = ridge_fit(x, lam)
    beta_nat = (coef[2:] / sd).tolist()
    out = {"lambda": lam, "cv_weighted_sse": cv, "intercept": coef[0], "control_c": coef[1], "beta_std": coef[2:].tolist(),
           "beta_natural_eff_per_unit": dict(zip(FF, beta_nat)), "z_mean": mu.tolist(), "z_sd": sd.tolist(),
           "rows": len(x), "z_sd_by_factor": dict(zip(FF, sd.tolist()))}
    json.dump(out, open(RES / "wu1_fit.json", "w"), indent=1); log(out)


def wu1_pred():
    f = json.load(open(RES / "wu1_fit.json")); x = wu1_frame(EVAL)
    Z = (x[[f"z_{q}" for q in FF]].to_numpy(float) - np.array(f["z_mean"])) / np.array(f["z_sd"])
    x["dpts"] = x.poss * (Z @ np.array(f["beta_std"])) / 100.0
    p = x.pivot_table(index="game_id", columns="side", values=["exp", "dpts"], aggfunc="first")
    out = pd.DataFrame({"game_id": p.index, "exp_home": (p[("exp", "h")] + p[("dpts", "h")]).to_numpy(),
                        "exp_away": (p[("exp", "a")] + p[("dpts", "a")]).to_numpy()}).dropna()
    out.to_parquet(W / "wu1.parquet", index=False)
    log("wu1 pred", len(out), "mean |dpts|", float(x.dpts.abs().mean()))


# ============================================================================ WU3: Kalman dynamic ridge
def kf_season(g, pri, qo, qd, qp, predict_days=True):
    """Efficiency + pace filters for one season. Returns (loglik pieces, predictions)."""
    tset = sorted(set(g.home) | set(g.away) | (set(pri.teams) if pri else set())); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    pr_ix = pri.index() if pri else {}
    o0 = np.array([pri.off[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    d0 = np.array([pri.dfn[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    p0 = np.array([pri.pace[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if pri else np.zeros(n)
    mu0, h0, pi0 = (pri.mu, pri.hca, pri.pi) if pri else (100.0, 3.0, 68.0)
    m = 2 * n + 2
    Lam = np.diag(np.concatenate([np.full(n, rp.lam_off), np.full(n, rp.lam_def), [rp.lam_league, rp.lam_league]]).astype(float))
    for blk in (slice(0, n), slice(n, 2 * n)):
        Lam[blk, blk] += 1e3 / n
    x = np.concatenate([o0, d0, [mu0, h0]]); P = np.linalg.inv(Lam)
    Lp = np.diag(np.concatenate([np.full(n, rp.lam_pace), [rp.lam_league]]).astype(float)); Lp[:n, :n] += 1e3 / n
    xp = np.concatenate([p0, [pi0]]); Pp = np.linalg.inv(Lp)
    qv = np.concatenate([np.full(n, qo), np.full(n, qd), [0.0, 0.0]]).astype(float); qpv = np.concatenate([np.full(n, qp), [0.0]]).astype(float)
    g = g.sort_values("knowable_at")
    ll = [0.0, 0.0, 0, 0.0, 0.0, 0]          # eff: sum v'S^-1 v, logdet, N; pace same
    preds, stab, last_t, last_s = [], [], None, None
    pos = 0
    for cut, day in list(days(g)):
        end = int((g.knowable_at < cut).sum())                 # g sorted by knowable_at
        batch = g.iloc[pos:end]; pos = end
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
            ll[0] += float(a @ a); ll[1] += 2 * float(np.log(np.diag(Lc)).sum()); ll[2] += 2 * k
            Kt = np.linalg.solve(Lc, PH.T)                      # L^-1 H P
            x = x + Kt.T @ a; P = P - Kt.T @ Kt; P = (P + P.T) / 2
            # pace
            yp = batch.poss.to_numpy(float)
            PHp = Pp[:, hi] + Pp[:, ai] + Pp[:, [n]]
            Sp = PHp[hi, :] + PHp[ai, :] + PHp[[n], :]; Sp[np.diag_indices(k)] += 1.0
            vp = yp - (xp[hi] + xp[ai] + xp[n])
            Lpc = np.linalg.cholesky(Sp); ap = np.linalg.solve(Lpc, vp)
            ll[3] += float(ap @ ap); ll[4] += 2 * float(np.log(np.diag(Lpc)).sum()); ll[5] += k
            Ktp = np.linalg.solve(Lpc, PHp.T)
            xp = xp + Ktp.T @ ap; Pp = Pp - Ktp.T @ Ktp; Pp = (Pp + Pp.T) / 2
        s_now = x[:n] - x[n:2 * n]
        if last_s is not None:
            stab.append(float(np.abs(s_now - last_s).mean()))
        last_s = s_now
        if predict_days:
            r = GR.Ratings(tset, x[:n].copy(), x[n:2 * n].copy(), xp[:n].copy(), float(x[2 * n]), float(x[2 * n + 1]), float(xp[n]))
            pr = r.predict(day.home.to_numpy(), day.away.to_numpy(), day.neutral.to_numpy())
            preds.append(pd.DataFrame({"game_id": day.game_id.to_numpy(), "exp_home": pr.exp_home.to_numpy(), "exp_away": pr.exp_away.to_numpy()}))
    return ll, (pd.concat(preds, ignore_index=True) if preds else None), stab


def conc_ll(q, Nq, ldet):
    return -0.5 * (Nq * np.log(q / Nq) + ldet)


def wu3_lik(Gm, ch, qo, qd, qp):
    tot = np.zeros(6)
    for s in EST:
        ll, _, _ = kf_season(Gm[Gm.season == s], prior_of(s, ch), qo, qd, qp, predict_days=False)
        tot += np.array(ll, float)
    return conc_ll(tot[0], tot[2], tot[1]), conc_ll(tot[3], tot[5], tot[4]), tot


def wu3_fit():
    Gm = G(); ch = chain(Gm); path = []
    lo, hi = np.log(1e-6), np.log(1e-1)

    def f_eff(z):
        qo, qd = float(np.exp(np.clip(z[0], lo, hi))), float(np.exp(np.clip(z[1], lo, hi)))
        le, _, tot = wu3_lik(Gm, ch, qo, qd, 1e-3)
        path.append({"q_O": qo, "q_D": qd, "ll_eff": le, "sigma2": tot[0] / tot[2]}); log(path[-1])
        return -le

    z = nelder_mead(f_eff, np.log([1e-3, 1e-3]), step=1.0, maxev=40, xatol=0.05, fatol=0.5)
    be = max(path, key=lambda r: r["ll_eff"])
    ppath = []

    def f_pace(lq):
        qp = float(np.exp(lq)); _, lp, tot = wu3_lik(Gm, ch, be["q_O"], be["q_D"], qp)
        ppath.append({"q_P": qp, "ll_pace": lp, "sigma2_p": tot[3] / tot[5]}); log(ppath[-1])
        return -lp

    a, b = lo, hi; gr = (np.sqrt(5) - 1) / 2; c, d = b - gr * (b - a), a + gr * (b - a); fc, fd = f_pace(c), f_pace(d)
    while len(ppath) < 30 and b - a > 0.05:
        if fc < fd:
            b, d, fd = d, c, fc; c = b - gr * (b - a); fc = f_pace(c)
        else:
            a, c, fc = c, d, fd; d = a + gr * (b - a); fd = f_pace(d)
    bp = max(ppath, key=lambda r: r["ll_pace"])
    out = {"q_O": be["q_O"], "q_D": be["q_D"], "q_P": bp["q_P"], "sigma2": be["sigma2"], "sigma2_p": bp["sigma2_p"],
           "ll_eff": be["ll_eff"], "ll_pace": bp["ll_pace"], "eff_path": path, "pace_path": ppath}
    json.dump(out, open(RES / "wu3_fit.json", "w"), indent=1); log({k: v for k, v in out.items() if "path" not in k})


def wu3_pred():
    f = json.load(open(RES / "wu3_fit.json")); Gm = G(); ch = chain(Gm); P, st = [], {}
    for s in EVAL:
        _, p, stab = kf_season(Gm[Gm.season == s], prior_of(s, ch), f["q_O"], f["q_D"], f["q_P"])
        P.append(p); st[s] = {"wu3_mean_abs_daily_ds": float(np.mean(stab))}
        g = Gm[Gm.season == s]; pri = prior_of(s, ch); last, ch_ = None, []
        for cut, _ in days(g):                                  # incumbent stability on the same cutoffs
            r = GR.fit(g, cut, pri, rp); sv = pd.Series(np.asarray(r.off) - np.asarray(r.dfn), index=r.teams)
            if last is not None:
                ch_.append(float((sv - last.reindex(sv.index).fillna(sv)).abs().mean()))
            last = sv
        st[s]["incumbent_mean_abs_daily_ds"] = float(np.mean(ch_)); log("wu3", s, st[s])
    pd.concat(P, ignore_index=True).to_parquet(W / "wu3.parquet", index=False)
    json.dump(st, open(RES / "wu3_stability.json", "w"), indent=1)


# ============================================================================ screen
def screen(tag):
    Gm = G()[["game_id", "season", "game_date_et", "home_pts", "away_pts", "conference_game"]]
    a = T.inc_all().merge(Gm, on="game_id")
    ngp = pd.read_parquet(S12 / "inc.parquet")[["game_id", "ngp"]]
    b = pd.read_parquet(W / f"{tag}.parquet")
    d = a.merge(b, on="game_id", suffixes=("_i", "_c")).merge(ngp, on="game_id", how="left")
    d = d.merge(pd.read_parquet(S12 / "lines.parquet")[["game_id", "spread", "total"]], on="game_id", how="left")
    ym, yt = d.home_pts - d.away_pts, d.home_pts + d.away_pts
    mc, mi = d.exp_home_c - d.exp_away_c, d.exp_home_i - d.exp_away_i
    tc, ti = d.exp_home_c + d.exp_away_c, d.exp_home_i + d.exp_away_i
    dm, dt = (ym - mc) ** 2 - (ym - mi) ** 2, (yt - tc) ** 2 - (yt - ti) ** 2
    dd = d.game_date_et.dt.date.astype(str).to_numpy()
    out = {"tag": tag, "seasons": {}}

    def bp(k, x):
        r = T.boot(dd[k], x[k].to_numpy()) if k.sum() >= 30 else None
        if r is not None:
            xx = x[k].to_numpy(); u, inv = np.unique(dd[k], return_inverse=True)
            s_, n_ = np.bincount(inv, xx, len(u)), np.bincount(inv, None, len(u))
            idx = np.random.default_rng(20261130).integers(0, len(u), (2000, len(u)))
            r["p"] = float(((s_[idx].sum(1) / n_[idx].sum(1)) >= 0).mean())
        return r

    for s in EVAL:
        k = (d.season == s).to_numpy()
        if k.sum() < 30:
            continue
        early = k & (pd.to_datetime(d.game_date_et).dt.month.isin([11, 12])).to_numpy()
        rec = {"dseM": bp(k, dm), "dseT": bp(k, dt), "early_dseM": bp(early, dm), "early_dseT": bp(early, dt),
               "late_dseM": bp(k & ~early, dm), "late_dseT": bp(k & ~early, dt), "subsets": {}}
        for nm, kk in (("ngp0_3", k & (d.ngp.fillna(99) <= 3).to_numpy()), ("abs_spread_ge12", k & (d.spread.abs() >= 12).to_numpy()),
                       ("conference", k & d.conference_game.fillna(False).astype(bool).to_numpy()),
                       ("nonconference", k & ~d.conference_game.fillna(False).astype(bool).to_numpy())):
            rec["subsets"][nm] = {"dseM": float(dm[kk].mean()) if kk.sum() else None, "dseT": float(dt[kk].mean()) if kk.sum() else None, "n": int(kk.sum())}
        km = k & d.spread.notna().to_numpy() & d.total.notna().to_numpy()
        if km.sum() >= 30:
            mm, mt = -d.spread, d.total
            rec["close_market"] = {"n": int(km.sum()),
                                   "challenger_minus_close_mse_margin": bp(km, (ym - mc) ** 2 - (ym - mm) ** 2),
                                   "challenger_minus_close_mse_total": bp(km, (yt - tc) ** 2 - (yt - mt) ** 2),
                                   "incumbent_minus_close_mse_margin": float((((ym - mi) ** 2 - (ym - mm) ** 2)[km]).mean()),
                                   "incumbent_minus_close_mse_total": float((((yt - ti) ** 2 - (yt - mt) ** 2)[km]).mean())}
        out["seasons"][str(s)] = rec
    P1 = {}
    for c, oth in (("dseM", "dseT"), ("dseT", "dseM")):
        ok = all(out["seasons"][s][c]["hi"] < 0 and out["seasons"][s][oth]["hi"] <= 0.5 for s in ("2024", "2025"))
        P1[c] = {"pass": bool(ok), "p": max(out["seasons"][s][c]["p"] for s in ("2024", "2025"))}
    elig = [v["p"] for v in P1.values() if v["pass"]]
    out["P1"] = {"components": P1, "pass": bool(elig), "primary_p_bonf2": min(1.0, 2 * min(elig)) if elig else None}
    json.dump(out, open(RES / f"screen_{tag}.json", "w"), indent=1)
    log(tag, json.dumps({s: {m: [round(v[m]["d"], 3), round(v[m]["lo"], 3), round(v[m]["hi"], 3)] for m in ("dseM", "dseT")}
                         for s, v in out["seasons"].items()}), "P1", out["P1"])


if __name__ == "__main__":
    c = sys.argv[1]
    {"wu2_verify": wu2_verify, "wu2_fit": wu2_fit, "wu2_pred": wu2_pred, "wu1_feat": wu1_feat, "wu1_fit": wu1_fit,
     "wu1_pred": wu1_pred, "wu3_fit": wu3_fit, "wu3_pred": wu3_pred, "screen": lambda: screen(sys.argv[2])}[c]()
