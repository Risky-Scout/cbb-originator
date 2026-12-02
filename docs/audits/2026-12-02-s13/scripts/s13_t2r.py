"""S13 T2R (PROTOCOL_S13.json): point-in-time weekly RAPM from compact 2024-2025 stints; absent-player team features.

Mac, numpy only (ridge solved by conjugate gradient on the normal equations; X has 10 nonzeros per row).
    s13_t2r.py lambda    -> results/t2r_lambda.json     ridge lambda in {1000, 3000, 10000} by 2024 next-week stint error
    s13_t2r.py features  -> OUT/t2r_feat.parquet          per team-game O (offence lost), X (defence lost), n_abs
Inputs (OUT): t2r_stints.parquet (s13_extract stints), s12_games.parquet, s12_pbox_hist.parquet (S12 GSP cache copies).
"""
import json
import os
import sys
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve()
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))
from cbb_platform.walkforward import config as WC  # noqa: E402

OUT = Path(os.environ.get("S13_OUT", ROOT / "data/qa/s13"))
RES = HERE.parents[1] / "results"
LAMBDAS = (1000.0, 3000.0, 10000.0)
SHARE, NPREV, NMIN = float(os.environ.get("S13_SHARE", "0.15")), 10, 3
SFX = "_a1" if SHARE != 0.15 else ""


def load():
    g = pd.read_parquet(OUT / "s12_games.parquet", columns=["game_id", "season", "game_date_et", "tip_utc", "home", "away",
                                                             "home_pts", "away_pts", "knowable_at", "poss_game"])
    s = pd.read_parquet(OUT / "t2r_stints.parquet").merge(
        g[["game_id", "home_pts", "away_pts", "knowable_at", "poss_game"]].rename(columns={"home_pts": "hg", "away_pts": "ag"}),
        on="game_id", how="inner")
    tot = s.groupby("game_id")[["home_pts", "away_pts"]].transform("sum")
    swap = (abs(tot.home_pts - s.hg) + abs(tot.away_pts - s.ag)) > (abs(tot.home_pts - s.ag) + abs(tot.away_pts - s.hg))
    sw = swap.to_numpy()
    h5, a5 = s.h5.to_numpy(object), s.a5.to_numpy(object)
    s["h5"], s["a5"] = np.where(sw, a5, h5), np.where(sw, h5, a5)
    hp, ap = s.home_pts.to_numpy(), s.away_pts.to_numpy()
    s["home_pts"], s["away_pts"] = np.where(sw, ap, hp), np.where(sw, hp, ap)
    s["poss"] = s.seconds / 2400.0 * s.poss_game
    full = np.array([all(x is not None for x in h) and all(x is not None for x in a) for h, a in zip(s.h5, s.a5)])
    global NULL_DROPPED
    NULL_DROPPED = int((~full).sum())
    s = s[(s.poss > 0) & full].reset_index(drop=True)
    players = sorted(set(np.concatenate(s.h5.to_numpy())) | set(np.concatenate(s.a5.to_numpy())))
    ix = {p: i for i, p in enumerate(players)}
    H = np.array([[ix[p] for p in r] for r in s.h5], dtype=np.int32)
    A = np.array([[ix[p] for p in r] for r in s.a5], dtype=np.int32)
    return g, s, players, H, A, int(swap.sum())


def design(s, H, A, P):
    """Two rows per stint: (offence 5, defence 5, y per 100, poss)."""
    off = np.vstack([H, A]); dfn = np.vstack([A, H]) + P
    y = np.concatenate([100.0 * s.home_pts / s.poss, 100.0 * s.away_pts / s.poss])
    w = np.concatenate([s.poss, s.poss]).astype(float)
    kt = np.concatenate([s.knowable_at.to_numpy(), s.knowable_at.to_numpy()])
    gid = np.concatenate([s.game_id.to_numpy(), s.game_id.to_numpy()])
    return np.hstack([off, dfn]), y.to_numpy() if hasattr(y, "to_numpy") else y, w, kt, gid


def ridge(cols, y, w, n, lam, iters=300, tol=1e-8):
    mu = float(np.sum(w * y) / np.sum(w)); r = y - mu
    def xv(b):
        return b[cols].sum(1)
    def xtu(u):
        return np.bincount(cols.ravel(), np.repeat(u, cols.shape[1]), n)
    b = np.zeros(n); rhs = xtu(w * r)
    res = rhs.copy(); p = res.copy(); rs = res @ res
    for _ in range(iters):
        Ap = xtu(w * xv(p)) + lam * p
        a = rs / (p @ Ap); b += a * p; res -= a * Ap
        rn = res @ res
        if np.sqrt(rn) < tol * np.sqrt(rhs @ rhs):
            break
        p = res + (rn / rs) * p; rs = rn
    return mu, b


def weekly_cutoffs(g, season):
    d = g[g.season == season].game_date_et.dt.date
    mondays = sorted({x - pd.Timedelta(days=x.weekday()) for x in d})
    return [pd.Timestamp(WC.refit_cutoff(m)) for m in mondays]


def fit_at(cols, y, w, kt, cut, n, lam):
    k = kt < cut
    if not k.any():
        return 0.0, np.zeros(n)
    age = ((cut - pd.to_datetime(pd.Series(kt[k]), utc=True)).dt.total_seconds() / 86400.0).to_numpy()
    return ridge(cols[k], y[k], w[k] * np.exp(-age / 365.0), n, lam)


