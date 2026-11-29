"""S10 Checkpoint B / Gate 6 G6_LOC (PROTOCOL_CHECKPOINT_B.json gate6): market-independent calibration of the game means
by games-played band, fitted by OLS of realized on predicted on the 2024 + 2025 walk-forward (production configuration),
scored on the 2026-27 live development season with the sealed variance law (Gaussian proxy of GameJointPMF).
Market lines are used only for scoring.
    ckb_gate6_loc.py OUT_JSON
"""
import json, sys
import numpy as np, pandas as pd
from scipy.stats import norm

out = sys.argv[1]
d = pd.read_parquet("data/qa/large/game_20261125/g1_TP1P.parquet")
d = d[np.isfinite(d["y_m"]) & np.isfinite(d["pm"]) & np.isfinite(d["pt"])].copy()
d["ET"] = d["exp_home"] + d["exp_away"]
d["band"] = pd.cut(d["ngp"], [-1, 2, 5, 10, 999], labels=["0-2", "3-5", "6-10", "11+"]).astype(str)
v = json.load(open("cbb_platform/game/params/game_model.json"))["variance"]
TR, TE = d["season"].isin([2024, 2025]), d["season"] == 2027


def sd(a, c, tau, k, n, et):
    return a * (1 + c * np.exp(-n / tau)) * (et / 142.0) ** k


coef = {}
for b, g in d[TR].groupby("band"):
    cm = np.polyfit(g["pm"], g["y_m"], 1); ct = np.polyfit(g["pt"], g["y_t"], 1)
    coef[b] = {"n": int(len(g)), "margin": {"slope": float(cm[0]), "intercept": float(cm[1])}, "total": {"slope": float(ct[0]), "intercept": float(ct[1])}}
x = d[TE].copy()
x["pm2"] = [coef[b]["margin"]["intercept"] + coef[b]["margin"]["slope"] * p for b, p in zip(x["band"], x["pm"])]
x["pt2"] = [coef[b]["total"]["intercept"] + coef[b]["total"]["slope"] * p for b, p in zip(x["band"], x["pt"])]
sm = sd(v["a_m"], v["c_m"], v["tau_m"], v["k_m"], x["ngp"].to_numpy(float), x["ET"].to_numpy())
st = sd(v["a_t"], v["c_t"], v["tau_t"], v["k_t"], x["ngp"].to_numpy(float), x["ET"].to_numpy())


def crps(y, mu, s):
    z = (y - mu) / s
    return s * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi))


gid = x["game_id"].to_numpy(); g = pd.factorize(gid)[0]; G = g.max() + 1
W = np.random.default_rng(20261129).multinomial(G, np.full(G, 1 / G), size=1000).astype(float)


def boot(v, m=None):
    m = np.ones(len(v), bool) if m is None else m
    vv = np.where(m, v, 0.0)
    bb = (W @ np.bincount(g, vv, G)) / np.maximum(W @ np.bincount(g, m.astype(float), G), 1e-12)
    return [float(v[m].mean()), float(np.quantile(bb, .025)), float(np.quantile(bb, .975))]


res = {"fit": coef, "n_eval": int(len(x))}
res["margin_crps"] = boot(crps(x["y_m"].to_numpy(), x["pm2"].to_numpy(), sm) - crps(x["y_m"].to_numpy(), x["pm"].to_numpy(), sm))
res["total_crps"] = boot(crps(x["y_t"].to_numpy(), x["pt2"].to_numpy(), st) - crps(x["y_t"].to_numpy(), x["pt"].to_numpy(), st))
for nm, line, ycol, push, mcol, s_, sign in (("spread", "close_spread", "y_cover", "push_ats", "m", sm, -1), ("total_ou", "close_total", "y_over", "push_ou", "t", st, 1)):
    L = x[line].to_numpy(float); y = x[ycol].to_numpy(float)
    ok = np.isfinite(L) & np.isfinite(y) & ~x[push].to_numpy(bool)
    thr = sign * L
    p0 = 1 - norm.cdf((thr - x[f"p{mcol}"].to_numpy()) / s_); p1 = 1 - norm.cdf((thr - x[f"p{mcol}2"].to_numpy()) / s_)
    res[f"{nm}_brier"] = boot((p1 - y) ** 2 - (p0 - y) ** 2, ok)
    res[f"{nm}_levels"] = {"n": int(ok.sum()), "base": float(((p0 - y) ** 2)[ok].mean()), "cand": float(((p1 - y) ** 2)[ok].mean())}
res["bias_eval"] = {"margin_base": float((x["y_m"] - x["pm"]).mean()), "margin_cand": float((x["y_m"] - x["pm2"]).mean()),
                    "total_base": float((x["y_t"] - x["pt"]).mean()), "total_cand": float((x["y_t"] - x["pt2"]).mean())}
mc, tc = res["margin_crps"], res["total_crps"]
res["ACCEPT_G6_LOC"] = bool(mc[2] <= 0 and tc[2] <= 0 and (mc[2] < 0 or tc[2] < 0) and res["spread_brier"][1] <= 0 and res["total_ou_brier"][1] <= 0)
json.dump(res, open(out, "w"), indent=1)
print(json.dumps({k: res[k] for k in res if k != "fit"}, indent=0))
print({b: (c["n"], round(c["margin"]["slope"], 3), round(c["total"]["slope"], 3), round(c["total"]["intercept"], 1)) for b, c in coef.items()})
