#!/usr/bin/env python3
"""MRD-P0 — market-advantage decomposition (directive docs/operations/CBB_MARKET_RELATIVE_DEFICIT_CORRECTION.md §5).

Read-only over production receipts. Writes only under $MRD_OUT. No model, no refit, no new data.

Populations
  GAME_FULL      every ELIGIBLE paired game offer frozen at cutoff (GAME_CANDIDATE_OFFERS, 2026-11-21 onward),
                 one row per two-way pair (HOME / OVER side; Brier and log loss are side-symmetric).
  GAME_OFFICIAL  GAME_MARKET_EVALUATION rows (best offer per game x market type = Game_Performance population).
  GAME_CLOSE     closing quotes (last capture strictly before tip, within 30 min; production GQ.closing rule),
                 same-book de-vig pair, priced with the frozen cutoff PMF.
  PLAYER_FULL    ops/performance/cbb_market_performance.parquet settled rows (WIN/LOSS), oriented to OVER;
                 production model versions and the shadow model version reported separately.
  PLAYER_OFFICIAL actionable == True rows (cbb_performance.parquet holds 0 official selections).

Paired metric D = (p_model - y)^2 - (p_market - y)^2 (positive = market better); clustered bootstrap by game.
"""
from __future__ import annotations

import glob
import json
import math
import os
import sys
import time
import zlib

import duckdb
import numpy as np
import pandas as pd

