"""Final game candidate T1C (docs/audits/2026-12-03-final/PROTOCOL_FINAL_GAME_T1C.json, 0ff51cb): WU1-C totals-only with
the incumbent margin. Droplet, production venv, read-only on production and the S12 GSP cache; writes S14_WORK / S14_RES.

    final_t1c.py build          gwork/f_t1c.parquet from the frozen WU1-C predictions + incumbent margin (+ identity checks)
    final_t1c.py pmf SEASON K N production joint PMF (game model 1.3.0 pathway) for incumbent and T1C on chunk K of N
    final_t1c.py gate           development gate D from s14f_eval_t1c.json + the PMF results -> results/final_t1c_gate.json
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import s14f_game as F  # noqa: E402
from cbb_platform.game import forecast as GF, model as GMod, params as GP  # noqa: E402

W, RES, S12, SG = F.W, F.RES, F.S12, F.SG
log = F.log


def build():
    I = pd.read_parquet(S12 / "inc.parquet"); C = pd.read_parquet(W / "f_wu1c.parquet")
    d = I.merge(C, on="game_id", how="inner")
    T = d.exp_home + d.exp_away; M = d.inc_home - d.inc_away
    o = pd.DataFrame({"game_id": d.game_id, "exp_home": (T + M) / 2, "exp_away": (T - M) / 2})
    chk = {"rows_inc": len(I), "rows_t1c": len(o),
           "max_abs_margin_minus_incumbent": float(((o.exp_home - o.exp_away) - M).abs().max()),
           "max_abs_total_minus_wu1c": float(((o.exp_home + o.exp_away) - T).abs().max()),
           "mean_delta_total": float((T - (d.inc_home + d.inc_away)).mean()), "sd_delta_total": float((T - (d.inc_home + d.inc_away)).std())}
    assert chk["max_abs_margin_minus_incumbent"] < 1e-9 and chk["max_abs_total_minus_wu1c"] < 1e-9
    o.to_parquet(W / "f_t1c.parquet", index=False)
    json.dump(chk, open(RES / "final_t1c_build.json", "w"), indent=1); log(json.dumps(chk))


def crps_d(v, p, y):
    F_ = np.cumsum(p); lo = int(v[0])
    s = float(((F_ - (v >= y)) ** 2).sum())
    return s + (lo - y if y < lo else 0)


def score(g, ym, yt, sp, tl):
    mv, mp = g.margin(); tv, tp = g.total()
    pw = float(mp[mv > 0].sum()) / max(float(mp[mv != 0].sum()), 1e-12)
    r = {"p_home": pw, "crps_m": crps_d(mv, mp, ym), "crps_t": crps_d(tv, tp, yt), "tie": float(g.tie_mass())}
    if np.isfinite(sp):
        x = mv + sp; w, pu = float(mp[x > 0].sum()), float(mp[x == 0].sum()); r["p_cover"] = w / max(1 - pu, 1e-12)
    if np.isfinite(tl):
        x = tv - tl; w, pu = float(tp[x > 0].sum()), float(tp[x == 0].sum()); r["p_over"] = w / max(1 - pu, 1e-12)
    return r


def pmf(season, k, n):
    gm = GP.game_model(); eot = GP.endgame_ot()
    v = GMod.VarianceParams(**gm["variance"]); adj = GMod.AdjustParams(**gm["adjust"])
    G = SG.G()[["game_id", "season", "game_date_et", "home_pts", "away_pts"]]
    I = pd.read_parquet(S12 / "inc.parquet"); C = pd.read_parquet(W / "f_t1c.parquet")
    L = pd.read_parquet(S12 / "lines.parquet")[["game_id", "spread", "total"]]
    d = I.merge(C, on="game_id").merge(G, on="game_id").merge(L, on="game_id", how="left")
    d = d[d.season == season].sort_values("game_id").reset_index(drop=True)
    d = d.iloc[np.array_split(np.arange(len(d)), n)[k]]
    rows, bad, t0 = [], [], time.time()
    for x in d.itertuples():
        ym, yt = x.home_pts - x.away_pts, x.home_pts + x.away_pts
        rec = {"game_id": x.game_id, "date": str(x.game_date_et.date()), "ym": ym, "yt": yt, "spread": x.spread, "total": x.total}
        for tag, h, a in (("i", x.inc_home, x.inc_away), ("c", x.exp_home, x.exp_away)):
            t = GMod.targets(float(h), float(a), float(x.ngp), v, adj)
            g = GF.canonical(GMod.build(t, eot)); coh = GF.GM.coherence(g)
            if not coh["COHERENT"]:
                bad.append({"game_id": x.game_id, "arm": tag}); continue
            for kk, vv in score(g, ym, yt, float(x.spread), float(x.total)).items():
                rec[f"{kk}_{tag}"] = vv
        rows.append(rec)
    o = pd.DataFrame(rows); o.to_parquet(W / f"final_t1c_pmf_{season}_{k}of{n}.parquet", index=False)
    rep = {"season": season, "chunk": [k, n], "games": len(o), "incoherent": bad, "sec": round(time.time() - t0, 1)}
    json.dump(rep, open(RES / f"final_t1c_pmf_{season}_{k}of{n}.json", "w"), indent=1); log(json.dumps(rep))


def pmf_metrics(o):
    win = np.where(o.ym == 0, np.nan, (o.ym > 0).astype(float)); eps = 1e-12
    ll = lambda p: -(win * np.log(np.clip(p, eps, 1 - eps)) + (1 - win) * np.log(np.clip(1 - p, eps, 1 - eps)))  # noqa: E731
    cov = np.where(o.ym + o.spread == 0, np.nan, (o.ym + o.spread > 0).astype(float))
    ovr = np.where(o.yt == o.total, np.nan, (o.yt > o.total).astype(float))
    X = {"dllML": ll(o.p_home_c) - ll(o.p_home_i), "dbrierML": (o.p_home_c - win) ** 2 - (o.p_home_i - win) ** 2,
         "dbrierATS": (o.p_cover_c - cov) ** 2 - (o.p_cover_i - cov) ** 2, "dbrierOU": (o.p_over_c - ovr) ** 2 - (o.p_over_i - ovr) ** 2,
         "dcrpsT_pmf": o.crps_t_c - o.crps_t_i, "dcrpsM_pmf": o.crps_m_c - o.crps_m_i}
    dd = o.date.to_numpy(); k = np.ones(len(o), bool)
    out = {m: F.bp(dd, k, np.asarray(x, float)) for m, x in X.items()}
    dp = (o.p_home_c - o.p_home_i).abs()
    out["abs_dP_home"] = {"mean": float(dp.mean()), "max": float(dp.max()), "q99": float(dp.quantile(.99))}
    out["n"] = len(o)
    return out


def gate():
    e = json.load(open(RES / "s14f_eval_t1c.json"))["seasons"]
    P = {}
    for s, files in (("2027", sorted(W.glob("final_t1c_pmf_2027_*.parquet"))), ("2025c0", sorted(W.glob("final_t1c_pmf_2025_0of4.parquet")))):
        P[s] = pmf_metrics(pd.concat([pd.read_parquet(f) for f in files], ignore_index=True))
    inc = [json.load(open(f))["incoherent"] for f in sorted(RES.glob("final_t1c_pmf_*.json"))]
    g = {"1_dseT_ub_lt0_2024_2025": all(e[s]["dseT"]["hi"] < 0 for s in ("2024", "2025")),
         "2_dcrpsT_point_le0_2024_2025_2027": all(e[s]["dcrpsT"]["d"] <= 0 for s in ("2024", "2025", "2027")),
         "3_pmf_ml_ats_ub_le_0.001": all(P[s][m]["hi"] <= 0.001 for s in P for m in ("dllML", "dbrierML", "dbrierATS")),
         "4_pmf_coherence_100pct": all(len(b) == 0 for b in inc),
         "5_protected_subsets_dseT_le1": all(v["dseT"] is None or v["dseT"] <= 1.0 for s in ("2024", "2025") for v in e[s]["subsets"].values())}
    out = {"gate_D": g, "pass": bool(all(g.values())), "pmf": P,
           "gaussian": {s: {m: e[s][m] for m in ("dseT", "dcrpsT", "dseH", "dseA", "dbrierOU") if e[s].get(m)} | {"total_bias": e[s]["total_bias"], "close_market": e[s].get("close_market")} for s in e}}
    json.dump(out, open(RES / "final_t1c_gate.json", "w"), indent=1, default=float); log(json.dumps({"gate_D": g, "pass": out["pass"]}))


if __name__ == "__main__":
    c = sys.argv[1]
    {"build": build, "pmf": lambda: pmf(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])), "gate": gate}[c]()
