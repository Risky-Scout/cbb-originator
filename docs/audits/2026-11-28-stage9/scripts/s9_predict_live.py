"""Apply the frozen TRAIN Hook A to the PROTECTED rows (no refit). s9_predict_live.py LIVE_ROWS HOOKA_JSON OUT"""
import json, sys
import numpy as np, pandas as pd
from cbb_platform.prod import rotation_s9 as R
import s9_common as C
rows, ha, out = sys.argv[1:4]
h = json.load(open(ha))
d = pd.read_parquet(rows)
d = d[d["eligible"]].copy()
X, _ = C.designA(d, h["standardization"])
beta = np.array(list(h["coef"].values()))
d["pA"] = R.sigmoid(X @ beta)
assert np.isfinite(d["pA"]).all()
d[["fold_id", "game_id", "team_id", "player_id", "pA"]].to_parquet(out, index=False)
print(len(d), float(d["p_play"].mean()), float(d["pA"].mean()), float(d["played"].mean()))
