"""RESEARCH ONLY (CBB-GSP-20261130): pre-registered comparison of a challenger with the incumbent and the CBBD close.

    gsp_compare.py <tag> [base=inc]   -> results/compare_<tag>.json
Paired per-game loss differences (challenger - base; negative = challenger better) with a date-block bootstrap
(2,000 reps, seed 20261130) 95% CI and one-sided p = P(boot diff >= 0). Market: margin = -close spread, total = close
O/U, team scores (T +/- M)/2, ML proportional de-vig; ATS / O/U at the close are scored against the market's own 0.5.
Subsets: ngp0-3, |close spread|>=12, conference, nonconference. Gates P1-P5 evaluated as declared in PROTOCOL.json."""
import json
import os
import sys

import numpy as np
import pandas as pd

from cbb_platform import config as C

OUT = __import__("pathlib").Path(__import__("os").environ.get("GSP_OUT", "work"))
RES = __import__("pathlib").Path(__import__("os").environ.get("GSP_RES", "results"))
REPS = int(os.environ.get("GSP_REPS", "2000"))


def ll(p, y):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def dec(a):
    return np.where(a > 0, 1 + a / 100, 1 + 100 / np.abs(a))


def boot(days, x):
    """x: per-game diff aligned with day codes. Returns point, lo, hi, p_one_sided(diff >= 0)."""
    x = np.asarray(x, float)
    ok = np.isfinite(x)
    x, days = x[ok], days[ok]
    if len(x) < 30:
        return None
    u, inv = np.unique(days, return_inverse=True)
    s = np.bincount(inv, x, len(u))
    n = np.bincount(inv, None, len(u))
    rng = np.random.default_rng(20261130)
    idx = rng.integers(0, len(u), (REPS, len(u)))
    reps = s[idx].sum(1) / n[idx].sum(1)
    lo, hi = np.percentile(reps, [2.5, 97.5])
    return {"d": float(x.mean()), "lo": float(lo), "hi": float(hi), "p": float((reps >= 0).mean()), "n": int(len(x))}


def calib(p, y):
    """Logit calibration (intercept, slope) by IRLS."""
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    X = np.c_[np.ones(len(p)), np.log(p / (1 - p))]
    b = np.zeros(2)
    for _ in range(25):
        mu = 1 / (1 + np.exp(-X @ b))
        W = mu * (1 - mu)
        b += np.linalg.solve(X.T @ (X * W[:, None]) + 1e-9 * np.eye(2), X.T @ (y - mu))
    return [float(b[0]), float(b[1])]


def frame(tag):
    s = pd.read_parquet(OUT / f"scored_{tag}.parquet")
    return s


def build(tag, base):
    G = pd.read_parquet(OUT / "games.parquet")
    LN = pd.read_parquet(OUT / "lines.parquet")
    inc = pd.read_parquet(OUT / "inc.parquet")[["game_id", "ngp"]]
    a, b = frame(tag), frame(base)
    d = a.merge(b, on="game_id", suffixes=("", "_b")).merge(G[["game_id", "season", "game_date_et", "home_pts", "away_pts",
                                                                  "conference_game"]], on="game_id")
    d = d.merge(inc, on="game_id", how="left").merge(LN[["game_id", "spread", "total", "hml", "aml"]], on="game_id", how="left")
    d["ym"], d["yt"] = d.home_pts - d.away_pts, d.home_pts + d.away_pts
    d["yhw"] = (d.ym > 0).astype(float)
    dh, da = dec(d.hml.fillna(100).to_numpy(float)), dec(d.aml.fillna(100).to_numpy(float))
    pm = (1 / dh) / (1 / dh + 1 / da)
    d["p_mkt"] = np.where(d.hml.notna() & d.aml.notna(), pm, np.nan)
    d["mk_m"], d["mk_t"] = -d["spread"], d["total"]
    return d


def losses(d, sfx):
    o = {}
    o["se_m"] = (d.ym - d["pm" + sfx]) ** 2
    o["se_t"] = (d.yt - d["pt" + sfx]) ** 2
    o["se_h"] = (d.home_pts - d["ph" + sfx]) ** 2
    o["se_a"] = (d.away_pts - d["pa" + sfx]) ** 2
    o["ae_m"] = (d.ym - d["pm" + sfx]).abs()
    o["ae_t"] = (d.yt - d["pt" + sfx]).abs()
    for k in ("crps_m", "crps_t", "crps_h", "crps_a"):
        o[k] = d[k + sfx]
    o["ll_ml"] = ll(d["p_home" + sfx], d.yhw)
    o["br_ml"] = (d["p_home" + sfx] - d.yhw) ** 2
    ats = d.spread.notna() & ~d.push_ats.fillna(False).astype(bool)
    ou = d.total.notna() & ~d.push_ou.fillna(False).astype(bool)
    o["ll_ats"] = np.where(ats, ll(d["p_cover" + sfx].fillna(.5), d.y_cover.fillna(0)), np.nan)
    o["ll_ou"] = np.where(ou, ll(d["p_over" + sfx].fillna(.5), d.y_over.fillna(0)), np.nan)
    return pd.DataFrame(o, index=d.index)


