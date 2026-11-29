"""Stage 09 Hook C estimation (TRAIN = F2024 + F2025): start-conditioned standardized-residual quantile maps by the PS2
min_mu bands, and the out-of-set reservoir (minutes of players outside the eligible candidate set, per regulation 40).
No optimizer: empirical quantiles and moments only.

    s9_hookC.py ROWS PS2_QMAP_JSON OUT_JSON
"""
import json, sys
import numpy as np, pandas as pd
from cbb_platform.prod import rotation_s9 as R

rows, qmap_path, out = sys.argv[1:4]
d = pd.read_parquet(rows)
tr = d[d["fold_id"].isin(["F2024", "F2025"])].copy()
edges = np.asarray(json.load(open(qmap_path))["edges"], float)
tc = tr[tr["eligible"] & (tr["played"] == 1) & tr["y_min"].notna()]
z = ((tc["y_min"] - tc["min_mu"]) / tc["min_sigma"]).to_numpy()
assert np.isfinite(z).all()
band = np.clip(np.searchsorted(edges, tc["min_mu"].to_numpy(), side="right") - 1, 0, len(edges) - 1)
s = tc["starter"].to_numpy()
Q = R.residual_qmaps(z, band, s, len(edges))
cells = {f"{b}|{k}": {"n": int(((band == b) & (s == k)).sum()),
                      "z_mean": float(z[(band == b) & (s == k)].mean()) if ((band == b) & (s == k)).any() else None,
                      "z_sd": float(z[(band == b) & (s == k)].std()) if ((band == b) & (s == k)).any() else None,
                      "pooled_fallback": bool(((band == b) & (s == k)).sum() < 200)}
         for b in range(len(edges)) for k in (0, 1)}
tr["covm"] = tr["box_min"].fillna(0) * tr["eligible"]
tm = tr.groupby(["game_id", "team_id"]).agg(cov=("covm", "sum"), ot=("ot", "first"), tot=("box_min", "sum"))
dur = 40 + 5 * tm["ot"].fillna(0)
unc = (5 * dur - tm["cov"]).clip(lower=0) * 40 / dur
box_sum_dev = (tm["tot"] - 5 * dur)
res = {"train": "F2024 + F2025", "played_rows": int(len(tc)), "band_edges": edges.tolist(), "cells": cells,
       "q": {f"{b}|{k}": Q[(b, k)].tolist() for (b, k) in Q},
       "reservoir_per40": {"mean": float(unc.mean()), "var": float(unc.var()), "p_gt_1": float((unc > 1).mean()),
                           "p90": float(unc.quantile(.9)), "team_games": int(len(unc))},
       "box_conservation_check": {"team_games": int(len(tm)), "share_abs_dev_le_1min": float((box_sum_dev.abs() <= 1).mean()),
                                  "median_dev": float(box_sum_dev.median())}}
json.dump(res, open(out, "w"), indent=1)
print(json.dumps({k: v for k, v in res.items() if k != "q"}, indent=1))