PROD = "/var/lib/sports-models/cbb-originator/prod"
OPS = PROD + "/ops"
OUT = os.environ.get("MRD_OUT", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/mrd")
B = int(os.environ.get("MRD_B", "2000"))
SEED = 20261204
CLOSE_WINDOW_MIN = 30
EPS = 1e-6
OFFER_COLS = ("book", "market_type", "side", "point", "american", "decimal", "p_win", "p_lose", "p_push", "model_p",
              "fair_p", "edge", "ev_gross", "ev_net", "paired", "market_last_update", "collector_received_at",
              "quote_id", "status")
BASE = {"ALT_SPREAD": "SPREAD", "ALT_TOTAL": "GAME_TOTAL", "ALT_HOME_TEAM_TOTAL": "HOME_TEAM_TOTAL",
        "ALT_AWAY_TEAM_TOTAL": "AWAY_TEAM_TOTAL"}
FIRST_SIDE = {"MONEYLINE": "HOME", "SPREAD": "HOME", "GAME_TOTAL": "OVER", "HOME_TEAM_TOTAL": "OVER",
              "AWAY_TEAM_TOTAL": "OVER"}
LOG = []
ATTR = OUT + "/attribution/contract_attribution.parquet"
FROZEN_LABEL = "cbb-v2-jm1-final-shadow-1.0.0"
RELEASES = [("2026-10-01T00:00:00+00:00", "pre-0f82c51"), ("2026-12-02T01:07:00+00:00", "0f82c51"),
            ("2026-12-03T21:46:56+00:00", "f6f0937")]
CURRENT_SPEC = {"0f82c51", "f6f0937"}
# player populations (MRD-A0): the baseline is production daily fit only; frozen opening artifacts are reference only
POPULATIONS = {
    "PRODUCTION_DAILY_FIT": lambda m: m["fit"] == "DAILY_WALK_FORWARD",
    "CURRENT_SPEC_0f82c51_f6f0937": lambda m: (m["fit"] == "DAILY_WALK_FORWARD") & m["release_by_time"].isin(CURRENT_SPEC),
    "REFERENCE_FROZEN_OPENING_ARTIFACTS": lambda m: m["fit"] == "FROZEN_OPENING_ARTIFACTS",
}


def release_at(t) -> str:
    t = pd.Timestamp(t)
    lab = RELEASES[0][1]
    for start, name in RELEASES:
        if t >= pd.Timestamp(start):
            lab = name
    return lab


def log(*a):
    s = time.strftime("%H:%M:%S ", time.gmtime()) + " ".join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


def base(mt):
    return BASE.get(mt, mt)


# ============================================================================ metrics
def clip(p):
    return np.clip(np.asarray(p, float), EPS, 1 - EPS)


def logit(p):
    p = clip(p)
    return np.log(p / (1 - p))


def brier(p, y):
    return (np.asarray(p, float) - y) ** 2


def ll(p, y):
    p = clip(p)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def cluster_boot(vals: dict, cl: np.ndarray, stat, b=B, seed=SEED):
    """stat(sums_by_key) -> float over cluster-resampled sums. vals: name -> per-row array (summed within cluster)."""
    codes, inv = np.unique(cl, return_inverse=True)
    k = len(codes)
    S = {n: np.bincount(inv, weights=np.asarray(v, float), minlength=k) for n, v in vals.items()}
    point = stat({n: s.sum() for n, s in S.items()})
    rng = np.random.default_rng(seed)
    reps = np.empty(b)
    for i in range(b):
        w = np.bincount(rng.integers(0, k, k), minlength=k)
        reps[i] = stat({n: (s * w).sum() for n, s in S.items()})
    lo, hi = np.nanpercentile(reps, [2.5, 97.5])
    return {"point": float(point), "lo": float(lo), "hi": float(hi), "p_le0": float(np.mean(reps <= 0)),
            "clusters": int(k)}


def paired(pm, pk, y, cl):
    """Model - market Brier and log loss with clustered 95% CIs."""
    n = len(y)
    d_b = brier(pm, y) - brier(pk, y)
    d_l = ll(pm, y) - ll(pk, y)
    one = np.ones(n)
    r = {"n": int(n), "brier_model": float(brier(pm, y).mean()), "brier_market": float(brier(pk, y).mean()),
         "logloss_model": float(ll(pm, y).mean()), "logloss_market": float(ll(pk, y).mean()),
         "d_brier": cluster_boot({"d": d_b, "n": one}, cl, lambda s: s["d"] / s["n"]),
         "d_logloss": cluster_boot({"d": d_l, "n": one}, cl, lambda s: s["d"] / s["n"], seed=SEED + 1)}
    return r


def logistic(X, y, w=None, iters=50):
    """Newton IRLS logistic regression (small ridge 1e-8). Returns coefficients."""
    X = np.column_stack([np.ones(len(y)), X])
    beta = np.zeros(X.shape[1])
    w = np.ones(len(y)) if w is None else w
    for _ in range(iters):
        eta = np.clip(X @ beta, -30, 30)
        mu = 1 / (1 + np.exp(-eta))
        W = w * mu * (1 - mu)
        H = X.T @ (X * W[:, None]) + 1e-8 * np.eye(X.shape[1])
        g = X.T @ (w * (y - mu))
        step = np.linalg.solve(H, g)
        beta += step
        if np.max(np.abs(step)) < 1e-10:
            break
    return beta


def calib(p, y):
    """Calibration intercept/slope (logistic recalibration on logit p) and calibration-in-the-large."""
    a, b = logistic(logit(p), y)
    return {"intercept": float(a), "slope": float(b), "mean_p": float(np.mean(p)), "mean_y": float(np.mean(y))}


def murphy(p, y, bins=10):
    """Brier = REL - RES + UNC with equal-width bins on [0,1] (disclosed: 10 bins; within-bin variance term WBV)."""
    p = np.asarray(p, float)
    idx = np.minimum((p * bins).astype(int), bins - 1)
    ybar = y.mean()
    rel = res = wbv = 0.0
    tab = []
    for k in range(bins):
        m = idx == k
        if not m.any():
            continue
        nk, pk, ok = m.sum(), p[m].mean(), y[m].mean()
        rel += nk * (pk - ok) ** 2
        res += nk * (ok - ybar) ** 2
        wbv += ((p[m] - pk) ** 2).sum()
        tab.append({"bin": f"{k / bins:.1f}-{(k + 1) / bins:.1f}", "n": int(nk), "mean_p": float(pk), "obs": float(ok)})
    n = len(y)
    return {"REL": rel / n, "RES": res / n, "UNC": float(ybar * (1 - ybar)), "WBV": wbv / n, "bins": bins,
            "table": tab}


def auc(p, y):
    p, y = np.asarray(p, float), np.asarray(y, int)
    r = pd.Series(p).rank().to_numpy()
    n1, n0 = y.sum(), len(y) - y.sum()
    if n1 == 0 or n0 == 0:
        return None
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def forecaster_block(p, y):
    return {"brier": float(brier(p, y).mean()), "logloss": float(ll(p, y).mean()), "auc": auc(p, y),
            "calibration": calib(p, y), "murphy": murphy(p, y)}


def chrono_recal(pm, y, day, kind="slope", min_n=150):
    """Out-of-sample logistic recalibration of the model probability, fitted on strictly earlier slates (expanding).
    kind='int' intercept only (bias); 'slope' intercept + slope (bias + dispersion). Rows before min_n stay unchanged."""
    out = np.asarray(pm, float).copy()
    days = sorted(set(day))
    lp = logit(pm)
    for d in days:
        tr = day < d
        te = day == d
        if tr.sum() < min_n:
            continue
        if kind == "int":
            # intercept-only offset model: y ~ offset(logit p) + a
            a = 0.0
            for _ in range(50):
                mu = 1 / (1 + np.exp(-(lp[tr] + a)))
                g, h = (y[tr] - mu).sum(), (mu * (1 - mu)).sum() + 1e-9
                a += g / h
                if abs(g / h) < 1e-10:
                    break
            out[te] = 1 / (1 + np.exp(-(lp[te] + a)))
        else:
            a, b = logistic(lp[tr], y[tr])
            out[te] = 1 / (1 + np.exp(-(a + b * lp[te])))
    return out


def attribution(pm, pk, y, cl, day):
    """Chronological decomposition of the model - market Brier gap:
       gap = [B(model) - B(model+bias recal)]          'mean / calibration-in-the-large'
           + [B(bias recal) - B(bias+slope recal)]     'dispersion / probability calibration slope'
           + [B(full recal) - B(market)]               'information / resolution (not removable by recalibration)'
    Each component with a clustered bootstrap CI (recalibration fitted once, out-of-sample by slate)."""
    p_int = chrono_recal(pm, y, day, "int")
    p_sl = chrono_recal(pm, y, day, "slope")
    one = np.ones(len(y))
    c1 = brier(pm, y) - brier(p_int, y)
    c2 = brier(p_int, y) - brier(p_sl, y)
    c3 = brier(p_sl, y) - brier(pk, y)
    tot = brier(pm, y) - brier(pk, y)
    res = {}
    for i, (n, v) in enumerate({"mean_bias": c1, "dispersion_slope": c2, "information_resolution": c3,
                                "total": tot}.items()):
        res[n] = cluster_boot({"d": v, "n": one}, cl, lambda s: s["d"] / s["n"], seed=SEED + 10 + i)
    # share of the gap (bootstrap ratio)
    res["shares"] = {n: cluster_boot({"c": v, "t": tot}, cl,
                                     lambda s: s["c"] / s["t"] if abs(s["t"]) > 1e-12 else np.nan, seed=SEED + 20 + i)
                     for i, (n, v) in enumerate({"mean_bias": c1, "dispersion_slope": c2,
                                                 "information_resolution": c3}.items())}
    # in-sample full-recal reference (disclosed as optimistic)
    a, b = logistic(logit(pm), y)
    pin = 1 / (1 + np.exp(-(a + b * logit(pm))))
    res["in_sample_recal"] = {"a": float(a), "b": float(b), "brier": float(brier(pin, y).mean())}
    # encompassing: y ~ logit(pm) + logit(pk)
    co = logistic(np.column_stack([logit(pm), logit(pk)]), y)
    boot = []
    rng = np.random.default_rng(SEED + 30)
    codes, inv = np.unique(cl, return_inverse=True)
    rows_of = [np.flatnonzero(inv == k) for k in range(len(codes))]
    for _ in range(min(B, 400)):
        idx = np.concatenate([rows_of[k] for k in rng.integers(0, len(codes), len(codes))])
        boot.append(logistic(np.column_stack([logit(pm[idx]), logit(pk[idx])]), y[idx]))
    boot = np.array(boot)
    res["encompassing"] = {"const": float(co[0]), "w_model": float(co[1]), "w_market": float(co[2]),
                           "w_model_ci": [float(x) for x in np.percentile(boot[:, 1], [2.5, 97.5])],
                           "w_market_ci": [float(x) for x in np.percentile(boot[:, 2], [2.5, 97.5])],
                           "bootstrap": int(len(boot))}
    return res


def dispersion(pm, pk, y, cl, nb=400):
    """MRD-A0 priority: calibration slope of model and market with clustered CIs, the model's logit spread relative to
    the market (slope of logit pm on logit pk) and mean |p - 0.5| of each."""
    lm, lk = logit(pm), logit(pk)
    rng = np.random.default_rng(SEED + 60)
    codes, inv = np.unique(cl, return_inverse=True)
    rows_of = [np.flatnonzero(inv == k) for k in range(len(codes))]
    bs = []
    for _ in range(nb):
        i = np.concatenate([rows_of[k] for k in rng.integers(0, len(codes), len(codes))])
        bs.append([logistic(lm[i], y[i])[1], logistic(lk[i], y[i])[1], np.polyfit(lk[i], lm[i], 1)[0]])
    bs = np.array(bs)
    ci = lambda j: [float(x) for x in np.percentile(bs[:, j], [2.5, 97.5])]
    return {"model_cal_slope": float(logistic(lm, y)[1]), "model_cal_slope_ci": ci(0),
            "market_cal_slope": float(logistic(lk, y)[1]), "market_cal_slope_ci": ci(1),
            "logit_model_on_market_slope": float(np.polyfit(lk, lm, 1)[0]), "logit_model_on_market_slope_ci": ci(2),
            "sd_logit_model": float(lm.std()), "sd_logit_market": float(lk.std()),
            "mean_abs_dev_model": float(np.abs(pm - 0.5).mean()), "mean_abs_dev_market": float(np.abs(pk - 0.5).mean()),
            "corr_logit": float(np.corrcoef(lm, lk)[0, 1]), "bootstrap": nb}


def tails(pm, pk, y, cl):
    out = {}
    conf = np.abs(pm - 0.5)
    for lab, m in {"|p-.5|<.1": conf < 0.1, ".1-.2": (conf >= 0.1) & (conf < 0.2), ">=.2": conf >= 0.2}.items():
        if m.sum() >= 30:
            out[lab] = paired(pm[m], pk[m], y[m], cl[m]) | {"model_mean_p": float(pm[m].mean())}
    return out


# ============================================================================ game data
def finals_and_conf():
    st = json.load(open(PROD + "/state/CURRENT.json"))
    db = st.get("increment_db") or glob.glob(PROD + f"/state/versions/{st.get('state_version', st.get('version'))}/increment.duckdb")[0]
    if not os.path.isabs(db):
        db = os.path.join(PROD, "state", db)
    c = duckdb.connect(db, read_only=True)
    try:
        df = c.execute("select canonical_game_id as game_id, cast(home_points as double) hp, "
                       "cast(away_points as double) ap, conference_game from flagship.games "
                       "where home_points is not null").df()
    finally:
        c.close()
    log("finals", len(df), "from", db)
    return df.set_index("game_id"), db


def load_game_evals():
    cand, best = [], []
    for f in sorted(glob.glob(OPS + "/evaluations/*/game_market_evaluations.jsonl")):
        rows = []
        for l in open(f):
            if not l.strip():
                continue
            e = json.loads(l)
            if e["kind"] == "GAME_CANDIDATE_OFFERS":
                meta = {k: e[k] for k in ("game_id", "slate_date", "cutoff_utc", "scheduled_tip_utc", "forecast_id",
                                          "pmf_sha256", "home_team_id", "away_team_id", "game_model_version",
                                          "frozen_at")}
                for o in e["offers"]:
                    r = dict(zip(OFFER_COLS, o))
                    if r["status"] != "ELIGIBLE" or r["side"] != FIRST_SIDE[base(r["market_type"])]:
                        continue
                    rows.append({**meta, **{k: r[k] for k in ("book", "market_type", "side", "point", "decimal",
                                                              "p_push", "model_p", "fair_p", "paired",
                                                              "collector_received_at")}})
            elif e["kind"] == "GAME_MARKET_EVALUATION":
                best.append({k: e.get(k) for k in ("game_id", "slate_date", "market_type", "side", "point", "book",
                                                   "decimal", "model_p", "fair_p", "p_push", "forecast_id",
                                                   "pmf_sha256", "cutoff_utc", "scheduled_tip_utc", "frozen_at",
                                                   "collector_received_at", "home_team_id", "away_team_id")})
        if rows:
            cand.append(pd.DataFrame(rows))
    return pd.concat(cand, ignore_index=True), pd.DataFrame(best)


def decode_pmf(r):
    p = np.frombuffer(zlib.decompress(r["pmf_zlib"]), dtype=np.float32).reshape(int(r["rows"]), int(r["cols"]))
    p = p.astype(np.float64)
    return p / p.sum()


class Dist:
    """Margin / total / home / away marginals of one stored joint PMF (rows = home score from h_min)."""

    def __init__(self, P, h_min, a_min):
        R, C = P.shape
        i = np.arange(R)[:, None]
        j = np.arange(C)[None, :]
        self.h = (h_min, P.sum(1))
        self.a = (a_min, P.sum(0))
        mo = (i - j) + (C - 1)
        self.m = (h_min - a_min - (C - 1), np.bincount(mo.ravel(), P.ravel(), R + C - 1))
        to = i + j
        self.t = (h_min + a_min, np.bincount(to.ravel(), P.ravel(), R + C - 1))

    @staticmethod
    def mean(d):
        lo, p = d
        return float((np.arange(lo, lo + len(p)) * p).sum())

    @staticmethod
    def sd(d):
        lo, p = d
        x = np.arange(lo, lo + len(p))
        mu = (x * p).sum()
        return float(np.sqrt(((x - mu) ** 2 * p).sum()))


def p_gt(d, x, shift=0.0):
    """Non-push P(X + shift > x) for an integer-support marginal d; a fractional shift is the (1-f, f) mixture of the
    two integer shifts (exact mean shift, variance + f(1-f))."""
    lo, p = d
    k = math.floor(shift)
    f = shift - k
    vals = np.arange(lo, lo + len(p))

    def at(kk):
        v = vals + kk
        return p[v > x].sum(), p[v == x].sum()

    w1, q1 = at(k)
    w2, q2 = at(k + 1)
    win, push = (1 - f) * w1 + f * w2, (1 - f) * q1 + f * q2
    return win / max(1 - push, 1e-12), push


def scaled(d, s):
    """Marginal of mu + s (X - mu) re-discretised on integers (continuous-interpolated CDF at half-integers)."""
    lo, p = d
    x = np.arange(lo, lo + len(p))
    mu = (x * p).sum()
    cdf_x = np.concatenate([[lo - 0.5], x + 0.5])
    cdf_v = np.concatenate([[0.0], np.cumsum(p)])
    nlo, nhi = int(math.floor(mu + s * (lo - 0.5 - mu))) - 1, int(math.ceil(mu + s * (x[-1] + 0.5 - mu))) + 1
    grid = np.arange(nlo, nhi + 1)
    F = np.interp(mu + (grid + 0.5 - mu) / s, cdf_x, cdf_v)
    q = np.diff(np.concatenate([[0.0], F]))
    q = np.clip(q, 0, None)
    return (nlo, q / q.sum())


def contract_p(dist: Dist, mt, point, shift_m=0.0, shift_t=0.0, scale_m=None, scale_t=None):
    """Non-push model probability of the HOME / OVER side of a game contract."""
    b = base(mt)
    if b in ("SPREAD", "MONEYLINE"):
        d = dist.m if scale_m is None else scaled(dist.m, scale_m)
        x = 0.0 if b == "MONEYLINE" else -float(point)      # home covers when M + point > 0
        return p_gt(d, x, shift_m)[0]
    if b == "GAME_TOTAL":
        d = dist.t if scale_t is None else scaled(dist.t, scale_t)
        return p_gt(d, float(point), shift_t)[0]
    if b == "HOME_TEAM_TOTAL":
        return p_gt(dist.h, float(point))[0]
    return p_gt(dist.a, float(point))[0]


def outcome(mt, point, hp, ap):
    """1 = HOME / OVER side wins, 0 = loses, nan = push."""
    b = base(mt)
    m = hp - ap
    if b == "MONEYLINE":
        return float(m > 0) if m != 0 else np.nan
    if b == "SPREAD":
        v = m + float(point)
    else:
        v = {"GAME_TOTAL": hp + ap, "HOME_TEAM_TOTAL": hp, "AWAY_TEAM_TOTAL": ap}[b] - float(point)
    return np.nan if v == 0 else float(v > 0)


def load_pmfs(keys: set):
    """{pmf_sha256: (Dist, row meta)} for the frozen PMFs referenced by the evaluations."""
    need = set(keys)
    out = {}
    cols = ["game_id", "pmf_sha256", "pmf_zlib", "h_min", "a_min", "rows", "cols", "model_home_score",
            "model_away_score", "model_margin", "model_total", "sd_margin", "sd_total", "neutral_site",
            "games_played_min", "availability_delta_home", "availability_delta_away", "home_known", "away_known",
            "prediction_as_of", "cutoff_utc", "expected_possessions", "top_down_home", "top_down_away", "window"]
    for f in sorted(glob.glob(OPS + "/forecasts/*/*/game_pmfs.parquet")):
        if not need:
            break
        g = pd.read_parquet(f, columns=["pmf_sha256"])
        hit = g["pmf_sha256"].isin(need)
        if not hit.any():
            continue
        g = pd.read_parquet(f, columns=cols)
        g = g[g["pmf_sha256"].isin(need)].drop_duplicates("pmf_sha256")
        for r in g.to_dict(orient="records"):
            P = decode_pmf(r)
            d = Dist(P, int(r["h_min"]), int(r["a_min"]))
            out[r["pmf_sha256"]] = (d, {k: r[k] for k in cols if k not in ("pmf_zlib",)})
            need.discard(r["pmf_sha256"])
    log("pmfs loaded", len(out), "missing", len(need))
    return out


def closing_quotes(days, tips):
    """Production GQ.closing rule on ops/game_quotes/<day>/GQ*.parquet, HOME/OVER side with same-book de-vig."""
    outs = []
    cols = ["game_id", "book", "market_type", "side", "point", "decimal", "collector_received_at"]
    for day in days:
        fs = sorted(glob.glob(OPS + f"/game_quotes/{day}/GQ*.parquet"))
        if not fs:
            continue
        q = pd.concat([pd.read_parquet(f, columns=cols) for f in fs], ignore_index=True)
        q = q[q["game_id"].isin(tips.keys())]
        if not len(q):
            continue
        q["collector_received_at"] = pd.to_datetime(q["collector_received_at"], utc=True)
        tip = q["game_id"].map({g: pd.Timestamp(t) for g, t in tips.items()})
        x = q[(q["collector_received_at"] < tip) &
              (tip - q["collector_received_at"] <= pd.Timedelta(minutes=CLOSE_WINDOW_MIN))]
        x = x.assign(_pt=x["point"].fillna(-9999.0)).sort_values("collector_received_at")
        x = x.drop_duplicates(["game_id", "book", "market_type", "side", "_pt"], keep="last")
        x["b"] = x["market_type"].map(base)
        first = x[x["side"] == x["b"].map(FIRST_SIDE)].copy()
        other = x[x["side"] != x["b"].map(FIRST_SIDE)].copy()
        other["_pt"] = np.where(other["b"] == "SPREAD", -other["_pt"].where(other["_pt"] != -9999.0, np.nan),
                                other["_pt"])
        other["_pt"] = other["_pt"].fillna(-9999.0)
        m = first.merge(other[["game_id", "book", "market_type", "_pt", "decimal", "collector_received_at"]],
                        on=["game_id", "book", "market_type", "_pt"], suffixes=("", "_o"))
        ia, ib = 1 / m["decimal"], 1 / m["decimal_o"]
        m["close_fair_p"] = ia / (ia + ib)
        outs.append(m[["game_id", "book", "market_type", "side", "point", "decimal", "close_fair_p",
                       "collector_received_at"]])
        log("closing", day, len(m))
    return pd.concat(outs, ignore_index=True) if outs else pd.DataFrame()


def implied_shift(dist: Dist, offers: pd.DataFrame, kind="m"):
    """Market-consistent location shift of the model margin (kind m) or total (kind t) marginal: per book, the main
    line whose fair HOME / OVER probability is closest to 0.5; the shift solving model(shifted) == fair; median over
    books. Returns (shift, n_books)."""
    if not len(offers):
        return np.nan, 0
    o = offers.assign(dd=(offers["fair"] - 0.5).abs()).sort_values("dd").drop_duplicates("book")
    shifts = []
    for r in o.itertuples():
        x = -float(r.point) if kind == "m" else float(r.point)
        d = dist.m if kind == "m" else dist.t
        lo, hi = -40.0, 40.0
        target = float(r.fair)
        f = lambda s: p_gt(d, x, s)[0] - target          # increasing in s
        if f(lo) > 0 or f(hi) < 0:
            continue
        for _ in range(60):
            mid = (lo + hi) / 2
            if f(mid) > 0:
                hi = mid
            else:
                lo = mid
        shifts.append((lo + hi) / 2)
    return (float(np.median(shifts)), len(shifts)) if shifts else (np.nan, 0)


# ============================================================================ player data
def load_player():
    m = pd.read_parquet(OPS + "/performance/cbb_market_performance.parquet")
    n0 = len(m)
    m = m[m["result"].isin(["WIN", "LOSS"])].copy()
    over = m["side"] == "OVER"
    m["y"] = np.where(over, m["result"] == "WIN", m["result"] == "LOSS").astype(float)
    chk = (m["actual"] > m["line"]).astype(float)
    m["orient_ok"] = (chk == m["y"])
    m["pm"] = np.where(over, m["model_probability"], 1 - m["model_probability"])
    m["pk"] = np.where(over, m["fair_probability"], 1 - m["fair_probability"])
    m["pc"] = np.where(over, m["close_fair_probability"], 1 - m["close_fair_probability"])
    # fit / release attribution from MRD-A0 (contract_attribution.parquet); rows graded after MRD-A0 are attributed
    # with the same rules (model_version -> fit, prediction_as_of -> release) and flagged attribution_source=DERIVED
    att = pd.read_parquet(ATTR, columns=["eval_key", "fit", "release_by_time", "engine_id", "receipt"])
    m = m.merge(att, on="eval_key", how="left")
    m["attribution_source"] = np.where(m["fit"].notna(), "MRD-A0", "DERIVED")
    miss = m["fit"].isna()
    m.loc[miss, "fit"] = m.loc[miss, "model_version"].map(
        lambda v: "FROZEN_OPENING_ARTIFACTS" if v == FROZEN_LABEL else
        ("DAILY_WALK_FORWARD" if str(v).startswith("cbb-jm1-2026-27-") else f"OTHER:{v}"))
    m.loc[miss, "release_by_time"] = m.loc[miss, "prediction_as_of"].map(release_at)
    m["family"] = m["fit"]
    m["lag_h"] = (pd.to_datetime(m["quote_received_at"], utc=True) -
                  pd.to_datetime(m["prediction_as_of"], utc=True)).dt.total_seconds() / 3600
    log("player rows", n0, "settled", len(m), "orientation mismatches", int((~m["orient_ok"]).sum()))
    return m


def player_pmf_check(m: pd.DataFrame):
    """Reprice settled contracts from ticks/<forecast_id>/pmfs.parquet; PIT/CRPS of the model PMF; pmf mean."""
    rec = []
    for fid, g in m.groupby("forecast_id"):
        rc = g["receipt"].dropna()
        f = (OPS + "/" + os.path.dirname(rc.iloc[0]) + "/pmfs.parquet") if len(rc) else None
        if not f or not os.path.exists(f):
            f = (OPS + f"/ticks/{fid}/pmfs.parquet" if str(fid).startswith("K")
                 else (glob.glob(OPS + f"/forecasts/*/{fid}/pmfs.parquet") or [None])[0])
        if not f or not os.path.exists(f):
            continue
        p = pd.read_parquet(f, columns=["game_id", "player_id", "stat", "support_min", "probabilities", "mean"])
        p = p.drop_duplicates(["game_id", "player_id", "stat"]).set_index(["game_id", "player_id", "stat"])
        for r in g.itertuples():
            k = (r.game_id, r.player_id, r.stat)
            if k not in p.index:
                continue
            q = p.loc[k]
            pr = np.asarray(q["probabilities"], float)
            x = np.arange(int(q["support_min"]), int(q["support_min"]) + len(pr))
            win, push = pr[x > r.line].sum(), pr[x == r.line].sum()
            p_over = win / max(1 - push, 1e-12)
            a = r.actual
            cdf = np.cumsum(pr)
            F_lo = pr[x < a].sum()
            F_hi = pr[x <= a].sum()
            crps = float(((cdf - (x >= a)) ** 2).sum())
            rec.append({"eval_key": r.eval_key, "p_over_pmf": p_over, "pmf_mean": float(q["mean"]),
                        "pit_lo": F_lo, "pit_hi": F_hi, "crps": crps})
    return pd.DataFrame(rec)


def player_section(m: pd.DataFrame, pm_chk: pd.DataFrame):
    res = {}
    m = m.merge(pm_chk, on="eval_key", how="left")
    res["authentication"] = {
        "settled_rows": int(len(m)), "orientation_mismatch": int((~m["orient_ok"]).sum()),
        "pmf_found": int(m["p_over_pmf"].notna().sum()),
        "pmf_reprice_max_abs": float((m["p_over_pmf"] - m["pm"]).abs().max()),
        "pmf_reprice_gt_1e-6": int(((m["p_over_pmf"] - m["pm"]).abs() > 1e-6).sum()),
        "fair_missing": int(m["pk"].isna().sum()), "close_missing": int(m["pc"].isna().sum()),
        "prediction_before_quote": int((m["lag_h"] >= 0).sum()),
        "prediction_after_quote": int((m["lag_h"] < 0).sum()),
        "prediction_before_cutoff": int((pd.to_datetime(m["prediction_as_of"], utc=True) <
                                         pd.to_datetime(m["cutoff_utc"], utc=True)).sum()),
        "families": m["family"].value_counts().to_dict(), "books": m["book"].value_counts().to_dict(),
        "attribution_source": m["attribution_source"].value_counts().to_dict(),
        "fit_x_release": {f"{a}|{b}": int(n) for (a, b), n in m.groupby(["fit", "release_by_time"]).size().items()},
        "populations": {k: int(f(m).sum()) for k, f in POPULATIONS.items()},
        "push_probability_nonzero": int((m["push_probability"] > 0).sum())}
    for fam, sel in POPULATIONS.items():
        F = m[sel(m) & m["pk"].notna()]
        if not len(F):
            continue
        out = {}
        for stat in ["ALL"] + sorted(F["stat"].unique()):
            S = F if stat == "ALL" else F[F["stat"] == stat]
            if len(S) < 30:
                out[stat] = {"n": int(len(S)), "note": "n<30 not analysed"}
                continue
            pm, pk, y = S["pm"].to_numpy(), S["pk"].to_numpy(), S["y"].to_numpy()
            cl, day = S["game_id"].to_numpy(), S["slate_date"].astype(str).to_numpy()
            blk = {"same_time": paired(pm, pk, y, cl), "model": forecaster_block(pm, y),
                   "market": forecaster_block(pk, y), "attribution": attribution(pm, pk, y, cl, day),
                   "tails": tails(pm, pk, y, cl), "dispersion": dispersion(pm, pk, y, cl)}
            C = S[S["pc"].notna()]
            if len(C) >= 30:
                blk["closing"] = paired(C["pm"].to_numpy(), C["pc"].to_numpy(), C["y"].to_numpy(),
                                        C["game_id"].to_numpy())
                blk["closing_vs_sametime_market"] = paired(C["pk"].to_numpy(), C["pc"].to_numpy(),
                                                           C["y"].to_numpy(), C["game_id"].to_numpy())
            # mean / dispersion of the full model distribution
            v = S[S["pit_lo"].notna()]
            if len(v):
                rng = np.random.default_rng(SEED + 40)
                pit = v["pit_lo"] + rng.random(len(v)) * (v["pit_hi"] - v["pit_lo"])
                blk["distribution"] = {"n": int(len(v)), "pit_mean": float(pit.mean()), "pit_var": float(pit.var()),
                                       "pit_var_nominal": 1 / 12, "crps_model": float(v["crps"].mean()),
                                       "mean_error_pmf": float((v["pmf_mean"] - v["actual"]).mean()),
                                       "mean_error_projection": float((v["projection"] - v["actual"]).mean()),
                                       "line_error": float((v["line"] - v["actual"]).mean())}
            # information in the model mean beyond the line: (actual - line) ~ (projection - line)
            xx = (S["projection"] - S["line"]).to_numpy()
            yy = (S["actual"] - S["line"]).to_numpy()
            X = np.column_stack([np.ones(len(xx)), xx])
            co = np.linalg.lstsq(X, yy, rcond=None)[0]
            blk["mean_information"] = {"const": float(co[0]), "slope_projection_minus_line": float(co[1]),
                                       "corr": float(np.corrcoef(xx, yy)[0, 1]) if len(xx) > 2 else None}
            # staleness: quote lag and closing movement against the model
            lagq = S["lag_h"].quantile([1 / 3, 2 / 3]).to_numpy()
            st = {}
            for lab, mm in {"lag_low": S["lag_h"] <= lagq[0], "lag_mid": (S["lag_h"] > lagq[0]) & (S["lag_h"] <= lagq[1]),
                            "lag_high": S["lag_h"] > lagq[1]}.items():
                T = S[mm]
                if len(T) >= 30:
                    st[lab] = {"lag_h_mean": float(T["lag_h"].mean()),
                               **paired(T["pm"].to_numpy(), T["pk"].to_numpy(), T["y"].to_numpy(),
                                        T["game_id"].to_numpy())}
            Cm = S[S["pc"].notna()]
            if len(Cm) >= 30:
                toward = np.sign(Cm["pm"] - Cm["pk"]) == np.sign(Cm["pc"] - Cm["pk"])
                st["close_moved_toward_model_rate"] = float(toward[(Cm["pc"] != Cm["pk"])].mean()) \
                    if (Cm["pc"] != Cm["pk"]).any() else None
                st["close_moved_rows"] = int((Cm["pc"] != Cm["pk"]).sum())
            blk["staleness"] = st
            # minutes vs rate (diagnostic counterfactual only; realized minutes never a forecast input)
            W = S[S["expected_minutes"].notna() & (S["expected_minutes"] > 0) & S["minutes"].notna()]
            if len(W) >= 30:
                mu = W["pmf_mean"].fillna(W["projection"])
                rate = mu / W["expected_minutes"]
                e_tot = W["actual"] - mu
                e_min = rate * (W["minutes"] - W["expected_minutes"])
                e_rate = W["actual"] - rate * W["minutes"]
                blk["minutes_rate"] = {"n": int(len(W)), "mean_err_total": float(e_tot.mean()),
                                       "mean_err_minutes": float(e_min.mean()), "mean_err_rate": float(e_rate.mean()),
                                       "var_total": float(e_tot.var()), "var_minutes_part": float(e_min.var()),
                                       "var_rate_part": float(e_rate.var()),
                                       "cov_parts": float(np.cov(e_min, e_rate)[0, 1]),
                                       "minutes_mae": float((W["minutes"] - W["expected_minutes"]).abs().mean())}
                q = (W["minutes"] - W["expected_minutes"]).abs()
                qs = q.quantile([0.5]).iloc[0]
                blk["minutes_rate"]["d_brier_small_minutes_err"] = paired(
                    W.loc[q <= qs, "pm"].to_numpy(), W.loc[q <= qs, "pk"].to_numpy(), W.loc[q <= qs, "y"].to_numpy(),
                    W.loc[q <= qs, "game_id"].to_numpy())["d_brier"]
                blk["minutes_rate"]["d_brier_large_minutes_err"] = paired(
                    W.loc[q > qs, "pm"].to_numpy(), W.loc[q > qs, "pk"].to_numpy(), W.loc[q > qs, "y"].to_numpy(),
                    W.loc[q > qs, "game_id"].to_numpy())["d_brier"]
            out[stat] = blk
        res[fam] = out
    O = m[m["actionable"] & m["pk"].notna() & (m["fit"] == "DAILY_WALK_FORWARD")]
    res["official_actionable"] = paired(O["pm"].to_numpy(), O["pk"].to_numpy(), O["y"].to_numpy(),
                                        O["game_id"].to_numpy()) if len(O) >= 10 else {"n": int(len(O))}
    res["official_cbb_performance_rows"] = int(len(pd.read_parquet(OPS + "/performance/cbb_performance.parquet")))
    return res, m


# ============================================================================ game sections
def game_section(cand, best, finals, pmfs, close):
    res = {}
    cand = cand[cand["pmf_sha256"].isin(pmfs.keys())].copy()
    cand = cand.join(finals[["hp", "ap"]], on="game_id")
    cand = cand[cand["hp"].notna() & cand["fair_p"].notna() & cand["model_p"].notna()].copy()
    cand["y"] = [outcome(a, b, c, d) for a, b, c, d in zip(cand["market_type"], cand["point"], cand["hp"], cand["ap"])]
    pushes = int(cand["y"].isna().sum())
    cand = cand[cand["y"].notna()].copy()
    # authentication: reprice from the frozen PMF
    cand["p_re"] = [contract_p(pmfs[s][0], mt, pt) for s, mt, pt in
                    zip(cand["pmf_sha256"], cand["market_type"], cand["point"])]
    rep = (cand["p_re"] - cand["model_p"]).abs()
    res["authentication"] = {
        "contracts": int(len(cand)), "games": int(cand["game_id"].nunique()), "pushes_excluded": pushes,
        "reprice_max_abs": float(rep.max()), "reprice_gt_1e-6": int((rep > 1e-6).sum()),
        "quote_after_cutoff": int((pd.to_datetime(cand["collector_received_at"], utc=True) >
                                   pd.to_datetime(cand["cutoff_utc"], utc=True)).sum()),
        "pmf_after_cutoff": int(sum(pd.Timestamp(pmfs[s][1]["prediction_as_of"]) >= pd.Timestamp(c)
                                    for s, c in zip(cand["pmf_sha256"], cand["cutoff_utc"]))),
        "frozen_before_tip": int((pd.to_datetime(cand["frozen_at"], utc=True) <
                                  pd.to_datetime(cand["scheduled_tip_utc"], utc=True)).sum()),
        "slates": [str(cand["slate_date"].min()), str(cand["slate_date"].max())],
        "books": cand["book"].value_counts().to_dict(),
        "game_model_versions": cand["game_model_version"].astype(str).value_counts().to_dict()}
    cand["release_by_time"] = [release_at(pmfs[s][1]["prediction_as_of"]) for s in cand["pmf_sha256"]]
    res["authentication"]["release_by_time"] = cand["release_by_time"].value_counts().to_dict()
    cand["b"] = cand["market_type"].map(base)
    cand["alt"] = cand["market_type"].str.startswith("ALT_")
    # full population per market type; per-game-market equal weights reported as a sensitivity
    full = {}
    for key, S in [("ALL", cand)] + [(k, g) for k, g in cand.groupby("market_type")]:
        pm, pk, y = S["model_p"].to_numpy(), S["fair_p"].to_numpy(), S["y"].to_numpy()
        cl, day = S["game_id"].to_numpy(), S["slate_date"].astype(str).to_numpy()
        blk = {"same_time": paired(pm, pk, y, cl), "model": forecaster_block(pm, y), "market": forecaster_block(pk, y)}
        if key != "ALL":
            blk["attribution"] = attribution(pm, pk, y, cl, day)
            blk["tails"] = tails(pm, pk, y, cl)
        w = 1.0 / S.groupby(["game_id", "market_type"])["y"].transform("size").to_numpy()
        blk["game_market_weighted_d_brier"] = cluster_boot(
            {"d": w * (brier(pm, y) - brier(pk, y)), "n": w}, cl, lambda s: s["d"] / s["n"], seed=SEED + 50)
        full[key] = blk
    res["full_population"] = full
    rel = {}
    for lab, S in [("CURRENT_SPEC_0f82c51_f6f0937", cand[cand["release_by_time"].isin(CURRENT_SPEC)]),
                   ("pre-0f82c51", cand[cand["release_by_time"] == "pre-0f82c51"])]:
        sub = {}
        for key, T in [("ALL", S)] + [(k, g) for k, g in S.groupby("market_type")]:
            if len(T) >= 30:
                pm, pk, y, cl = T["model_p"].to_numpy(), T["fair_p"].to_numpy(), T["y"].to_numpy(), T["game_id"].to_numpy()
                sub[key] = {"same_time": paired(pm, pk, y, cl), "dispersion": dispersion(pm, pk, y, cl, nb=200)}
        rel[lab] = sub
    res["by_release"] = rel
    # official selections (best per market type)
    bo = best.join(finals[["hp", "ap"]], on="game_id")
    bo = bo[bo["hp"].notna() & bo["fair_p"].notna()].copy()
    bo["y_side"] = [outcome(a, b, c, d) for a, b, c, d in zip(bo["market_type"], bo["point"], bo["hp"], bo["ap"])]
    first = bo["side"] == bo["market_type"].map(lambda t: FIRST_SIDE[base(t)])
    bo["y"] = np.where(first, bo["y_side"], 1 - bo["y_side"])     # y of the selected side
    bo = bo[bo["y"].notna()]
    off = {}
    for key, S in [("ALL", bo)] + [(k, g) for k, g in bo.groupby("market_type")]:
        if len(S) >= 30:
            off[key] = paired(S["model_p"].to_numpy(), S["fair_p"].to_numpy(), S["y"].to_numpy(),
                              S["game_id"].to_numpy())
    res["official_best_per_market"] = off
    # closing population
    if len(close):
        C = close.merge(cand[["game_id", "pmf_sha256"]].drop_duplicates("game_id"), on="game_id")
        C = C.join(finals[["hp", "ap"]], on="game_id")
        C["y"] = [outcome(a, b, c, d) for a, b, c, d in zip(C["market_type"], C["point"], C["hp"], C["ap"])]
        C = C[C["y"].notna()].copy()
        C["pm"] = [contract_p(pmfs[s][0], mt, pt) for s, mt, pt in zip(C["pmf_sha256"], C["market_type"], C["point"])]
        clo = {}
        for key, S in [("ALL", C)] + [(k, g) for k, g in C.groupby("market_type")]:
            if len(S) >= 30:
                clo[key] = paired(S["pm"].to_numpy(), S["close_fair_p"].to_numpy(), S["y"].to_numpy(),
                                  S["game_id"].to_numpy())
        res["closing_population"] = clo
        # same contract, same-time vs closing market (exact book / line)
        E = cand.merge(close[["game_id", "book", "market_type", "point", "close_fair_p"]],
                       on=["game_id", "book", "market_type", "point"])
        ex = {}
        for key, S in [("ALL", E)] + [(k, g) for k, g in E.groupby("market_type")]:
            if len(S) >= 30:
                ex[key] = {"model_vs_close": paired(S["model_p"].to_numpy(), S["close_fair_p"].to_numpy(),
                                                    S["y"].to_numpy(), S["game_id"].to_numpy()),
                           "sametime_vs_close": paired(S["fair_p"].to_numpy(), S["close_fair_p"].to_numpy(),
                                                       S["y"].to_numpy(), S["game_id"].to_numpy())}
        res["same_contract_closing"] = ex
    return res, cand


def margin_section(cand, finals, pmfs, close):
    """Per-game margin / total diagnostics (§6.1, §6.4, §8 inputs) and the mean-vs-shape counterfactual."""
    games = cand.drop_duplicates("game_id")[["game_id", "pmf_sha256", "slate_date", "home_team_id", "away_team_id"]]
    rows = []
    for g in games.itertuples():
        d, meta = pmfs[g.pmf_sha256]
        hp, ap = finals.loc[g.game_id, ["hp", "ap"]]
        o = cand[(cand["game_id"] == g.game_id)]
        sp = o[o["market_type"] == "SPREAD"].rename(columns={"fair_p": "fair"})
        to = o[o["market_type"] == "GAME_TOTAL"].rename(columns={"fair_p": "fair"})
        s_m, nb_m = implied_shift(d, sp, "m")
        s_t, nb_t = implied_shift(d, to, "t")
        cs = close[(close["game_id"] == g.game_id) & (close["market_type"] == "SPREAD")].rename(
            columns={"close_fair_p": "fair"}) if len(close) else pd.DataFrame()
        ct = close[(close["game_id"] == g.game_id) & (close["market_type"] == "GAME_TOTAL")].rename(
            columns={"close_fair_p": "fair"}) if len(close) else pd.DataFrame()
        c_m, _ = implied_shift(d, cs, "m") if len(cs) else (np.nan, 0)
        c_t, _ = implied_shift(d, ct, "t") if len(ct) else (np.nan, 0)
        mu_m, mu_t = Dist.mean(d.m), Dist.mean(d.t)
        lo, p = d.m
        x = np.arange(lo, lo + len(p))
        M = hp - ap
        pit_m = p[x < M].sum() + np.random.default_rng([SEED, int(g.game_id.encode().hex()[-12:], 16)]).random() * p[x == M].sum()
        lo_t, pt_ = d.t
        xt = np.arange(lo_t, lo_t + len(pt_))
        T = hp + ap
        rows.append({"game_id": g.game_id, "slate_date": g.slate_date, "M": M, "T": T,
                     "mu_m": mu_m, "sd_m": Dist.sd(d.m), "mu_t": mu_t, "sd_t": Dist.sd(d.t),
                     "mu_m_mkt": mu_m + s_m, "mu_t_mkt": mu_t + s_t, "books_m": nb_m, "books_t": nb_t,
                     "mu_m_close": mu_m + c_m, "mu_t_close": mu_t + c_t,
                     "pit_m": pit_m, "crps_m": float(((np.cumsum(p) - (x >= M)) ** 2).sum()),
                     "crps_t": float(((np.cumsum(pt_) - (xt >= T)) ** 2).sum()),
                     "neutral": bool(meta["neutral_site"]), "gp_min": meta["games_played_min"],
                     "avail_delta": float(abs(meta["availability_delta_home"] or 0) + abs(meta["availability_delta_away"] or 0)),
                     "home_known": bool(meta["home_known"]), "away_known": bool(meta["away_known"]),
                     "horizon_h": (pd.Timestamp(meta["cutoff_utc"]) - pd.Timestamp(meta["prediction_as_of"])).total_seconds() / 3600,
                     "window": meta["window"], "conference": finals.loc[g.game_id, "conference_game"]})
    G = pd.DataFrame(rows)
    res = {"games": int(len(G))}

    def mz(df, mu, yv):
        X = np.column_stack([np.ones(len(df)), df[mu]])
        co = np.linalg.lstsq(X, df[yv], rcond=None)[0]
        e = df[yv] - df[mu]
        return {"n": int(len(df)), "alpha": float(co[0]), "beta": float(co[1]), "bias": float(e.mean()),
                "rmse": float(np.sqrt((e ** 2).mean())), "mae": float(e.abs().mean())}

    for tgt, mu, mk, cl_, sd in [("margin", "mu_m", "mu_m_mkt", "mu_m_close", "sd_m"),
                                 ("total", "mu_t", "mu_t_mkt", "mu_t_close", "sd_t")]:
        yv = "M" if tgt == "margin" else "T"
        H = G[G[mk].notna()]
        r = {"model": mz(H, mu, yv), "market_sametime": mz(H, mk, yv)}
        Hc = G[G[cl_].notna()]
        if len(Hc) >= 30:
            r["model_on_close_games"] = mz(Hc, mu, yv)
            r["market_close"] = mz(Hc, cl_, yv)
        X = np.column_stack([np.ones(len(H)), H[mu], H[mk]])
        co = np.linalg.lstsq(X, H[yv], rcond=None)[0]
        # clustered (by game = row) bootstrap of the encompassing weights
        rng = np.random.default_rng(SEED + 60)
        bs = np.array([np.linalg.lstsq(X[i], H[yv].to_numpy()[i], rcond=None)[0]
                       for i in (rng.integers(0, len(H), len(H)) for _ in range(1000))])
        r["encompassing"] = {"w_model": float(co[1]), "w_market": float(co[2]),
                             "w_model_ci": [float(v) for v in np.percentile(bs[:, 1], [2.5, 97.5])],
                             "w_market_ci": [float(v) for v in np.percentile(bs[:, 2], [2.5, 97.5])]}
        d2 = (H[yv] - H[mu]) ** 2 - (H[yv] - H[mk]) ** 2
        r["d_sq_error_model_minus_market"] = cluster_boot({"d": d2.to_numpy(), "n": np.ones(len(H))},
                                                          H["game_id"].to_numpy(), lambda s: s["d"] / s["n"])
        z = (H[yv] - H[mu]) / H[sd]
        zk = (H[yv] - H[mk]) / H[sd]
        r["standardized"] = {"z_var_model_mean": float(z.var()), "z_var_market_mean_model_sd": float(zk.var()),
                             "sd_model_mean": float(H[sd].mean()), "rmse_model": float(np.sqrt(((H[yv] - H[mu]) ** 2).mean())),
                             "rmse_market": float(np.sqrt(((H[yv] - H[mk]) ** 2).mean()))}
        # strata
        strata = {}
        H = H.assign(abs_mu=H[mk].abs() if tgt == "margin" else H[mu])
        qs = H["abs_mu"].quantile([1 / 3, 2 / 3]).to_numpy()
        _d = sorted(H["slate_date"].astype(str))
        dmed = _d[len(_d) // 2]
        defs = {"mismatch_low": H["abs_mu"] <= qs[0], "mismatch_mid": (H["abs_mu"] > qs[0]) & (H["abs_mu"] <= qs[1]),
                "mismatch_high": H["abs_mu"] > qs[1], "neutral": H["neutral"], "home_venue": ~H["neutral"],
                "conference": H["conference"] == True, "nonconference": H["conference"] == False,
                "early_gp_lt6": H["gp_min"] < 6, "gp_ge6": H["gp_min"] >= 6,
                "availability_delta": H["avail_delta"] > 0, "no_availability_delta": H["avail_delta"] == 0,
                "horizon_le3h": H["horizon_h"] <= 3, "horizon_gt3h": H["horizon_h"] > 3,
                "first_half_dates": H["slate_date"].astype(str) <= dmed,
                "second_half_dates": H["slate_date"].astype(str) > dmed}
        for lab, mm in defs.items():
            S = H[mm]
            if len(S) >= 25:
                e = S[yv] - S[mu]
                ek = S[yv] - S[mk]
                strata[lab] = {"n": int(len(S)), "mz_model": mz(S, mu, yv), "mz_market": mz(S, mk, yv),
                               "z_var_model": float((e / S[sd]).var()),
                               "rmse_gap": float(np.sqrt((e ** 2).mean()) - np.sqrt((ek ** 2).mean())),
                               # favourite orientation: signed error toward the model favourite
                               "fav_overrating": float((np.sign(S[mu]) * (S[mu] - S[yv])).mean()) if tgt == "margin" else None}
        r["strata"] = strata
        r["pit"] = {"mean": float(G["pit_m"].mean()), "var": float(G["pit_m"].var()), "nominal_var": 1 / 12} \
            if tgt == "margin" else None
        r["crps_model"] = float(G["crps_m" if tgt == "margin" else "crps_t"].mean())
        res[tgt] = r
    return res, G


def counterfactual(cand, G, pmfs):
    """Spread / ML / total Brier under (a) chronological linear mean recalibration mu* = a + b mu (expanding by slate,
    joint PMF shifted, shape kept), (b) market-consistent mean with model shape (oracle information; ML and non-main
    lines are the test contracts since the main line is matched by construction), (c) chronological scale of the
    margin / total marginal around its mean (s fitted on earlier slates by minimising z-variance)."""
    out = {}
    G = G.sort_values("slate_date").set_index("game_id")
    days = sorted(G["slate_date"].unique())
    shift_lin = {"m": {}, "t": {}}
    scale = {"m": {}, "t": {}}
    for d in days:
        tr = G[G["slate_date"] < d]
        te = G[G["slate_date"] == d]
        for k, mu, yv, sd in [("m", "mu_m", "M", "sd_m"), ("t", "mu_t", "T", "sd_t")]:
            if len(tr) < 100:
                continue
            X = np.column_stack([np.ones(len(tr)), tr[mu]])
            a, b = np.linalg.lstsq(X, tr[yv], rcond=None)[0]
            s = float(np.sqrt((((tr[yv] - (a + b * tr[mu])) / tr[sd]) ** 2).mean()))
            for gid, r in te.iterrows():
                shift_lin[k][gid] = (a + b * r[mu]) - r[mu]
                scale[k][gid] = s
    C = cand[cand["b"].isin(["SPREAD", "MONEYLINE", "GAME_TOTAL"])].copy()
    C = C[C["game_id"].isin(G.index)]
    arms = {}
    for arm in ["lin_mean", "lin_mean_scale", "market_mean", "market_mean_scale"]:
        ps = []
        for r in C.itertuples():
            d = pmfs[r.pmf_sha256][0]
            g = G.loc[r.game_id]
            k = "t" if r.b == "GAME_TOTAL" else "m"
            if arm.startswith("lin"):
                sh = shift_lin[k].get(r.game_id, np.nan)
            else:
                sh = (g["mu_t_mkt"] - g["mu_t"]) if k == "t" else (g["mu_m_mkt"] - g["mu_m"])
            sc = scale[k].get(r.game_id) if arm.endswith("scale") else None
            if pd.isna(sh) or (arm.endswith("scale") and sc is None):
                ps.append(np.nan)
                continue
            if k == "m":
                ps.append(contract_p(d, r.market_type, r.point, shift_m=sh, scale_m=sc))
            else:
                ps.append(contract_p(d, r.market_type, r.point, shift_t=sh, scale_t=sc))
        C[arm] = ps
    for key, S in [(k, g) for k, g in C.groupby("market_type")]:
        blk = {}
        for arm in ["lin_mean", "lin_mean_scale", "market_mean", "market_mean_scale"]:
            T = S[S[arm].notna()]
            if len(T) < 30:
                continue
            y, cl = T["y"].to_numpy(), T["game_id"].to_numpy()
            blk[arm] = {"vs_incumbent": paired(T[arm].to_numpy(), T["model_p"].to_numpy(), y, cl),
                        "vs_market": paired(T[arm].to_numpy(), T["fair_p"].to_numpy(), y, cl)}
        out[key] = blk
    out["notes"] = ("market_mean = model shape relocated to the market-consistent mean from the same-time main "
                    "lines (oracle diagnostic, not a forecast); on main SPREAD / GAME_TOTAL lines it reproduces the "
                    "market by construction, so MONEYLINE and ALT lines are the informative shape tests.")
    return out


# ============================================================================ main
def main():
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    if os.environ.get("MRD_ONLY") == "player":          # smoke test of the player path (writes to $MRD_OUT)
        pl = load_player()
        R = {"player": player_section(pl, player_pmf_check(pl))[0], "log": LOG, "bootstrap": B}
        json.dump(R, open(OUT + "/mrd_p0_player_smoke.json", "w"), indent=1, default=float)
        log("player smoke done", round(time.time() - t0))
        return
    finals, db = finals_and_conf()
    cand, best = load_game_evals()
    log("game candidates (first side, eligible)", len(cand), "official", len(best))
    pmfs = load_pmfs(set(cand["pmf_sha256"]) | set(best["pmf_sha256"].dropna()))
    tips = cand.drop_duplicates("game_id").set_index("game_id")["scheduled_tip_utc"].to_dict()
    days = sorted(set(cand["slate_date"].astype(str)))
    # quotes are filed by ET capture date; include the next day for late tips
    qdays = sorted(set(days) | {str((pd.Timestamp(d) + pd.Timedelta(days=1)).date()) for d in days})
    close = closing_quotes(qdays, tips)
    R = {"directive": "docs/operations/CBB_MARKET_RELATIVE_DEFICIT_CORRECTION.md §5", "seed": SEED, "bootstrap": B,
         "state_increment": db, "generated_at": pd.Timestamp.now(tz="UTC").isoformat()}
    R["game"], cand2 = game_section(cand, best, finals, pmfs, close)
    log("game section done", round(time.time() - t0))
    R["margin_total"], G = margin_section(cand2, finals, pmfs, close)
    log("margin section done", round(time.time() - t0))
    R["counterfactual"] = counterfactual(cand2, G, pmfs)
    log("counterfactual done", round(time.time() - t0))
    pl = load_player()
    chk = player_pmf_check(pl)
    R["player"], pl2 = player_section(pl, chk)
    log("player section done", round(time.time() - t0))
    R["log"] = LOG
    json.dump(R, open(OUT + "/mrd_p0_results.json", "w"), indent=1, default=float)
    G.to_parquet(OUT + "/mrd_p0_games.parquet", index=False)
    keep = ["game_id", "slate_date", "market_type", "book", "point", "model_p", "fair_p", "y", "pmf_sha256"]
    cand2[keep].to_parquet(OUT + "/mrd_p0_game_contracts.parquet", index=False)
    pl2.drop(columns=[c for c in pl2.columns if c in ("content_hash",)]).to_parquet(
        OUT + "/mrd_p0_player_contracts.parquet", index=False)
    log("done", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
