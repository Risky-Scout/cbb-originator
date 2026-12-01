"""S12 game calibration on 2027 live (exposed): incumbent PMF scored with the production joint (gsp_score unchanged)."""
import os, json, numpy as np, pandas as pd
from pathlib import Path
import s12_gsp_score as S
O = Path(os.environ["GSP_OUT"])
G = pd.read_parquet(O / "games.parquet")[["game_id", "season"]]
P = pd.read_parquet(O / "pred_inc.parquet").merge(G, on="game_id")
s = S.score(P[P.season == 2027].drop(columns="season"))
s.to_parquet(O / "scored_inc_2027.parquet")
def cal(p, y):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4); y = np.asarray(y, float); X = np.c_[np.ones(len(p)), np.log(p / (1 - p))]; b = np.zeros(2)
    for _ in range(25):
        mu = 1 / (1 + np.exp(-X @ b)); W = mu * (1 - mu); b += np.linalg.solve(X.T @ (X * W[:, None]) + 1e-9 * np.eye(2), X.T @ (y - mu))
    return [round(float(b[0]), 3), round(float(b[1]), 3)]
out = {"n": int(len(s))}
for c in ("in80_m", "in90_m", "in80_t", "in90_t"):
    out[c] = round(float(s[c].mean()), 4)
out["crps_m"], out["crps_t"] = round(float(s.crps_m.mean()), 3), round(float(s.crps_t.mean()), 3)
for p, y, k in (("p_cover", "y_cover", "ats"), ("p_over", "y_over", "ou")):
    if p in s:
        m = s[p].notna() & ~s.get("push_" + k, pd.Series(False, index=s.index)).fillna(False).astype(bool)
        out[k] = {"n": int(m.sum()), "mean_p": round(float(s.loc[m, p].mean()), 4), "hit": round(float(s.loc[m, y].mean()), 4), "calib_int_slope": cal(s.loc[m, p], s.loc[m, y])}
json.dump(out, open(Path(os.environ["GSP_RES"]) / "calib_inc_2027.json", "w"), indent=1)
print(json.dumps(out))
