"""S12 T1 / T4 challengers on the reconstructed GSP incumbent walk (research; Droplet). PROTOCOL_S12_T.json.

    s12_t.py base_hist            incumbent walk 2021-2023 (estimation history)        -> work/inc_hist.parquet
    s12_t.py t1 NU [SEASONS..]    robust in-season fit walk                             -> work/t1_nu{NU}.parquet
    s12_t.py t4 K                 team HCA residual layer on the incumbent walk          -> work/t4_k{K}.parquet
    s12_t.py select               nu / k by 2022-2023 SSE                                -> results/t_select.json
    s12_t.py screen TAG           P1 on point predictions vs incumbent (2024, 2025, 2027) -> results/screen_TAG.json
"""
import json, os, sys
from pathlib import Path
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd
from cbb_platform.game import forecast as GF, params as GP, ratings as GR
from cbb_platform.game.research import backtest as BT
from cbb_platform.walkforward import config as WC

OUT = Path(os.environ.get("GSP_OUT", "work")); RES = Path(os.environ.get("GSP_RES", "results"))
gm = GP.game_model(); RP = gm["ratings"]
rp = GR.RatingParams(**{k: RP[k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry", "lam_league", "carry_level", "carry_pace")})
NUS, KS = (4, 8, 16), (25, 50, 100, 200, 400)


def fit_robust(games, cutoff, prior, p, nu, passes=2):
    """GR.fit with Student-t IRLS observation weights on the efficiency block (pace block unchanged)."""
    r0 = GR.fit(games, cutoff, prior, p)
    cutoff = pd.Timestamp(cutoff)
    g = games[games["knowable_at"] < cutoff]
    if not len(g):
        return r0
    tset = list(r0.teams); ix = {t: i for i, t in enumerate(tset)}; n = len(tset)
    pr_ix = prior.index() if prior else {}
    o0 = np.array([prior.off[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if prior else np.zeros(n)
    d0 = np.array([prior.dfn[pr_ix[t]] if t in pr_ix else 0.0 for t in tset]) if prior else np.zeros(n)
    mu0, h0 = (prior.mu, prior.hca) if prior else (100.0, 3.0)
    age = ((cutoff - g["knowable_at"]).dt.total_seconds() / 86400.0).to_numpy()
    dec = np.exp(-age / p.tau_days)
    hi, ai = g["home"].map(ix).to_numpy(), g["away"].map(ix).to_numpy()
    loc = np.where(g["neutral"].to_numpy(bool), 0.0, 1.0)
    poss = g["poss"].to_numpy(float)
    sides = [(hi, ai, 100.0 * g["home_pts"].to_numpy(float) / g["poss_game"].to_numpy(float), 1.0),
             (ai, hi, 100.0 * g["away_pts"].to_numpy(float) / g["poss_game"].to_numpy(float), -1.0)]
    off, dfn, mu, hca = np.asarray(r0.off, float), np.asarray(r0.dfn, float), r0.mu, r0.hca
    m = 2 * n + 2
    lam = np.concatenate([np.full(n, p.lam_off), np.full(n, p.lam_def), [p.lam_league, p.lam_league]])
    th0 = np.concatenate([o0, d0, [mu0, h0]])
    for _ in range(passes):
        res = [y - (off[oi] + dfn[di] + mu + s * loc * hca) for oi, di, y, s in sides]
        w0 = dec * poss / 70.0
        s2 = float(np.sum(w0 * (res[0] ** 2 + res[1] ** 2)) / np.sum(2 * w0))
        A = np.zeros((m, m)); b = np.zeros(m)
        for (oi, di, y, s), e in zip(sides, res):
            w = w0 * (nu + 1.0) / (nu + e ** 2 / s2)
            cols = np.stack([oi, n + di, np.full(len(g), 2 * n), np.full(len(g), 2 * n + 1)], axis=1)
            vals = np.stack([np.ones(len(g)), np.ones(len(g)), np.ones(len(g)), s * loc], axis=1)
            for a in range(4):
                for c in range(4):
                    np.add.at(A, (cols[:, a], cols[:, c]), w * vals[:, a] * vals[:, c])
                np.add.at(b, cols[:, a], w * vals[:, a] * y)
        A[np.diag_indices(m)] += lam
        b2 = b + lam * th0
        for blk in (slice(0, n), slice(n, 2 * n)):
            A[blk, blk] += 1e3 / n
        th = np.linalg.solve(A, b2)
        off, dfn, mu, hca = th[:n], th[n:2 * n], float(th[2 * n]), float(th[2 * n + 1])
    r = GR.Ratings(tset, off, dfn, np.asarray(r0.pace, float), mu, hca, r0.pi)
    r.meta = dict(r0.meta)
    return r


def walk(g, pri, fitter):
    rows = []
    for d, day in g.groupby(g["game_date_et"].dt.date):
        cut = pd.Timestamp(WC.refit_cutoff(d))
        day = day[day["tip_utc"] >= cut]
        if not len(day):
            continue
        r = fitter(g, cut, pri)
        pr = r.predict(day["home"].to_numpy(), day["away"].to_numpy(), day["neutral"].to_numpy())
        rows.append(pd.DataFrame({"game_id": day["game_id"].to_numpy(), "exp_home": pr["exp_home"].to_numpy(), "exp_away": pr["exp_away"].to_numpy()}))
    return pd.concat(rows, ignore_index=True)


def games():
    return pd.read_parquet(OUT / "games.parquet")


def run_walk(seasons, fitter, out):
    G = games()
    chain = BT.prior_chain(G[G.season <= 2026], RP["prior_chain_first_season"], 2026, rp)
    P = []
    for s in seasons:
        pri = GF.prior(2027) if s == 2027 else chain[s]
        P.append(walk(G[G.season == s], pri, fitter))
        print(s, len(P[-1]), flush=True)
    pd.concat(P, ignore_index=True).to_parquet(OUT / out)


def inc_all():
    a = pd.read_parquet(OUT / "inc.parquet").rename(columns={"inc_home": "exp_home", "inc_away": "exp_away"})[["game_id", "exp_home", "exp_away"]]
    h = pd.read_parquet(OUT / "inc_hist.parquet")
    return pd.concat([h, a], ignore_index=True).drop_duplicates("game_id")


def t4(k):
    G = games()[["game_id", "season", "home", "away", "neutral", "home_pts", "away_pts", "knowable_at", "tip_utc", "game_date_et"]]
    P = inc_all().merge(G, on="game_id")
    P["res"] = (P.home_pts - P.away_pts) - (P.exp_home - P.exp_away)
    hist = P[~P.neutral.astype(bool)]
    long = pd.concat([hist[["home", "res", "knowable_at"]].rename(columns={"home": "team"}).assign(side=1.0),
                      hist[["away", "res", "knowable_at"]].rename(columns={"away": "team"}).assign(side=-1.0, res=-hist["res"])])
    long = long.sort_values("knowable_at")
    out = []
    for d, day in P.groupby(P["game_date_et"].dt.date):
        cut = pd.Timestamp(WC.refit_cutoff(d))
        h = long[long.knowable_at < cut]
        w = np.exp(-((cut - h.knowable_at).dt.total_seconds() / 86400.0).to_numpy() / 365.0)
        df = pd.DataFrame({"team": h.team.to_numpy(), "side": h.side.to_numpy(), "wr": w * h.res.to_numpy(), "w": w})
        agg = df.groupby(["team", "side"])[["wr", "w"]].sum()
        mh = (agg.xs(1.0, level="side")["wr"] / agg.xs(1.0, level="side")["w"]) if (agg.index.get_level_values(1) == 1.0).any() else pd.Series(dtype=float)
        ma = (agg.xs(-1.0, level="side")["wr"] / agg.xs(-1.0, level="side")["w"]) if (agg.index.get_level_values(1) == -1.0).any() else pd.Series(dtype=float)
        nh = agg.xs(1.0, level="side")["w"] if len(mh) else pd.Series(dtype=float)
        na = agg.xs(-1.0, level="side")["w"] if len(ma) else pd.Series(dtype=float)
        u = ((mh - ma) / 2.0).dropna()
        ne = (2.0 / (1.0 / nh + 1.0 / na)).reindex(u.index)
        u = u * ne / (ne + k)
        dd = day[["game_id", "home", "neutral", "exp_home", "exp_away"]].copy()
        uh = np.where(dd.neutral.astype(bool), 0.0, dd.home.map(u).fillna(0.0).to_numpy())
        dd["exp_home"], dd["exp_away"] = dd.exp_home + uh / 2, dd.exp_away - uh / 2
        out.append(dd[["game_id", "exp_home", "exp_away"]])
    pd.concat(out, ignore_index=True).to_parquet(OUT / f"t4_k{k}.parquet")
    print("t4", k)


def sse(pred, seasons):
    G = games()[["game_id", "season", "home_pts", "away_pts"]]
    d = pred.merge(G, on="game_id"); d = d[d.season.isin(seasons)]
    return float((((d.home_pts - d.away_pts) - (d.exp_home - d.exp_away)) ** 2).sum()), float((((d.home_pts + d.away_pts) - (d.exp_home + d.exp_away)) ** 2).sum()), int(len(d))


def select():
    base = sse(inc_all(), (2022, 2023))
    out = {"incumbent_2022_2023": base, "t1": {}, "t4": {}}
    for nu in NUS:
        f = OUT / f"t1_nu{nu}_2022_2023.parquet"
        if f.exists():
            out["t1"][nu] = sse(pd.read_parquet(f), (2022, 2023))
    for k in KS:
        f = OUT / f"t4_k{k}.parquet"
        if f.exists():
            out["t4"][k] = sse(pd.read_parquet(f), (2022, 2023))
    if out["t1"]:
        out["t1_nu"] = min(out["t1"], key=lambda z: out["t1"][z][0] + out["t1"][z][1])
    if out["t4"]:
        out["t4_k"] = min(out["t4"], key=lambda z: out["t4"][z][0])
    json.dump(out, open(RES / "t_select.json", "w"), indent=1)
    print(json.dumps(out))


def boot(days, x, reps=2000):
    x = np.asarray(x, float); ok = np.isfinite(x); x, days = x[ok], days[ok]
    u, inv = np.unique(days, return_inverse=True)
    s, n = np.bincount(inv, x, len(u)), np.bincount(inv, None, len(u))
    idx = np.random.default_rng(20261130).integers(0, len(u), (reps, len(u)))
    r = s[idx].sum(1) / n[idx].sum(1)
    lo, hi = np.percentile(r, [2.5, 97.5])
    return {"d": float(x.mean()), "lo": float(lo), "hi": float(hi), "n": int(len(x))}


def screen(tag):
    G = games()[["game_id", "season", "game_date_et", "home_pts", "away_pts"]]
    a = inc_all().merge(G, on="game_id")
    b = pd.read_parquet(OUT / f"{tag}.parquet")
    d = a.merge(b, on="game_id", suffixes=("_i", "_c"))
    ym, yt = d.home_pts - d.away_pts, d.home_pts + d.away_pts
    dm = (ym - (d.exp_home_c - d.exp_away_c)) ** 2 - (ym - (d.exp_home_i - d.exp_away_i)) ** 2
    dt = (yt - (d.exp_home_c + d.exp_away_c)) ** 2 - (yt - (d.exp_home_i + d.exp_away_i)) ** 2
    out = {"tag": tag}
    for s in (2022, 2023, 2024, 2025, 2026, 2027):
        k = (d.season == s).to_numpy()
        if k.sum() < 30:
            continue
        days = d.loc[k, "game_date_et"].dt.date.astype(str).to_numpy()
        out[str(s)] = {"dseM": boot(days, dm[k]), "dseT": boot(days, dt[k])}
    json.dump(out, open(RES / f"screen_{tag}.json", "w"), indent=1)
    print(json.dumps({s: {m: [round(v[m]["d"], 3), round(v[m]["lo"], 3), round(v[m]["hi"], 3)] for m in ("dseM", "dseT")} for s, v in out.items() if s != "tag"}))


if __name__ == "__main__":
    c = sys.argv[1]
    if c == "base_hist":
        run_walk((2021, 2022, 2023), lambda g, cut, pri: GR.fit(g, cut, pri, rp), "inc_hist.parquet")
    elif c == "t1":
        nu = float(sys.argv[2]); seas = [int(x) for x in sys.argv[3:]] or [2022, 2023, 2024, 2025, 2026, 2027]
        run_walk(seas, lambda g, cut, pri: fit_robust(g, cut, pri, rp, nu), f"t1_nu{int(nu)}" + ("" if len(sys.argv) <= 3 else "_" + "_".join(sys.argv[3:])) + ".parquet")
    elif c == "t4":
        t4(float(sys.argv[2]) if "." in sys.argv[2] else int(sys.argv[2]))
    elif c == "select":
        select()
    elif c == "screen":
        screen(sys.argv[2])
