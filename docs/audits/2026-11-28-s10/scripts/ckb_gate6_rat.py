"""S10 Checkpoint B / Gate 6 G6_RAT (PROTOCOL_CHECKPOINT_B.json gate6.G6_RAT): bounded grid of the in-season rating
updater hyperparameters, selected on the 2024 + 2025 point-in-time walk-forward, evaluated on 2026-27 live development.
Production code paths only (game.ratings.fit / predict, walkforward.config.refit_cutoff, game.forecast.prior /
season_games); Gaussian proxy scoring with the sealed variance law.
    ckb_gate6_rat.py grid OUT_JSON       (selection on 2024 + 2025)
    ckb_gate6_rat.py eval OUT_JSON       (2027: selected vs sealed)
"""
import itertools, json, sys
from pathlib import Path
import duckdb, numpy as np, pandas as pd
from scipy.stats import norm
from cbb_platform.game import forecast as GF, params as GP, ratings as GR
from cbb_platform.game.research import backtest as BT
from cbb_platform.walkforward import config as WC

D = Path("data/qa/large/game_20261125"); WORK = Path("data/qa/large/s10_work/ckb/g6"); WORK.mkdir(parents=True, exist_ok=True)
gm = GP.game_model(); V = gm["variance"]
BASE = {k: gm["ratings"][k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry", "lam_league", "carry_level", "carry_pace")}
GRID = [dict(tau_days=t, lam_off=l, lam_def=l, lam_pace=p) for t, l, p in itertools.product((60, 100, 150, 250, 400), (2, 3.5, 5, 8, 12), (1, 2, 4))]


def walk(g, pri, rp):
    rows = []
    for d, day in g.groupby(g["game_date_et"].dt.date):
        cut = pd.Timestamp(WC.refit_cutoff(d))
        day = day[day["tip_utc"] >= cut]
        if not len(day):
            continue
        r = GR.fit(g, cut, pri, rp)
        pr = r.predict(day["home"].to_numpy(), day["away"].to_numpy(), day["neutral"].to_numpy())
        k = g[g.knowable_at < cut]; c = pd.concat([k.home, k.away]).value_counts()
        out = day[["game_id", "season", "home_pts", "away_pts"]].reset_index(drop=True)
        out["eh"], out["ea"] = pr["exp_home"].to_numpy(), pr["exp_away"].to_numpy()
        out["ngp"] = np.minimum(day.home.map(c).fillna(0).to_numpy(), day.away.map(c).fillna(0).to_numpy())
        rows.append(out)
    return pd.concat(rows, ignore_index=True)


def crps_rows(P):
    et = P["eh"] + P["ea"]; n = P["ngp"].to_numpy(float)
    sm = V["a_m"] * (1 + V["c_m"] * np.exp(-n / V["tau_m"])) * (et / 142.0) ** V["k_m"]
    st = V["a_t"] * (1 + V["c_t"] * np.exp(-n / V["tau_t"])) * (et / 142.0) ** V["k_t"]
    out = {}
    for nm, y, mu, s in (("m", P["home_pts"] - P["away_pts"], P["eh"] - P["ea"], sm), ("t", P["home_pts"] + P["away_pts"], et, st)):
        z = (y - mu) / s
        out[nm] = (s * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi))).to_numpy()
        out[nm + "_mu"], out[nm + "_s"] = mu.to_numpy(), np.asarray(s)
    return out


def rparams(cfg):
    return GR.RatingParams(**{**BASE, **cfg})


