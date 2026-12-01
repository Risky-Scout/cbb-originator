"""S12 P2: on-court teammate-dependent shot usage from CBBD substitution stints x shots (research; Droplet).

    s12_p2.py pairs SEASON     -> work/p2_pairs_{SEASON}.parquet
        per (game, team, i, j): seconds of i with j ON / OFF the floor, FGA of i with j ON / OFF (j a teammate)
    s12_p2.py factors FOLD     -> work/p2_factor_{FOLD}.parquet
        per harness row of FOLD whose team has a confirmed absence (rows12 absent / abs_team): point-in-time factor
        f_i = exp(sum_{j absent} log g_ij),  g_ij = [(F_off + A r_i) / (S_off + A)] / r_i,  r_i = F_i / S_i,
        using only games of the same season and team with tip < this game's tip (A = 2400 s shrinkage), clip [0.67, 1.5]
Elapsed game seconds: halves of 1200 s (period 1-2), overtimes of 300 s (period >= 3).
"""
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

WORK = Path("work")
A_SHRINK, CLIP = 2400.0, (0.67, 1.5)
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:.0f}s]", *a, flush=True)


def elapsed(period, sr):
    period, sr = np.asarray(period, float), np.asarray(sr, float)
    return np.where(period <= 2, (period - 1) * 1200 + (1200 - sr), 2400 + (period - 3) * 300 + (300 - sr))


def pairs(season):
    season = int(season)
    S = pd.read_parquet(WORK / "subs_2022p.parquet", filters=[("season", "=", season)])
    X = pd.read_parquet(WORK / "shots_2022p.parquet", columns=["g", "t", "p", "period", "sr"], filters=[("season", "=", season)])
    S["a"], S["b"] = elapsed(S["ip"], S["isr"]), elapsed(S["op"], S["osr"])
    S = S[(S["b"] > S["a"]) & S["p"].notna()]
    X["e"] = elapsed(X["period"], X["sr"])
    out = []
    xg = dict(tuple(X.groupby("g")))
    for (g, t), st in S.groupby(["g", "t"], sort=False):
        pl = st["p"].unique()
        if len(pl) < 5:
            continue
        idx = {p: k for k, p in enumerate(pl)}
        a, b, k = st["a"].to_numpy(), st["b"].to_numpy(), st["p"].map(idx).to_numpy()
        n = len(pl)
        # seconds both on: sum over stint pairs of overlap
        ov = np.maximum(0.0, np.minimum(b[:, None], b[None, :]) - np.maximum(a[:, None], a[None, :]))
        both = np.zeros((n, n))
        np.add.at(both, (k[:, None], k[None, :]), ov)
        sec = np.diag(both).copy()
        xs = xg.get(g)
        F_on = np.zeros((n, n)); F_tot = np.zeros(n)
        if xs is not None:
            xs = xs[(xs["t"] == t) & xs["p"].isin(idx)]
            if len(xs):
                e = xs["e"].to_numpy(); sh = xs["p"].map(idx).to_numpy()
                onm = np.zeros((len(e), n), bool)                      # who is on the floor at each shot
                for j in range(len(k)):
                    onm[:, k[j]] |= (e > a[j]) & (e <= b[j])
                np.add.at(F_tot, sh, 1.0)
                np.add.at(F_on, sh, onm.astype(float))
        I, J = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        m = I != J
        out.append(pd.DataFrame({"g": g, "t": t, "i": pl[I[m]], "j": pl[J[m]], "sec_i": sec[I[m]], "sec_on": both[I[m], J[m]],
                                 "fga_i": F_tot[I[m]], "fga_on": F_on[I[m], J[m]]}))
    P = pd.concat(out, ignore_index=True)
    P["sec_off"], P["fga_off"] = P["sec_i"] - P["sec_on"], P["fga_i"] - P["fga_on"]
    P.to_parquet(WORK / f"p2_pairs_{season}.parquet", index=False)
    log("pairs", season, len(P), "games", P["g"].nunique())


def factors(fold):
    season = int(fold[1:])
    d = pd.read_parquet(WORK / f"rows12_{fold}.parquet", columns=["game_id", "team_id", "player_id", "tip", "absent", "abs_team"])
    P = pd.read_parquet(WORK / f"p2_pairs_{season}.parquet")
    tips = d.drop_duplicates("game_id").set_index("game_id")["tip"]
    P["tip"] = P["g"].map(tips)
    P = P.dropna(subset=["tip"])
    aff = d[d["abs_team"]]
    res = []
    for (g, t), gp in aff.groupby(["game_id", "team_id"]):
        tip = gp["tip"].iloc[0]
        absent = set(gp.loc[gp["absent"], "player_id"])
        h = P[(P["t"] == t) & (P["tip"] < tip) & P["j"].isin(absent)]
        if not len(h):
            continue
        agg = h.groupby(["i", "j"])[["sec_i", "fga_i", "sec_off", "fga_off"]].sum()
        r = agg["fga_i"] / agg["sec_i"].clip(lower=1)
        gij = ((agg["fga_off"] + A_SHRINK * r) / (agg["sec_off"] + A_SHRINK)) / r.where(r > 0)
        lf = np.log(gij.clip(*CLIP)).fillna(0).groupby(level="i").sum()
        res.append(pd.DataFrame({"game_id": g, "team_id": t, "player_id": lf.index, "p2_factor": np.exp(lf.to_numpy()).clip(*CLIP)}))
    F = pd.concat(res, ignore_index=True) if res else pd.DataFrame(columns=["game_id", "team_id", "player_id", "p2_factor"])
    F = F[~F["player_id"].isin(d.loc[d["absent"], "player_id"])]
    F.to_parquet(WORK / f"p2_factor_{fold}.parquet", index=False)
    log("factors", fold, len(F), "teams", F[["game_id", "team_id"]].drop_duplicates().shape[0],
        "mean", float(F["p2_factor"].mean()) if len(F) else None, "sd", float(F["p2_factor"].std()) if len(F) else None)


if __name__ == "__main__":
    {"pairs": pairs, "factors": factors}[sys.argv[1]](sys.argv[2])
