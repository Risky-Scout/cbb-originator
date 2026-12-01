"""S12: reconstruction check vs GSP published incumbent-minus-close margin/total MSE gaps (2024 +5.92/+8.17, 2025 +9.12/+9.53)."""
import os, json, numpy as np, pandas as pd
from pathlib import Path
O = Path(os.environ["GSP_OUT"])
G = pd.read_parquet(O / "games.parquet")[["game_id", "season", "home_pts", "away_pts"]]
P = pd.read_parquet(O / "inc.parquet").merge(G, on="game_id").merge(pd.read_parquet(O / "lines.parquet")[["game_id", "spread", "total"]], on="game_id")
P = P.dropna(subset=["spread", "total"])
ym, yt = P.home_pts - P.away_pts, P.home_pts + P.away_pts
P["dm"] = (ym - (P.inc_home - P.inc_away)) ** 2 - (ym + P.spread) ** 2
P["dt"] = (yt - (P.inc_home + P.inc_away)) ** 2 - (yt - P.total) ** 2
P["mkm"] = (ym + P.spread) ** 2
r = P.groupby("season").agg(n=("dm", "size"), dseM=("dm", "mean"), dseT=("dt", "mean"), close_mseM=("mkm", "mean")).round(2)
print(r.to_dict("index"))
json.dump(r.to_dict("index"), open(Path(os.environ["GSP_RES"]) / "reconstruction_check.json", "w"), indent=1, default=str)