def market_losses(d):
    T, M = d.total, -d.spread
    o = {"se_m": (d.ym - M) ** 2, "se_t": (d.yt - T) ** 2, "se_h": (d.home_pts - (T + M) / 2) ** 2,
         "se_a": (d.away_pts - (T - M) / 2) ** 2, "ae_m": (d.ym - M).abs(), "ae_t": (d.yt - T).abs(),
         "ll_ml": ll(d.p_mkt, d.yhw), "br_ml": (d.p_mkt - d.yhw) ** 2}
    ats = d.spread.notna() & ~d.push_ats.fillna(False).astype(bool)
    ou = d.total.notna() & ~d.push_ou.fillna(False).astype(bool)
    o["ll_ats"] = np.where(ats, np.log(2), np.nan)
    o["ll_ou"] = np.where(ou, np.log(2), np.nan)
    return pd.DataFrame(o, index=d.index)


KEYS = ["se_m", "se_t", "se_h", "se_a", "ae_m", "ae_t", "crps_m", "crps_t", "crps_h", "crps_a", "ll_ml", "br_ml", "ll_ats", "ll_ou"]
MKEYS = ["se_m", "se_t", "se_h", "se_a", "ae_m", "ae_t", "ll_ml", "br_ml", "ll_ats", "ll_ou"]


def season_block(h):
    days = pd.to_datetime(h.game_date_et).dt.strftime("%Y%m%d").astype(int).to_numpy()
    A, B = losses(h, ""), losses(h, "_b")
    out = {"n": int(len(h)), "vs_base": {k: boot(days, A[k] - B[k]) for k in KEYS},
           "level": {k: float(np.nanmean(A[k])) for k in KEYS}, "base_level": {k: float(np.nanmean(B[k])) for k in KEYS}}
    m = h.spread.notna() & h.total.notna()
    if m.sum() >= 30:
        hm = h[m]
        Am, Mk = losses(hm, ""), market_losses(hm)
        Bm = losses(hm, "_b")
        dm = days[m.to_numpy()]
        out["vs_close"] = {k: boot(dm, Am[k] - Mk[k]) for k in MKEYS if Mk[k].notna().sum() >= 30}
        out["base_vs_close"] = {k: boot(dm, Bm[k] - Mk[k]) for k in MKEYS if Mk[k].notna().sum() >= 30}
        out["close_level"] = {k: float(np.nanmean(Mk[k])) for k in MKEYS}
        q = hm.dropna(subset=["p_mkt"])
        out["encompass_margin"] = list(np.linalg.lstsq(np.c_[np.ones(len(hm)), hm.pm, -hm.spread], hm.ym, rcond=None)[0][1:])
        out["encompass_total"] = list(np.linalg.lstsq(np.c_[np.ones(len(hm)), hm.pt, hm.total], hm.yt, rcond=None)[0][1:])
        a = hm[~hm.push_ats.fillna(False).astype(bool)]
        u = hm[~hm.push_ou.fillna(False).astype(bool)]
        out["calibration"] = {"ml": calib(h.p_home, h.yhw), "ml_base": calib(h.p_home_b, h.yhw),
                              "ml_market": calib(q.p_mkt, q.yhw) if len(q) > 30 else None,
                              "ats": calib(a.p_cover, a.y_cover), "ats_base": calib(a.p_cover_b, a.y_cover),
                              "ou": calib(u.p_over, u.y_over), "ou_base": calib(u.p_over_b, u.y_over)}
        out["ats_hit"] = float(((a.p_cover > .5) == (a.y_cover > .5)).mean())
        out["ou_hit"] = float(((u.p_over > .5) == (u.y_over > .5)).mean())
    out["coverage"] = {k: float(h[k].mean()) for k in ("in80_m", "in90_m", "in80_t", "in90_t")}
    out["coverage_base"] = {k: float(h[k + "_b"].mean()) for k in ("in80_m", "in90_m", "in80_t", "in90_t")}
    out["bias"] = {"m": float((h.ym - h.pm).mean()), "t": float((h.yt - h.pt).mean()),
                   "m_base": float((h.ym - h.pm_b).mean()), "t_base": float((h.yt - h.pt_b).mean())}
    return out


