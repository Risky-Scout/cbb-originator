#!/usr/bin/env python3
"""ACC-0 repeatability check on the existing S12 walk-forward folds (rows12_F2025/F2026: native incumbent predictions + outcomes).
Same tier summaries as acc_player.py (native minutes mu_nat, PTS_mu_nat; R_RD minutes not applied). Read-only; prints only."""
import numpy as np, pandas as pd
W = "/var/lib/sports-models/cbb-originator/qa/s12-20261201/work"
rng = np.random.default_rng(20261205)
def boot(df, f, B=300):
    u, inv = np.unique(df["game_id"].to_numpy(), return_inverse=True)
    order = np.argsort(inv); bounds = np.searchsorted(inv[order], np.arange(len(u) + 1))
    idx = [order[bounds[i]:bounds[i + 1]] for i in range(len(u))]
    vals = [f(df.iloc[np.concatenate([idx[i] for i in rng.integers(0, len(u), len(u))])]) for _ in range(B)]
    return [round(float(f(df)), 4), round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4)]
for F in ("F2025", "F2026"):
    R = pd.read_parquet(f"{W}/rows12_{F}.parquet", columns=["game_id", "player_id", "eligible", "cold_start_class", "played", "y_min",
        "y_PTS", "p_nat", "mu_nat", "PTS_mu_nat", "role_tier", "absent", "abs_team", "h_app_n"])
    R = R[R["eligible"].astype(bool) & ~R["absent"].fillna(False).astype(bool)]
    pl = R[R["played"].astype(bool) & (R["y_min"] >= 5) & (R["mu_nat"] >= 3)]
    print(F, "rows", len(R), "played>=5", len(pl), "games", R["game_id"].nunique())
    ratio = lambda d: (d["y_PTS"].sum() / d["y_min"].sum()) / (d["PTS_mu_nat"].sum() / d["mu_nat"].sum())
    gm = lambda d: (d["y_PTS"] - d["PTS_mu_nat"] * d["y_min"] / d["mu_nat"]).mean()
    mb = lambda d: (d["y_min"] - d["mu_nat"]).mean()
    for lab, S in [("ALL", pl)] + [(f"tier={t}", pl[pl["role_tier"] == t]) for t in sorted(pl["role_tier"].dropna().unique())] + \
                  [(f"cold={t}", pl[pl["cold_start_class"] == t]) for t in sorted(pl["cold_start_class"].dropna().unique())] + \
                  [("teammate_absent", pl[pl["abs_team"].fillna(False).astype(bool)]), ("no_absent", pl[~pl["abs_team"].fillna(False).astype(bool)])]:
        if len(S) < 50: print(" ", lab, len(S)); continue
        print(f"  {lab:28s} n {len(S):6d} games {S['game_id'].nunique():5d} pts/min ratio {boot(S, ratio)}  pts|min bias {boot(S, gm)}  min bias(played>=5) {boot(S, mb)}")
