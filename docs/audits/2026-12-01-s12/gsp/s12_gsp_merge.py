"""S12: concatenate the reconstructed GSP frames (hist from lockbox + 2027 from production CURRENT) as GSP games/lines."""
import os
from pathlib import Path
import pandas as pd
O = Path(os.environ.get("GSP_OUT", "work"))
g = pd.concat([pd.read_parquet(O / "games_hist.parquet"), pd.read_parquet(O / "games_2027.parquet")], ignore_index=True)
g.to_parquet(O / "games.parquet")
ln = pd.concat([pd.read_parquet(O / "lines_hist.parquet"), pd.read_parquet(O / "lines_2027.parquet")], ignore_index=True).drop_duplicates("game_id")
ln.to_parquet(O / "lines.parquet")
print(g.groupby("season").size().to_dict(), "lines", ln.merge(g[["game_id", "season"]]).groupby("season").size().to_dict())
