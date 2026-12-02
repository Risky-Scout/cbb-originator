"""S14 WU6 game PMF optimization (PROTOCOL_S14_WU6.json). Droplet; production venv; read-only S12 GSP cache.

    s14_wu6.py prep               frame 2022-2027: incumbent means, poss_hat, ngp, sealed sd (verified vs inc_sd_*), close
    s14_wu6.py diag               mean vs dispersion diagnostics -> RES/wu6_diag.json
    s14_wu6.py fit                V6 bivariate Gaussian ML on 2022-2023 -> RES/wu6_fit.json
    s14_wu6.py score ARM SEASON   production-joint PMF scoring (inc | v6) -> WORK/w6_{ARM}_{SEASON}.parquet
    s14_wu6.py report             gate (a)-(e), calibration reproduction, market -> RES/wu6_report.json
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
from cbb_platform.game import params as GP  # noqa: E402
from cbb_platform.walkforward import config as WC  # noqa: E402

V = GP.game_model()["variance"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sealed_sd(et, n):
    s = et / 142.0
    sm = V["a_m"] * (1 + V["c_m"] * np.exp(-n / V["tau_m"])) * s ** V["k_m"]
    st = V["a_t"] * (1 + V["c_t"] * np.exp(-n / V["tau_t"])) * s ** V["k_t"]
    return sm, st


def ngp_pit(Gm, rows):
    """min over the two teams of season games knowable before the refit cutoff of the game date (production rule)."""
    out = {}
    for s, g in Gm.groupby("season"):
        r = rows[rows.season == s]
        long = pd.concat([g[["home", "knowable_at"]].rename(columns={"home": "t"}), g[["away", "knowable_at"]].rename(columns={"away": "t"})])
        kt = {t: np.sort(x.knowable_at.dt.as_unit("ns").astype("int64").to_numpy()) for t, x in long.groupby("t")}
        for d, day in r.groupby(r.game_date_et.dt.date):
            cut = pd.Timestamp(WC.refit_cutoff(d)).as_unit("ns").value
            for gid, h, a in zip(day.game_id, day.home, day.away):
                nh = int(np.searchsorted(kt.get(h, np.array([], np.int64)), cut, "left"))
                na = int(np.searchsorted(kt.get(a, np.array([], np.int64)), cut, "left"))
                out[gid] = min(nh, na)
    return out


def prep():
    Gm = pd.read_parquet(S12 / "games.parquet")
    h = pd.read_parquet(W / "inc_hist_poss.parquet").rename(columns={"poss": "poss_hat"})
    i = pd.read_parquet(S12 / "inc.parquet").rename(columns={"inc_home": "exp_home", "inc_away": "exp_away", "inc_poss": "poss_hat"})
    hist = h.merge(Gm[["game_id", "season", "game_date_et", "home", "away"]], on="game_id")
    hist = hist[hist.season.isin([2022, 2023])]
    ng = ngp_pit(Gm, hist); hist["ngp"] = hist.game_id.map(ng)
    # reproduction check of the games-played rule against the incumbent's own ngp (2024 rows of inc.parquet)
    i24 = i.merge(Gm[["game_id", "season", "game_date_et", "home", "away"]], on="game_id"); i24 = i24[i24.season == 2024]
    n24 = i24.game_id.map(ngp_pit(Gm, i24))
    ngp_check = {"rows_2024": int(len(i24)), "ngp_mismatch_2024": int((n24 != i24.ngp).sum()),
                 "share_ngp_le3_2022_2023": float((hist.ngp <= 3).mean())}
    log(ngp_check)
    if ngp_check["ngp_mismatch_2024"] or ngp_check["share_ngp_le3_2022_2023"] == 0:
        raise SystemExit("NGP_REPRODUCTION_FAILED")
    d = pd.concat([hist[["game_id", "exp_home", "exp_away", "poss_hat", "ngp"]],
                   i[["game_id", "exp_home", "exp_away", "poss_hat", "ngp", "inc_sd_m", "inc_sd_t"]]], ignore_index=True)
    d = d.merge(Gm[["game_id", "season", "game_date_et", "home_pts", "away_pts", "conference_game"]], on="game_id")
    d = d.merge(pd.read_parquet(S12 / "lines.parquet")[["game_id", "spread", "total", "hml", "aml"]], on="game_id", how="left")
    d["pm"], d["pt"] = d.exp_home - d.exp_away, d.exp_home + d.exp_away
    d["sd_m0"], d["sd_t0"] = sealed_sd(d.pt.to_numpy(), d.ngp.to_numpy(float))
    k = d.inc_sd_m.notna()
    chk = {"rows": int(len(d)), "by_season": d.groupby("season").size().to_dict(),
           "ngp_check": ngp_check, "sealed_sd_vs_inc_max_abs": float(max((d.sd_m0 - d.inc_sd_m)[k].abs().max(), (d.sd_t0 - d.inc_sd_t)[k].abs().max()))}
    log(chk)
    if chk["sealed_sd_vs_inc_max_abs"] > 1e-6:
        raise SystemExit("SEALED_SD_REPRODUCTION_FAILED")
    d.drop(columns=["inc_sd_m", "inc_sd_t"]).to_parquet(W / "w6_frame.parquet", index=False)
    json.dump(chk, open(RES / "wu6_prep.json", "w"), indent=1, default=str)


def frame():
    return pd.read_parquet(W / "w6_frame.parquet")


def diag():
    d = frame(); out = {}
    for s, x in d.groupby("season"):
        rm, rt = (x.home_pts - x.away_pts) - x.pm, (x.home_pts + x.away_pts) - x.pt
        rh, ra = x.home_pts - x.exp_home, x.away_pts - x.exp_away
        o = {"n": int(len(x)), "bias": {"margin": float(rm.mean()), "total": float(rt.mean()), "home": float(rh.mean()), "away": float(ra.mean())},
             "rmse": {"margin": float(np.sqrt((rm ** 2).mean())), "total": float(np.sqrt((rt ** 2).mean()))},
             "z2": {"margin": float((rm ** 2 / x.sd_m0 ** 2).mean()), "total": float((rt ** 2 / x.sd_t0 ** 2).mean())},
             "resid_corr_mt": float(np.corrcoef(rm, rt)[0, 1]), "bands": {}}
        bands = {"ngp": pd.cut(x.ngp, [-1, 3, 10, 999], labels=["0-3", "4-10", "11+"]),
                 "abs_pm": pd.cut(x.pm.abs(), [-1, 5, 12, 999], labels=["<5", "5-12", ">=12"]),
                 "poss_tercile": pd.qcut(x.poss_hat, 3, labels=["low", "mid", "high"])}
        for bn, b in bands.items():
            o["bands"][bn] = {str(l): {"n": int((b == l).sum()), "bias_m": float(rm[b == l].mean()), "bias_t": float(rt[b == l].mean()),
                                       "z2_m": float((rm ** 2 / x.sd_m0 ** 2)[b == l].mean()), "z2_t": float((rt ** 2 / x.sd_t0 ** 2)[b == l].mean())}
                              for l in b.cat.categories}
        out[str(s)] = o
    json.dump(out, open(RES / "wu6_diag.json", "w"), indent=1)
    log(json.dumps({s: {"z2": v["z2"], "bias": v["bias"]} for s, v in out.items()}))


C1 = None


def v6_params(x, th, c1):
    a = x.pm.abs().to_numpy() / 10.0 - c1; p = (x.poss_hat.to_numpy() - 68.0) / 10.0
    sm = x.sd_m0.to_numpy() * np.exp(th[0] * a + th[1] * p)
    st = x.sd_t0.to_numpy() * np.exp(th[2] * a + th[3] * p)
    rho = np.tanh(th[4] + th[5] * x.pm.to_numpy() / 10.0)
    return sm, st, rho


def nll(th, x, c1):
    sm, st, rho = v6_params(x, th, c1)
    u = ((x.home_pts - x.away_pts) - x.pm).to_numpy() / sm; v = ((x.home_pts + x.away_pts) - x.pt).to_numpy() / st
    q = (u ** 2 - 2 * rho * u * v + v ** 2) / (1 - rho ** 2)
    return float(np.mean(np.log(sm) + np.log(st) + 0.5 * np.log(1 - rho ** 2) + 0.5 * q))


def num_grad(f, th, h=1e-5):
    g = np.zeros_like(th)
    for i in range(len(th)):
        e = np.zeros_like(th); e[i] = h; g[i] = (f(th + e) - f(th - e)) / (2 * h)
    return g


def fit():
    d = frame(); x = d[d.season.isin([2022, 2023])].reset_index(drop=True)
    c1 = float((x.pm.abs() / 10.0).mean())
    f = lambda th: nll(th, x, c1)                       # noqa: E731
    th = np.array([0, 0, 0, 0, np.arctanh(V["rho_mt"]), 0.0]); f0 = f(th)
    # damped Newton with numerical Hessian (6 parameters; deterministic)
    for it in range(50):
        g = num_grad(f, th)
        Hm = np.array([num_grad(lambda t: num_grad(f, t)[j], th, 1e-4) for j in range(6)])
        Hm = (Hm + Hm.T) / 2 + 1e-8 * np.eye(6)
        step = np.linalg.solve(Hm, g); s = 1.0
        while f(th - s * step) > f(th) and s > 1e-4:
            s /= 2
        th = th - s * step
        if np.abs(g).max() < 1e-7:
            break
    Hm = np.array([num_grad(lambda t: num_grad(f, t)[j], th, 1e-4) for j in range(6)])
    se = np.sqrt(np.diag(np.linalg.inv((Hm + Hm.T) / 2)) / len(x))
    names = ["b_m_absPM", "b_m_poss", "b_t_absPM", "b_t_poss", "r0", "r1_pm"]
    out = {"c1": c1, "theta": dict(zip(names, th.tolist())), "se": dict(zip(names, se.tolist())), "n": len(x),
           "nll_sealed_rho_const": f0, "nll_v6": f(th), "iterations": it + 1, "max_grad": float(np.abs(num_grad(f, th)).max())}
    json.dump(out, open(RES / "wu6_fit.json", "w"), indent=1); log(out)


def score(arm, season, k=0, n=1):
    import s12_gsp_score as SC
    d = frame(); x = d[d.season == int(season)].reset_index(drop=True)
    x = x.iloc[np.array_split(np.arange(len(x)), n)[k]].reset_index(drop=True)
    if arm == "inc":
        sm, st, rho = x.sd_m0.to_numpy(), x.sd_t0.to_numpy(), np.full(len(x), V["rho_mt"])
    else:
        f = json.load(open(RES / "wu6_fit.json")); sm, st, rho = v6_params(x, np.array(list(f["theta"].values())), f["c1"])
    pred = pd.DataFrame({"game_id": x.game_id, "exp_home": x.exp_home, "exp_away": x.exp_away, "sd_m": sm, "sd_t": st, "rho": rho})
    t = time.time(); s = SC.score(pred, workers=1)
    s.to_parquet(W / f"w6_{arm}_{season}.part{k}of{n}.parquet", index=False); log("scored", arm, season, k, n, len(s), round(time.time() - t, 1), "s")


def boot(days, x, reps=2000):
    x = np.asarray(x, float); ok = np.isfinite(x); x, days = x[ok], days[ok]
    if len(x) < 30:
        return None
    u, inv = np.unique(days, return_inverse=True)
    s, n = np.bincount(inv, x, len(u)), np.bincount(inv, None, len(u))
    idx = np.random.default_rng(20261130).integers(0, len(u), (reps, len(u)))
    r = s[idx].sum(1) / n[idx].sum(1)
    lo, hi = np.percentile(r, [2.5, 97.5])
    return {"d": float(x.mean()), "lo": float(lo), "hi": float(hi), "n": int(len(x))}


def ll(p, y):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def calib(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4); X = np.column_stack([np.ones(len(p)), np.log(p / (1 - p))]); b = np.zeros(2)
    for _ in range(50):
        m = 1 / (1 + np.exp(-X @ b)); Hh = X.T @ (X * (m * (1 - m))[:, None]); b += np.linalg.solve(Hh, X.T @ (y - m))
    return {"intercept": float(b[0]), "slope": float(b[1]), "n": int(len(p))}


def report():
    d = frame(); out = {"seasons": {}}
    for season in (2024, 2025, 2027):
        fi, fv = sorted(W.glob(f"w6_inc_{season}.part*of4.parquet")), sorted(W.glob(f"w6_v6_{season}.part*of4.parquet"))
        if len(fi) != 4 or len(fv) != 4:
            raise SystemExit(f"missing score chunks for {season}")
        a = pd.concat(map(pd.read_parquet, fi), ignore_index=True); b = pd.concat(map(pd.read_parquet, fv), ignore_index=True)
        m = a.merge(b, on="game_id", suffixes=("_i", "_v")).merge(d[["game_id", "game_date_et", "home_pts", "away_pts", "spread", "total"]], on="game_id")
        dd = m.game_date_et.dt.date.astype(str).to_numpy(); yh = (m.home_pts > m.away_pts).astype(float).to_numpy()
        r = {"n": int(len(m)),
             "crps_m": boot(dd, m.crps_m_v - m.crps_m_i), "crps_t": boot(dd, m.crps_t_v - m.crps_t_i),
             "crps_h": boot(dd, m.crps_h_v - m.crps_h_i), "crps_a": boot(dd, m.crps_a_v - m.crps_a_i),
             "ml_logloss": boot(dd, ll(m.p_home_v, yh) - ll(m.p_home_i, yh)),
             "cov90": {"margin_inc": float(m.in90_m_i.mean()), "margin_v6": float(m.in90_m_v.mean()),
                       "total_inc": float(m.in90_t_i.mean()), "total_v6": float(m.in90_t_v.mean())},
             "cov80": {"margin_inc": float(m.in80_m_i.mean()), "margin_v6": float(m.in80_m_v.mean()),
                       "total_inc": float(m.in80_t_i.mean()), "total_v6": float(m.in80_t_v.mean())},
             "levels": {"crps_m_inc": float(m.crps_m_i.mean()), "crps_t_inc": float(m.crps_t_i.mean())}}
        if "p_cover_i" in m:
            k = m.p_cover_i.notna() & ~m.push_ats_i.fillna(True).astype(bool)
            yc = m.y_cover_i[k].to_numpy()
            r["ats_brier"] = boot(dd[k.to_numpy()], (m.p_cover_v[k] - yc) ** 2 - (m.p_cover_i[k] - yc) ** 2)
            r["calib_ats_inc"] = calib(m.p_cover_i[k], yc); r["calib_ats_v6"] = calib(m.p_cover_v[k], yc)
        if "p_over_i" in m:
            k = m.p_over_i.notna() & ~m.push_ou_i.fillna(True).astype(bool)
            yo = m.y_over_i[k].to_numpy()
            r["ou_brier"] = boot(dd[k.to_numpy()], (m.p_over_v[k] - yo) ** 2 - (m.p_over_i[k] - yo) ** 2)
            r["calib_ou_inc"] = calib(m.p_over_i[k], yo); r["calib_ou_v6"] = calib(m.p_over_v[k], yo)
        out["seasons"][str(season)] = r
    S = out["seasons"]
    g = {}
    for s in ("2024", "2025"):
        x = S[s]
        g[s] = {"a": x["crps_m"]["hi"] <= 0 and x["crps_t"]["hi"] <= 0 and min(x["crps_m"]["hi"], x["crps_t"]["hi"]) < 0,
                "b": x["ml_logloss"]["hi"] <= 0.001,
                "c": x.get("ats_brier", {"hi": 0})["hi"] <= 0.001 and x.get("ou_brier", {"hi": 0})["hi"] <= 0.001,
                "d": all(0.87 <= x["cov90"][k] <= 0.93 for k in ("margin_v6", "total_v6"))}
    g["e_2027"] = bool(S["2027"]["crps_m"]["d"] <= 0 and S["2027"]["crps_t"]["d"] <= 0) if "2027" in S else None
    out["gate"] = g; out["pass"] = bool(all(all(v.values()) for k, v in g.items() if k in ("2024", "2025")) and g["e_2027"])
    json.dump(out, open(RES / "wu6_report.json", "w"), indent=1, default=float)
    log("gate", json.dumps(g), "PASS" if out["pass"] else "FAIL")
    log(json.dumps({s: {k: (round(v[k]["d"], 4), round(v[k]["hi"], 4)) for k in ("crps_m", "crps_t", "ml_logloss")} for s, v in S.items()}))


if __name__ == "__main__":
    c = sys.argv[1]
    {"prep": prep, "diag": diag, "fit": fit, "score": lambda: score(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])), "report": report}[c]()
