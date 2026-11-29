"""§11 PTS zero-mass decomposition on played rows (conditional on playing, as the priced PMF), INC law:
   forecast P0 = E_m~model[P(0 | m)]  ->  P0 at REALIZED minutes E[P(0 | m_real)] (B: minutes component)
   -> realized zero rate (C: conditional scoring component). A (non-participation) on all rows: unconditional
   P(PTS = 0) = (1 - p) + p P0 vs realized, with the participation calibration gap isolated.
    s9_pts_zero.py ROWS EVAL STRUCT OUT"""
import json, sys
import numpy as np, pandas as pd
from scipy.special import gammaln
rows, ev, struct, out = sys.argv[1:5]
s = json.load(open(struct))
beta = s["structure"]["glm"]["stats"]["PTS"]["coef"]["log_minutes_ratio"]; phi = s["conditional_dispersion"]["PTS"]["phi"]
e = pd.read_parquet(ev)
r = pd.read_parquet(rows, columns=["game_id", "team_id", "player_id", "PTS_mu", "fold_id"]).query("fold_id == 'F2026'")
e = e.merge(r.drop(columns="fold_id"), on=["game_id", "team_id", "player_id"])
def p0(lam):
    rr = 1 / phi
    return np.exp(rr * np.log(rr / (rr + lam)))
pl = e["played"] > 0
res = {}
for name, m in [("ALL", pl)] + [(t, pl & (e["role_diagnostic"] == t)) for t in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS")]:
    x = e[m]
    f_model = float(x["INC_P_PTS0"].mean())
    lam_real = x["PTS_mu"] * (np.maximum(x["y_min0"], 1.0) / x["min_mu"]) ** beta
    f_realmin = float(p0(lam_real).mean())
    realized = float((x["y_PTS"] == 0).mean())
    low_f, low_y = float(x["INC_p_low5"].mean()), float((x["y_min0"] < 5).mean())
    res[name] = {"n": int(len(x)), "forecast_P0_given_play": f_model, "P0_at_realized_minutes": f_realmin, "realized": realized,
                 "B_minutes_component": f_realmin - f_model, "C_conditional_scoring_component": realized - f_realmin,
                 "share_B": (f_realmin - f_model) / (realized - f_model), "share_C": (realized - f_realmin) / (realized - f_model),
                 "P_min_lt5_forecast": low_f, "P_min_lt5_realized": low_y}
# A: unconditional, all eligible rows
for a in ("INC", "B"):
    p = e[f"{a}_p"].to_numpy()
    P0 = np.where(pl, e["INC_P_PTS0"], np.nan)
    p0_pl = float(np.nanmean(P0))
    unc_f = float(((1 - p) + p * p0_pl).mean())
    unc_y = float(((~pl) | (e["y_PTS"] == 0)).mean())
    res[f"A_unconditional_{a}"] = {"forecast_unconditional_P0": unc_f, "realized": unc_y,
                                   "participation_gap_mean_p_minus_played": float(p.mean() - pl.mean())}
json.dump(res, open(out, "w"), indent=1)
print(json.dumps(res, indent=1))