def cmd_lambda():
    g, s, players, H, A, nsw = load()
    P = len(players); n = 2 * P
    cols, y, w, kt, gid = design(s, H, A, P)
    cuts = weekly_cutoffs(g, 2024)
    kt_ts = pd.to_datetime(pd.Series(kt), utc=True)
    out = {"swapped_stints": nsw, "stints_dropped_null_player": NULL_DROPPED, "players": P, "rows": int(len(y)), "weeks": len(cuts), "err": {}}
    for lam in LAMBDAS:
        se = ws = 0.0
        for c0, c1 in zip(cuts[2:-1], cuts[3:]):
            mu, b = fit_at(cols, y, w, kt, c0, n, lam)
            k = ((kt_ts >= c0) & (kt_ts < c1)).to_numpy()
            pred = mu + b[cols[k]].sum(1)
            se += float(np.sum(w[k] * (y[k] - pred) ** 2)); ws += float(w[k].sum())
        out["err"][str(int(lam))] = se / ws
        print(lam, se / ws, flush=True)
    out["lambda"] = float(min(LAMBDAS, key=lambda L: out["err"][str(int(L))]))
    json.dump(out, open(RES / "t2r_lambda.json", "w"), indent=1)
    print(json.dumps(out))


def absent_features(g, box, coef_for):
    """S12 T2 absence rule with RAPM values. coef_for(game_id) -> (o, d) arrays indexed by player id dict."""
    G = g[g.season.isin([2024, 2025])]
    tg = pd.concat([G[["game_id", "season", "tip_utc", "home"]].rename(columns={"home": "team_id"}),
                    G[["game_id", "season", "tip_utc", "away"]].rename(columns={"away": "team_id"})]).sort_values("tip_utc")
    B = box[box.game_id.isin(G.game_id)]
    bx = dict(tuple(B.groupby(["season", "team_id"])))
    rows = []
    for (sn, t), gs in tg.groupby(["season", "team_id"], sort=False):
        b = bx.get((sn, t)); ids = gs.game_id.to_numpy()
        O = np.zeros(len(ids)); X = np.zeros(len(ids)); NA = np.zeros(len(ids), int)
        if b is not None and len(b):
            M = b.pivot_table(index="game_id", columns="player_id", values="minutes", aggfunc="sum").reindex(ids).fillna(0.0)
            has = b.groupby("game_id").size().reindex(ids).fillna(0).to_numpy() > 0
            Mv = M.to_numpy(float); pids = M.columns.to_numpy(); done = np.flatnonzero(has)
            for k in range(len(ids)):
                prev = done[done < k][-NPREV:]
                if len(prev) < NMIN:
                    continue
                m = Mv[prev].sum(0); tm = m.sum()
                if tm <= 0:
                    continue
                share = m / tm
                ab = (share >= SHARE) & (Mv[prev[-1]] <= 0)
                if ab.any():
                    o, d = coef_for(ids[k], pids[ab])
                    O[k] = float(np.sum(5 * share[ab] * o)); X[k] = float(np.sum(5 * share[ab] * d)); NA[k] = int(ab.sum())
        rows.append(pd.DataFrame({"game_id": ids, "team_id": t, "O": O, "X": X, "n_abs": NA}))
    return pd.concat(rows, ignore_index=True)


def cmd_features():
    lam = json.load(open(RES / "t2r_lambda.json"))["lambda"]
    g, s, players, H, A, _ = load()
    P = len(players); n = 2 * P; pix = {p: i for i, p in enumerate(players)}
    cols, y, w, kt, gid = design(s, H, A, P)
    fits = {}
    for sn in (2024, 2025):
        for c in weekly_cutoffs(g, sn):
            fits[c] = fit_at(cols, y, w, kt, c, n, lam)[1]
            print(sn, c, flush=True)
    cut_list = sorted(fits)
    gcut = {}
    for r in g[g.season.isin([2024, 2025])].itertuples():
        rc = pd.Timestamp(WC.refit_cutoff(r.game_date_et.date()))
        prior = [c for c in cut_list if c <= rc]
        gcut[r.game_id] = prior[-1] if prior else None
    def coef_for(game_id, pids):
        c = gcut.get(game_id)
        if c is None:
            return np.zeros(len(pids)), np.zeros(len(pids))
        b = fits[c]; ii = np.array([pix.get(p, -1) for p in pids])
        o = np.where(ii >= 0, b[np.maximum(ii, 0)], 0.0); d = np.where(ii >= 0, b[P + np.maximum(ii, 0)], 0.0)
        return o, d
    box = pd.read_parquet(OUT / "s12_pbox_hist.parquet", columns=["game_id", "team_id", "player_id", "season", "minutes"])
    F = absent_features(g, box, coef_for)
    F.to_parquet(OUT / f"t2r_feat{SFX}.parquet", index=False)
    last = fits[cut_list[-1]]
    print("t2r_feat", len(F), "nonzero", int((F.n_abs > 0).sum()), "coef sd off/def", round(float(last[:P].std()), 3), round(float(last[P:].std()), 3))


if __name__ == "__main__":
    {"lambda": cmd_lambda, "features": cmd_features}[sys.argv[1]]()
