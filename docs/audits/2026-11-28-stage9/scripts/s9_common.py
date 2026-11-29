"""Stage 09 shared design functions (training-data-only standardization is applied by the callers)."""
import numpy as np, pandas as pd
from cbb_platform.prod import rotation_s9 as R

SEED = 20261129
CUT = pd.Timestamp("2025-02-01", tz="UTC")     # inner time split of F2025 (fit < CUT <= validate)


def featA(d):
    miss, n = d["h_miss_streak"].fillna(0), d["h_app_n"].fillna(0)
    lp0 = pd.Series(R.logit(d["p_play"]), index=d.index)
    tier = d["role_diagnostic"]
    X = pd.DataFrame({
        "abs_new": ((miss == 1) & (n > 0)).astype(float),
        "abs_2_3": (miss.between(2, 3) & (n > 0)).astype(float),
        "abs_4p": ((miss >= 4) & (n > 0)).astype(float),
        "never_appeared": ((n == 0) & (d["tgi"] > 0)).astype(float),
        "opener": (d["tgi"] == 0).astype(float),
        "early_1_4": d["tgi"].between(1, 4).astype(float),
        "st_l5": d["h_st_l5"].fillna(0.0),
        "app_l5": d["h_app_l5"].fillna(0.0),
        "rotation": (tier == "ROTATION_6_8").astype(float),
        "bench": (tier == "BENCH_9PLUS").astype(float),
        "lp0_x_rotation": lp0 * (tier == "ROTATION_6_8"),
        "lp0_x_bench": lp0 * (tier == "BENCH_9PLUS"),
        "abs_new_x_st_l5": ((miss == 1) & (n > 0)) * d["h_st_l5"].fillna(0.0),
        "cold_early": (d["cold_start_class"] == "COLD_EARLY_SEASON").astype(float),
        "cold_no_history": (d["cold_start_class"] == "COLD_NO_HISTORY").astype(float),
        "cold_transfer": (d["cold_start_class"] == "COLD_TRANSFER_IN").astype(float),
    }, index=d.index)
    return lp0.to_numpy(), X


def designA(d, st=None):
    lp0, X = featA(d)
    if st is None:
        st = {"mean": X.mean().tolist(), "sd": X.std().replace(0, 1).tolist(), "cols": list(X.columns)}
    Z = (X.to_numpy() - np.array(st["mean"])) / np.array(st["sd"])
    return np.column_stack([np.ones(len(d)), lp0, Z]), st


def featB(d, pA):
    tg = d["tgi"].clip(lower=1)
    mm = d["min_mu"] / 10.0
    return pd.DataFrame({
        "logit_pA": R.logit(np.asarray(pA)), "st_l5": d["h_st_l5"].fillna(0.0), "st_last": d["h_st_last"].fillna(0.0),
        "st_season": (d["h_st_n"].fillna(0) / tg).where(d["tgi"] > 0, 0.0),
        "min_mu10": mm, "min_mu10_sq": mm ** 2, "log1p_miss": np.log1p(d["h_miss_streak"].fillna(0)),
        "opener_x_min_mu10": (d["tgi"] == 0) * mm, "never_appeared": ((d["h_app_n"].fillna(0) == 0) & (d["tgi"] > 0)).astype(float),
        "min_l3_10": (d["h_min_l3"].fillna(d["min_mu"]) / 10.0)}, index=d.index)


def team_tensor(d, F):
    key = d["game_id"] + "|" + d["team_id"]
    codes, uk = pd.factorize(key)
    pos = d.groupby(codes).cumcount().to_numpy()
    T, N, P = len(uk), int(pos.max()) + 1, F.shape[1]
    X = np.zeros((T, N, P)); M = np.zeros((T, N), bool); Y = np.zeros((T, N))
    X[codes, pos] = F.to_numpy(); M[codes, pos] = True; Y[codes, pos] = d["starter"].to_numpy()
    return X, M, Y, codes, pos




def ll(y, p):
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))
