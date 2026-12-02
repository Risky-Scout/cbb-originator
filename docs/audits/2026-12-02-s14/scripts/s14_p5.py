"""S14 P5 point-in-time shot-quality factors and estimation (PROTOCOL_S14_P5.json). numpy/pandas only.

    s14_p5.py fit      -> RES/p5_fit.json                 k_z (2023-2024 player-seasons), omega_P / omega_3 (2023-2024 games)
    s14_p5.py factors  -> WORK/p5_factor_F2025.parquet    per F2025 harness row: p5_fP, p5_f3 (applied, clipped)
Inputs: WORK/p5_pg.parquet (s14_extract), WORK/rows12_F2025.parquet (S12 harness rows, read-only link).
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

WORK = Path(os.environ.get("S14_WORK", "work")); RES = Path(os.environ.get("S14_RES", "results"))
Z = ("RIM", "SHORT2", "MID2", "CORNER3", "ABOVE3"); V = np.array([2, 2, 2, 3, 3], float); Z3 = (3, 4)
W_PREV, MIN_A_K, FGA_MIN, TPA_MIN, CLIP = 0.5, 50, 20.0, 10.0, (0.8, 1.25)
COLS = [f"a_{z}" for z in Z] + [f"m_{z}" for z in Z] + ["ftm", "minutes", "points", "three_pm"]


def load():
    d = pd.read_parquet(WORK / "p5_pg.parquet")
    d["tip"] = pd.to_datetime(d["tip"], utc=True); d["knowable_at"] = pd.to_datetime(d["knowable_at"], utc=True)
    return d


def league(d):
    g = d.groupby("season")[[f"a_{z}" for z in Z] + [f"m_{z}" for z in Z]].sum()
    return {int(s): np.array([r[f"m_{z}"] / r[f"a_{z}"] for z in Z]) for s, r in g.iterrows()}


def window(d, q):
    """Weighted point-in-time window sums for query rows q (player_id, season, tip): same-season games of the player with
    knowable_at < tip (weight 1) + all previous-season games of the player (weight W_PREV). Returns array (len(q), len(COLS))."""
    h = d[["player_id", "season", "knowable_at"] + COLS].copy()
    pid = pd.Index(pd.unique(pd.concat([h.player_id, q.player_id])))
    h["gk"] = pid.get_indexer(h.player_id).astype(np.int64) * 10000 + h.season.astype(np.int64)
    qk = pid.get_indexer(q.player_id).astype(np.int64) * 10000 + q.season.astype(np.int64).to_numpy()
    h = h.sort_values(["gk", "knowable_at"]).reset_index(drop=True)
    t_h = h.knowable_at.astype("int64").to_numpy() // 10**9; t_q = q.tip.astype("int64").to_numpy() // 10**9
    key_h = h.gk.to_numpy() * 10**10 + t_h
    X = h[COLS].to_numpy(float); C = np.vstack([np.zeros(len(COLS)), np.cumsum(X, 0)])
    start = np.searchsorted(key_h, qk * 10**10, "left"); end = np.searchsorted(key_h, qk * 10**10 + t_q, "left")
    cur = C[end] - C[start]
    tot = pd.DataFrame(X, columns=COLS).groupby(h.gk.to_numpy()).sum()
    prev = tot.reindex(qk - 1).fillna(0.0).to_numpy()
    return cur + W_PREV * prev


def factors_from(Wn, L, k):
    A, M = Wn[:, 0:5], Wn[:, 5:10]; F = Wn[:, 10]
    ph = (M + k[None] * L) / (A + k[None])
    xp, rp = F + (V * A * ph).sum(1), F + (V * M).sum(1)
    x3, r3 = (A[:, Z3] * ph[:, Z3]).sum(1), M[:, Z3].sum(1)
    fP = np.where((A.sum(1) >= FGA_MIN) & (rp > 0), xp / np.where(rp > 0, rp, 1), 1.0)
    f3 = np.where((A[:, Z3].sum(1) >= TPA_MIN) & (r3 > 0), x3 / np.where(r3 > 0, r3, 1), 1.0)
    return fP, f3, rp, r3


def golden(f, lo=0.0, hi=2.0, tol=1e-6):
    g = (np.sqrt(5) - 1) / 2; a, b = lo, hi; c, e = b - g * (b - a), a + g * (b - a); fc, fe = f(c), f(e)
    while b - a > tol:
        if fc < fe:
            b, e, fe = e, c, fc; c = b - g * (b - a); fc = f(c)
        else:
            a, c, fc = c, e, fe; e = a + g * (b - a); fe = f(e)
    return (a + b) / 2


def cmd_fit():
    d = load(); Ls = league(d)
    ps = d[d.season.isin([2023, 2024])].groupby(["season", "player_id"])[[f"a_{z}" for z in Z] + [f"m_{z}" for z in Z]].sum()
    k, kinfo = np.zeros(5), {}
    for j, z in enumerate(Z):
        A = ps[f"a_{z}"].to_numpy(float); M = ps[f"m_{z}"].to_numpy(float); sn = ps.index.get_level_values(0).to_numpy()
        m = A >= MIN_A_K
        Lr = np.array([Ls[int(s)][j] for s in sn[m]])
        r = M[m] / A[m]
        tau2 = float(np.var(r) - np.mean(Lr * (1 - Lr) / A[m])); Lb = float(Lr.mean())
        k[j] = Lb * (1 - Lb) / tau2 - 1 if tau2 > 0 else 1000.0
        kinfo[z] = {"k": float(k[j]), "tau2": tau2, "L_mean": Lb, "n_player_seasons": int(m.sum())}
    e = d[d.season.isin([2023, 2024]) & (d.minutes > 0)].reset_index(drop=True)
    Wn = window(d, e)
    L = np.vstack([Ls[int(s) - 1] for s in e.season])
    fP, f3, rp, r3 = factors_from(Wn, L, k)
    mw = Wn[:, 11]
    out = {"league_rates": {str(s): dict(zip(Z, map(float, v))) for s, v in Ls.items()}, "k": kinfo}
    for name, f, raw, y, amin in (("PTS", fP, rp, e.points.to_numpy(float), FGA_MIN), ("FG3M", f3, r3, e.three_pm.to_numpy(float), TPA_MIN)):
        att = Wn[:, 0:5].sum(1) if name == "PTS" else Wn[:, list(Z3)].sum(1)
        m = (att >= amin) & (raw > 0) & (mw > 0)
        base = e.minutes.to_numpy(float)[m] * raw[m] / mw[m]; lf = np.log(f[m]); yy = y[m]
        obj = lambda w: float(np.mean(base * np.exp(w * lf) - yy * (np.log(base) + w * lf)))
        w = golden(obj)
        out[f"omega_{name}"] = {"omega": w, "n": int(m.sum()), "dev_gain": obj(0.0) - obj(w), "obj_at_1": obj(1.0),
                                "f_sd": float(np.std(f[m])), "f_q": np.quantile(f[m], [.05, .5, .95]).tolist()}
    json.dump(out, open(RES / "p5_fit.json", "w"), indent=1)
    print(json.dumps({"k": {z: round(v["k"], 1) for z, v in kinfo.items()}, "omega_PTS": out["omega_PTS"], "omega_FG3M": out["omega_FG3M"]}))


def cmd_factors():
    d = load(); Ls = league(d); fit = json.load(open(RES / "p5_fit.json"))
    k = np.array([fit["k"][z]["k"] for z in Z])
    r = pd.read_parquet(WORK / "rows12_F2025.parquet", columns=["game_id", "team_id", "player_id", "tip"])
    r["tip"] = pd.to_datetime(r["tip"], utc=True); r["season"] = 2025
    Wn = window(d, r)
    fP, f3, _, _ = factors_from(Wn, np.tile(Ls[2024], (len(r), 1)), k)
    r["p5_fP"] = np.clip(fP ** fit["omega_PTS"]["omega"], *CLIP); r["p5_f3"] = np.clip(f3 ** fit["omega_FG3M"]["omega"], *CLIP)
    r[["game_id", "team_id", "player_id", "p5_fP", "p5_f3"]].to_parquet(WORK / "p5_factor_F2025.parquet", index=False)
    hit = d[d.season == 2025].player_id.isin(r.player_id).mean()
    s = {c: {"mean": float(r[c].mean()), "sd": float(r[c].std()), "share_ne_1": float((r[c] != 1).mean()),
             "q": r[c].quantile([.05, .5, .95]).tolist()} for c in ("p5_fP", "p5_f3")}
    s["rows"] = len(r); s["p5_pg_2025_players_in_harness_share"] = float(hit)
    json.dump(s, open(RES / "p5_factor_summary_F2025.json", "w"), indent=1)
    print(json.dumps(s))


if __name__ == "__main__":
    {"fit": cmd_fit, "factors": cmd_factors}[sys.argv[1]]()
