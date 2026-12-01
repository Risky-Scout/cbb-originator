"""S12: incumbent predictions in the GSP scoring schema (exp_home/exp_away/sd_m/sd_t/rho = sealed rho_mt), seasons >= 2024."""
import os, sys, time, pandas as pd
from pathlib import Path
from cbb_platform.game import params as GP
O = Path(os.environ["GSP_OUT"])
G = pd.read_parquet(O / "games.parquet")[["game_id", "season"]]
P = pd.read_parquet(O / "inc.parquet").merge(G, on="game_id")
P = P[P.season >= 2024]
pred = pd.DataFrame({"game_id": P.game_id, "exp_home": P.inc_home, "exp_away": P.inc_away, "sd_m": P.inc_sd_m, "sd_t": P.inc_sd_t,
                     "rho": float(GP.game_model()["variance"]["rho_mt"])})
pred.to_parquet(O / "pred_inc.parquet")
if len(sys.argv) > 1:
    import s12_gsp_score as S
    t = time.time(); s = S.score(pred.head(int(sys.argv[1]))); print("scored", len(s), "sec", round(time.time() - t, 1))
print(len(pred))