cmd, outp = sys.argv[1], sys.argv[2]
if cmd == "grid":
    con = duckdb.connect("data/lockbox_2025_26/canonical/cbb.duckdb", read_only=True); hist = GR.games_frame(con, (2013, 2026)); con.close()
    res = []
    for i, cfg in enumerate([{}] + GRID):
        rp = rparams(cfg)
        chain = BT.prior_chain(hist, gm["ratings"]["prior_chain_first_season"], 2025, rp)
        P = pd.concat([walk(hist[hist.season == s], chain[s], rp) for s in (2024, 2025)], ignore_index=True)
        c = crps_rows(P)
        res.append({"cfg": cfg or "SEALED", "crps_m": float(c["m"].mean()), "crps_t": float(c["t"].mean()), "obj": float(c["m"].mean() + c["t"].mean()), "n": int(len(P))})
        print(i, res[-1], flush=True)
    best = min(res[1:], key=lambda r: r["obj"])
    json.dump({"sealed": res[0], "selected": best, "grid": res}, open(outp, "w"), indent=1)
    print("SELECTED", best, "SEALED", res[0])
if cmd == "eval":
    sel = json.load(open(sys.argv[3]))["selected"]["cfg"]
    g27 = GF.season_games(D / "increment.duckdb", 2027); pri = GF.prior(2027)
    A, B = walk(g27, pri, rparams({})), walk(g27, pri, rparams(sel))
    assert (A["game_id"].to_numpy() == B["game_id"].to_numpy()).all()
    ca, cb = crps_rows(A), crps_rows(B)
    g = pd.factorize(A["game_id"])[0]; G = g.max() + 1
    W = np.random.default_rng(20261129).multinomial(G, np.full(G, 1 / G), size=1000).astype(float)

    def boot(v, m=None):
        m = np.ones(len(v), bool) if m is None else m
        bb = (W @ np.bincount(g, np.where(m, v, 0), G)) / np.maximum(W @ np.bincount(g, m.astype(float), G), 1e-12)
        return [float(v[m].mean()), float(np.quantile(bb, .025)), float(np.quantile(bb, .975))]

    r = {"selected_cfg": sel, "n": int(len(A)), "margin_crps": boot(cb["m"] - ca["m"]), "total_crps": boot(cb["t"] - ca["t"]),
         "levels": {"sealed": [float(ca["m"].mean()), float(ca["t"].mean())], "selected": [float(cb["m"].mean()), float(cb["t"].mean())]},
         "rmse_margin": [float(np.sqrt(((A.home_pts - A.away_pts) - ca["m_mu"]) ** 2).mean() ** .5 if False else np.sqrt((((A.home_pts - A.away_pts) - ca["m_mu"]) ** 2).mean())),
                         float(np.sqrt((((B.home_pts - B.away_pts) - cb["m_mu"]) ** 2).mean()))]}
    s = pd.read_parquet(D / "g1_TP1P.parquet")[["game_id", "close_spread", "y_cover", "push_ats", "close_total", "y_over", "push_ou"]]
    m = A[["game_id"]].merge(s, on="game_id", how="left")
    for nm, line, y, push, key, sign in (("spread", "close_spread", "y_cover", "push_ats", "m", -1), ("total_ou", "close_total", "y_over", "push_ou", "t", 1)):
        L = m[line].to_numpy(float); yy = m[y].to_numpy(float); ok = np.isfinite(L) & np.isfinite(yy) & ~m[push].fillna(True).to_numpy(bool)
        pa = 1 - norm.cdf((sign * L - ca[key + "_mu"]) / ca[key + "_s"]); pb = 1 - norm.cdf((sign * L - cb[key + "_mu"]) / cb[key + "_s"])
        r[f"{nm}_brier"] = boot((pb - yy) ** 2 - (pa - yy) ** 2, ok); r[f"{nm}_n"] = int(ok.sum())
    mc, tc = r["margin_crps"], r["total_crps"]
    r["ACCEPT_G6_RAT"] = bool(mc[2] <= 0 and tc[2] <= 0 and (mc[2] < 0 or tc[2] < 0) and r["spread_brier"][1] <= 0 and r["total_ou_brier"][1] <= 0)
    json.dump(r, open(outp, "w"), indent=1); print(json.dumps(r, indent=0))
