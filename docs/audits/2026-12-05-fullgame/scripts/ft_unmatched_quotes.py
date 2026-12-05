#!/usr/bin/env python3
"""FT-0 (read-only): stored pre-tip prop quotes for the reproduced unmatched player-games. Scans ops/quotes/*/observations/*.parquet
for the affected games; matches by canonical_player_id, else by normalized provider_player_name vs the box source_player_name."""
import glob, json, os, re
import pandas as pd
PROD = "/var/lib/sports-models/cbb-originator/prod"; OUT = os.environ["FT_OUT"]
U = pd.read_parquet(f"{OUT}/ft_unmatched_rows.parquet")
T = pd.read_parquet(f"{OUT}/ft_unmatched_trace.parquet")[["game_id", "team_id", "player_id", "tip"]]
U = U.merge(T.drop_duplicates(["game_id", "team_id", "player_id"]), on=["game_id", "team_id", "player_id"], how="left", suffixes=("", "_t"))
norm = lambda s: re.sub(r"[^a-z]", "", str(s).lower())
U["nm"] = U.source_player_name.map(norm)
games = set(U.game_id); qs = []
for f in glob.glob(PROD + "/ops/quotes/*/observations/*.parquet"):
    g = os.path.basename(f).split("_")[0]
    if g not in games: continue
    try: q = pd.read_parquet(f, columns=["canonical_game_id", "canonical_player_id", "provider_player_name", "stat", "collector_received_at", "quote_status", "suppression_reason"])
    except Exception: continue
    qs.append(q)
Q = pd.concat(qs, ignore_index=True) if qs else pd.DataFrame(columns=["canonical_game_id", "canonical_player_id", "provider_player_name", "stat", "collector_received_at", "quote_status", "suppression_reason"])
Q["nm"] = Q.provider_player_name.map(norm); Q["t"] = pd.to_datetime(Q.collector_received_at, utc=True, errors="coerce")
tip = dict(zip(U.game_id, pd.to_datetime(U.tip, utc=True, errors="coerce")))
Q = Q[Q.t < Q.canonical_game_id.map(tip)]
hit_id = U.merge(Q, left_on=["game_id", "player_id"], right_on=["canonical_game_id", "canonical_player_id"])
hit_nm = U.merge(Q, left_on=["game_id", "nm"], right_on=["canonical_game_id", "nm"])
hits = pd.concat([hit_id[["game_id", "player_id", "source_player_name", "stat", "quote_status", "suppression_reason_y" if "suppression_reason_y" in hit_id else "suppression_reason"]].set_axis(["game_id", "player_id", "name", "stat", "status", "reason"], axis=1),
                  hit_nm[["game_id", "player_id", "source_player_name", "stat", "quote_status", "suppression_reason_y" if "suppression_reason_y" in hit_nm else "suppression_reason"]].set_axis(["game_id", "player_id", "name", "stat", "status", "reason"], axis=1)]).drop_duplicates()
res = {"games_scanned": len(games), "pretip_quote_rows_in_games": int(len(Q)), "player_games_with_pretip_quote": int(hits[["game_id", "name"]].drop_duplicates().shape[0]),
       "quote_rows": int(len(hits)), "by_status": hits.groupby(["status", "reason"]).size().astype(int).to_dict() if len(hits) else {},
       "examples": hits.drop_duplicates(["game_id", "name"]).head(10).to_dict("records")}
json.dump(res, open(f"{OUT}/ft_unmatched_quotes.json", "w"), indent=1, default=str); print(json.dumps(res, indent=1, default=str))
