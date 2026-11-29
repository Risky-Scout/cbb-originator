"""Summarize the TRAIN selection grid (F2025 1000-game sample): D arm vs B and C0 on identical draws."""
import glob, json, re, sys
import numpy as np, pandas as pd
out = sys.argv[1]
rows = []
for f in sorted(glob.glob("data/qa/large/stage09_work/select_g*_k*_w*.parquet")):
    if f.endswith("_team.parquet"):
        continue
    g, k, w = re.search(r"select_g([\d.]+)_k([\d.]+)_w(\w+|[\d.]+)\.parquet", f).groups()
    e = pd.read_parquet(f); tm = pd.read_parquet(f.replace(".parquet", "_team.parquet"))
    pl = e["played"] > 0
    r = {"gamma": float(g), "kappa": float(k), "wR": w, "rows": len(e), "played": int(pl.sum())}
    for a in ("B", "C0", "D"):
        r[f"{a}_crps_cond"] = float(np.nanmean(e.loc[pl, f"{a}_crps_cond"]))
        r[f"{a}_crps_unc"] = float(e[f"{a}_crps_unc"].mean())
        r[f"{a}_bias_cond"] = float(np.nanmean((e[f"{a}_emin_cond"] - e["y_min0"])[pl]))
        op = pl & (e["tgi"] <= 2); hp = pl & (e["p_play"] > 0.97)
        r[f"{a}_bias_openers"] = float(np.nanmean((e[f"{a}_emin_cond"] - e["y_min0"])[op]))
        r[f"{a}_bias_p97"] = float(np.nanmean((e[f"{a}_emin_cond"] - e["y_min0"])[hp]))
        for t in ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS"):
            m = pl & (e["role_diagnostic"] == t)
            r[f"{a}_crps_cond_{t}"] = float(np.nanmean(e.loc[m, f"{a}_crps_cond"]))
        r[f"{a}_cons_viol"] = float(tm[f"{a}_conservation_viol_10"].mean())
        r[f"{a}_active_minus_5D"] = float(tm[f"{a}_min_sum_dev_mean"].mean())
    rows.append(r)
df = pd.DataFrame(rows).sort_values("D_crps_cond")
df.to_csv(out, index=False)
pd.set_option("display.width", 250)
print(df[["gamma", "kappa", "wR", "B_crps_cond", "C0_crps_cond", "D_crps_cond", "D_crps_unc", "B_crps_unc", "D_bias_cond",
          "D_bias_openers", "D_bias_p97", "B_bias_p97", "D_active_minus_5D"]].to_string(index=False))