def subsets(h):
    sub = {"ngp0-3": h.ngp <= 3, "spread12+": h.spread.abs() >= 12, "conference": h.conference_game.fillna(False).astype(bool),
           "nonconference": ~h.conference_game.fillna(False).astype(bool)}
    out = {}
    for k, m in sub.items():
        x = h[m.fillna(False).to_numpy()]
        if len(x) < 30:
            continue
        days = pd.to_datetime(x.game_date_et).dt.strftime("%Y%m%d").astype(int).to_numpy()
        A, B = losses(x, ""), losses(x, "_b")
        out[k] = {kk: boot(days, A[kk] - B[kk]) for kk in ("se_m", "se_t", "crps_m", "crps_t", "ll_ml")}
    return out


def gates(R, primary):
    def ub(s, k):
        x = R.get(str(s), {}).get("vs_base", {}).get(k)
        return None if x is None else x["hi"]
    g = {}
    oth = {"se_m": "se_t", "se_t": "se_m"}
    P1 = all(ub(s, k) is not None and ub(s, k) < 0 for s in (2024, 2025) for k in primary)
    P1 &= all(ub(s, oth[k]) is not None and ub(s, oth[k]) <= 0.5 for s in (2024, 2025) for k in primary if oth[k] not in primary)
    g["P1"] = bool(P1)
    g["P2"] = all(ub(s, "ll_ml") <= 0.001 for s in (2024, 2025))
    g["P3"] = all(R[str(s)]["vs_base"][k]["d"] <= 0 for s in (2024, 2025) for k in ("crps_m", "crps_t"))
    g["P3_cov90_m"] = {s: R[str(s)]["coverage"]["in90_m"] for s in (2024, 2025)}
    g["P4"] = all(v[k]["d"] <= 1.0 for s in (2024, 2025) for v in R[str(s)]["subsets"].values() for k in ("se_m", "se_t") if v.get(k))
    g["P5"] = all(R["2027"]["vs_base"][k]["d"] <= 0 for k in ("se_m", "se_t")) if "2027" in R else None
    g["primary_p"] = {f"{s}:{k}": R[str(s)]["vs_base"][k]["p"] for s in (2024, 2025) for k in primary}
    mk = []
    for s in (2024, 2025):
        v = R[str(s)].get("vs_close", {})
        mk.append(any(v.get(k, {}).get("hi", 1) < 0 for k in ("se_m", "se_t", "ll_ml")))
    g["market_superiority"] = bool(all(mk) and any(R.get("2027", {}).get("vs_close", {}).get(k, {}).get("d", 1) < 0
                                                    for k in ("se_m", "se_t", "ll_ml")))
    return g


if __name__ == "__main__":
    tag = sys.argv[1]
    base = sys.argv[2] if len(sys.argv) > 2 else "inc"
    primary = (sys.argv[3] if len(sys.argv) > 3 else "se_m,se_t").split(",")
    d = build(tag, base)
    R = {}
    for s, h in d.groupby("season"):
        R[str(int(s))] = {**season_block(h), "subsets": subsets(h)}
    R["gates"] = gates(R, primary)
    json.dump(R, open(RES / f"compare_{tag}_vs_{base}.json", "w"), indent=1, default=float)
    for s in sorted(k for k in R if k.isdigit()):
        r = R[s]
        vb = r["vs_base"]
        f = lambda x: "  -  " if not x else f"{x['d']:+.3f}[{x['lo']:+.2f},{x['hi']:+.2f}]"  # noqa: E731
        print(s, r["n"], "vs", base, "seM", f(vb["se_m"]), "seT", f(vb["se_t"]), "crpsM", f(vb["crps_m"]), "crpsT", f(vb["crps_t"]),
              "llML", f(vb["ll_ml"]), "cov90m", round(r["coverage"]["in90_m"], 3))
        if "vs_close" in r:
            vc = r["vs_close"]
            print("     vs close: seM", f(vc.get("se_m")), "seT", f(vc.get("se_t")), "llML", f(vc.get("ll_ml")), "llATS", f(vc.get("ll_ats")),
                  "llOU", f(vc.get("ll_ou")), "| enc m", [round(x, 2) for x in r["encompass_margin"]], "t", [round(x, 2) for x in r["encompass_total"]])
    print("GATES", json.dumps(R["gates"]))
