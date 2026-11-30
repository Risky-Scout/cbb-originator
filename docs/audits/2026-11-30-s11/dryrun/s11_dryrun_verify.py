"""Read-only: sandbox replay of candidate (INITIAL_0700 + later window) vs live 486dc34 forecasts of 2026-11-30."""
import glob, json, sys
import pandas as pd
B = "/var/lib/sports-models/cbb-originator"; Q = f"{B}/qa/s11-dryrun-20261130"; D = "2026-11-30"


def snaps(prod):
    return {json.loads(l)["window"]: json.loads(l)["snapshot_id"] for l in open(f"{prod}/ops/forecasts/index.jsonl")
            if l.strip() and json.loads(l).get("slate_date") == D}


def fp(prod, sid):
    return pd.read_parquet(f"{prod}/ops/forecasts/{D}/{sid}/forecast_players.parquet")


out = {}
live, dry = snaps(f"{B}/prod"), snaps(f"{Q}/prod")
out["windows"] = {"live": live, "dry": dry}
L, R = fp(f"{B}/prod", live["INITIAL_0700"]), fp(f"{Q}/prod", dry["INITIAL_0700"])
k = [c for c in ("game_id", "player_id") if c in L.columns]
m = L.merge(R, on=k, how="outer", suffixes=("_live", "_dry"), indicator=True)
out["initial_rows"] = {"live": len(L), "dry": len(R), "merge": m["_merge"].value_counts().to_dict()}
both = m[m["_merge"] == "both"]
num = [c[:-5] for c in m.columns if c.endswith("_live") and pd.api.types.is_numeric_dtype(m[c]) and c[:-5] + "_dry" in m.columns]
diff = {c: int((~((both[c + "_live"] - both[c + "_dry"]).abs().fillna(0) <= 1e-9)).sum()) for c in num}
out["initial_numeric_cols_differing"] = {c: n for c, n in diff.items() if n}
if "availability_status_live" in m.columns:
    ch = both[both["p_play_live"].round(9) != both["p_play_dry"].round(9)]
    out["initial_p_play_changed"] = ch[k + ["availability_status_live", "availability_status_dry", "p_play_live", "p_play_dry",
                                       "min_mu_live", "min_mu_dry"]].head(40).to_dict("records")
out["dry_rw_cols"] = sorted(c for c in R.columns if c.startswith("rw_"))
for w in [w for w in dry if w != "INITIAL_0700"]:
    W = fp(f"{Q}/prod", dry[w])
    out[f"window_{w}"] = {"rows": len(W), "rw_lineup_role": W["rw_lineup_role"].value_counts().to_dict() if "rw_lineup_role" in W else None,
                          "status": W["availability_status"].value_counts().to_dict() if "availability_status" in W else None,
                          "unavailable_nonzero": int(((W.get("availability_status", "").isin(["OUT", "LONG_TERM_OUT", "OFS", "SUSPENDED"]))
                                                      & ((W["p_play"] > 0) | (W["min_mu"] > 0))).sum())}
print(json.dumps(out, indent=1, default=str))
