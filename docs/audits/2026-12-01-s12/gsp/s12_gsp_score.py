"""RESEARCH ONLY (CBB-GSP-20261130): score any model's game predictions with the PRODUCTION GameJointPMF
(joint.build with the sealed endgame/OT kernel) so every model is mapped to probabilities identically.

    gsp_score.py <tag>     reads pred_<tag>.parquet (game_id, exp_home, exp_away, sd_m, sd_t, rho)
                           writes scored_<tag>.parquet
Per game: PMF means, CRPS (margin, total, home, away), 80/90% central-interval hits, P(home win), and at the CBBD close
P(home cover), P(over) with pushes flagged. Two worker processes."""
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd

from cbb_platform import config as C
from cbb_platform.game import joint as J, markets as GM, model as GMod, params as GP

OUT = __import__("pathlib").Path(__import__("os").environ.get("GSP_OUT", "work"))


def _crps(vals, p, y):
    c = np.cumsum(p)
    return float(((c - (vals >= y)) ** 2).sum())


def _hit(vals, p, y, q):
    c = np.cumsum(p)
    lo = vals[min(np.searchsorted(c, (1 - q) / 2), len(vals) - 1)]
    hi = vals[min(np.searchsorted(c, 1 - (1 - q) / 2), len(vals) - 1)]
    return bool(lo <= y <= hi)


def nan(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def score_rows(rows):
    eot = GP.endgame_ot()
    out = []
    for r in rows:
        t = J.Targets(float(r["exp_home"]), float(r["exp_away"]), float(r["sd_m"]), float(r["sd_t"]), float(r["rho"]))
        g = GMod.build(t, eot)
        d = GM.Dist(g)
        mv, mp = g.margin()
        tv, tp = g.total()
        hv, hp = g.home()
        av, ap = g.away()
        ym, yt = r["home_pts"] - r["away_pts"], r["home_pts"] + r["away_pts"]
        rec = {"game_id": r["game_id"], "pm": float(mv @ mp), "pt": float(tv @ tp), "ph": float(hv @ hp), "pa": float(av @ ap),
               "crps_m": _crps(mv, mp, ym), "crps_t": _crps(tv, tp, yt), "crps_h": _crps(hv, hp, r["home_pts"]),
               "crps_a": _crps(av, ap, r["away_pts"]), "p_home": d.p_gt("M", 0),
               "in80_m": _hit(mv, mp, ym, .8), "in90_m": _hit(mv, mp, ym, .9), "in80_t": _hit(tv, tp, yt, .8),
               "in90_t": _hit(tv, tp, yt, .9)}
        if not nan(r.get("spread")):
            w, l, u = GM.side_probs(d, "SPREAD", "HOME", float(r["spread"]))
            rec.update(p_cover=GM.model_prob(w, u), push_ats=bool(ym + r["spread"] == 0), y_cover=float(ym + r["spread"] > 0))
        if not nan(r.get("total")):
            w, l, u = GM.side_probs(d, "GAME_TOTAL", "OVER", float(r["total"]))
            rec.update(p_over=GM.model_prob(w, u), push_ou=bool(yt == r["total"]), y_over=float(yt > r["total"]))
        out.append(rec)
    return out


def score(pred: pd.DataFrame, workers: int = int(os.environ.get("GSP_WORKERS", "1"))) -> pd.DataFrame:
    G = pd.read_parquet(OUT / "games.parquet")[["game_id", "home_pts", "away_pts"]]
    LN = pd.read_parquet(OUT / "lines.parquet")[["game_id", "spread", "total"]]
    df = pred.merge(G, on="game_id").merge(LN, on="game_id", how="left")
    recs = df.to_dict(orient="records")
    with ProcessPoolExecutor(workers) as ex:
        res = [r for part in ex.map(score_rows, [recs[i::workers] for i in range(workers)]) for r in part]
    return pd.DataFrame(res)


if __name__ == "__main__":
    tag = sys.argv[1]
    s = score(pd.read_parquet(OUT / f"pred_{tag}.parquet"))
    s.to_parquet(OUT / f"scored_{tag}.parquet")
    print(tag, len(s))
