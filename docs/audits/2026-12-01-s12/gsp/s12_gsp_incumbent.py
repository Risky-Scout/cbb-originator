"""RESEARCH ONLY (CBB-GSP-20261130): incumbent cbb-game-model-1.3.0 point-in-time walk on 2024, 2025, 2026, 2027.
Sealed ratings params, prior chain from 2014 with GC3 carry, sealed TP1P prior for 2027, sealed variance model.
Output inc.parquet: game_id, exp_home, exp_away, ngp, sd_m, sd_t, rho."""
import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd

from cbb_platform import config as C
from cbb_platform.game import forecast as GF, model as GMod, params as GP, ratings as GR
from cbb_platform.game.research import backtest as BT
from cbb_platform.walkforward import config as WC

OUT = __import__("pathlib").Path(__import__("os").environ.get("GSP_OUT", "work"))
gm = GP.game_model()
R = gm["ratings"]
rp = GR.RatingParams(**{k: R[k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry", "lam_league",
                                          "carry_level", "carry_pace")})
V = GMod.VarianceParams(**gm["variance"])


def walk(g, pri):
    rows = []
    for d, day in g.groupby(g["game_date_et"].dt.date):
        cut = pd.Timestamp(WC.refit_cutoff(d))
        day = day[day["tip_utc"] >= cut]
        if not len(day):
            continue
        r = GR.fit(g, cut, pri, rp)
        pr = r.predict(day["home"].to_numpy(), day["away"].to_numpy(), day["neutral"].to_numpy())
        k = g[g.knowable_at < cut]
        c = pd.concat([k.home, k.away]).value_counts()
        out = pd.DataFrame({"game_id": day["game_id"].to_numpy(), "inc_home": pr["exp_home"].to_numpy(),
                            "inc_away": pr["exp_away"].to_numpy(), "inc_poss": pr["poss"].to_numpy(),
                            "ngp": np.minimum(day.home.map(c).fillna(0).to_numpy(), day.away.map(c).fillna(0).to_numpy())})
        rows.append(out)
    return pd.concat(rows, ignore_index=True)


if __name__ == "__main__":
    G = pd.read_parquet(OUT / "games.parquet")
    chain = BT.prior_chain(G[G.season <= 2026], R["prior_chain_first_season"], 2026, rp)
    P = []
    for s in (2024, 2025, 2026):
        P.append(walk(G[G.season == s], chain[s]))
        print(s, len(P[-1]), flush=True)
    P.append(walk(G[G.season == 2027], GF.prior(2027)))
    P = pd.concat(P, ignore_index=True)
    sd = [V.sd(h + a, n) for h, a, n in zip(P.inc_home, P.inc_away, P.ngp)]
    P["inc_sd_m"] = [x[0] for x in sd]
    P["inc_sd_t"] = [x[1] for x in sd]
    P.to_parquet(OUT / "inc.parquet")
    print(len(P))
