#!/usr/bin/env python3
"""MRD-A0 — model attribution and evaluation integrity (docs/operations/CBB_P0_MODEL_ATTRIBUTION_DIRECTIVE.md).

Read-only. For every row of ops/performance/cbb_market_performance.parquet: prediction source (quote tick K / lifecycle
run F), release SHA that scored it, fitted-parameter identity (model_version, model_kind, artifact hashes), engine_id
and whether it was recorded or imputed. Then separate evaluation populations (never pooled across fits) with
production-only market-relative metrics. Writes $MRD_OUT/attribution/*.
"""
from __future__ import annotations

import glob
import json
import os
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mrd_p0 as P  # noqa: E402  (metrics only: paired / calib / murphy / auc)

OPS = "/var/lib/sports-models/cbb-originator/prod/ops"
OUT = os.path.join(os.environ.get("MRD_OUT", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/mrd"),
                   "attribution")
FROZEN_LABEL = "cbb-v2-jm1-final-shadow-1.0.0"
# Droplet release switches (current symlink history; docs/audits + memory). effective_at UTC, release SHA.
# Only the current-specification switches are used for population membership (verified deploy receipts); earlier
# rows use the release commit recorded in their own receipt where one exists.
RELEASES = [("2026-10-01T00:00:00+00:00", "pre-0f82c51"),
            ("2026-12-02T01:07:00+00:00", "0f82c51"),
            ("2026-12-03T21:46:56+00:00", "f6f0937")]
CURRENT_SPEC = {"0f82c51", "f6f0937"}      # f6f0937 is output-identical to 0f82c51 (D-1 identity evidence)


def find(d, keys, out=None, pre=""):
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            if isinstance(v, (dict, list)):
                if k not in ("banks", "game_reasons", "quote_coverage", "registry", "player_universe", "games"):
                    find(v, keys, out, pre + k + ".")
            elif any(t in k for t in keys):
                out.setdefault(pre + k, v)
    return out


def source_identity(fid: str, slate: str) -> dict:
    if fid.startswith("K"):
        p = f"{OPS}/ticks/{fid}/tick.json"
        kind = "QUOTE_TICK"
    else:
        g = glob.glob(f"{OPS}/forecasts/*/{fid}/snapshot.json")
        p = g[0] if g else None
        kind = "LIFECYCLE_RUN"
    if not p or not os.path.exists(p):
        return {"source_kind": kind, "receipt": None}
    j = json.load(open(p))
    f = find(j, ("commit", "model_version", "model_kind", "model_source", "training_cutoff", "jm1_final", "engine_id",
                 "pmfs_sha256", "version"))
    commit = next((str(v) for k, v in f.items() if k.endswith("source_commit") or k.endswith("code_commit")), None)
    return {"source_kind": kind, "receipt": p.replace(OPS + "/", ""), "receipt_version": j.get("version"),
            "release_commit_recorded": commit,
            "frozen_commit": j.get("frozen_commit"),
            "model_kind_recorded": next((str(v) for k, v in f.items() if k.endswith("model_kind")), None),
            "model_version_recorded": next((str(v) for k, v in f.items() if k.endswith("model_version")), None),
            "training_cutoff_recorded": next((str(v) for k, v in f.items() if k.endswith("training_cutoff")), None),
            "artifact_jm1_final": (j.get("artifact_sha256") or {}).get("jm1_final"),
            "engine_id_recorded": next((str(v) for k, v in f.items() if k.endswith("engine_id")), None),
            "pmfs_sha256_recorded": next((str(v) for k, v in f.items() if k.endswith("pmfs_sha256")), None)}


def release_at(t) -> str:
    t = pd.Timestamp(t)
    r = None
    for at, sha in RELEASES:
        if t >= pd.Timestamp(at):
            r = sha
    return r


def metrics_block(S: pd.DataFrame) -> dict:
    out = {"n_settled": int(len(S))}
    T = S[S["pk"].notna()]
    if len(T) >= 20:
        pm, pk, y, cl = T["pm"].to_numpy(), T["pk"].to_numpy(), T["y"].to_numpy(), T["game_id"].to_numpy()
        out["same_time"] = P.paired(pm, pk, y, cl)
        out["calibration_model"] = P.calib(pm, y)
        out["calibration_market"] = P.calib(pk, y)
        out["auc_model"], out["auc_market"] = P.auc(pm, y), P.auc(pk, y)
        mm, mk = P.murphy(pm, y), P.murphy(pk, y)
        out["murphy_model"] = {k: mm[k] for k in ("REL", "RES", "UNC", "WBV")}
        out["murphy_market"] = {k: mk[k] for k in ("REL", "RES", "UNC", "WBV")}
    else:
        out["same_time"] = {"n": int(len(T)), "note": "n<20"}
    C = S[S["pc"].notna() & (S["clv_status"] == "EXACT_LINE")]
    if len(C) >= 20:
        out["closing_exact_line"] = P.paired(C["pm"].to_numpy(), C["pc"].to_numpy(), C["y"].to_numpy(),
                                             C["game_id"].to_numpy())
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    m = pd.read_parquet(f"{OPS}/performance/cbb_market_performance.parquet")
    ids = m[["forecast_id", "slate_date"]].drop_duplicates("forecast_id")
    srcs = {r.forecast_id: source_identity(r.forecast_id, str(r.slate_date)) for r in ids.itertuples()}
    S = pd.DataFrame.from_dict(srcs, orient="index").rename_axis("forecast_id").reset_index()
    m = m.merge(S, on="forecast_id", how="left")
    m["release_by_time"] = m["prediction_as_of"].map(release_at)
    m["fit"] = np.where(m["model_version"] == FROZEN_LABEL, "FROZEN_OPENING_ARTIFACTS",
                        np.where(m["model_version"].str.startswith("cbb-jm1-2026-27-"), "DAILY_WALK_FORWARD", "OTHER"))
    # PMF provenance: the row's prediction must be in its source's pmfs.parquet (ticks) or run pmfs (F)
    found = []
    for fid, g in m.groupby("forecast_id"):
        f = (f"{OPS}/ticks/{fid}/pmfs.parquet" if fid.startswith("K")
             else (glob.glob(f"{OPS}/forecasts/*/{fid}/pmfs.parquet") or [None])[0])
        if not f or not os.path.exists(f):
            found += [(k, None, None) for k in g["eval_key"]]
            continue
        names = pq.read_schema(f).names
        p = pd.read_parquet(f, columns=[c for c in ("game_id", "player_id", "stat", "model_version", "engine_id")
                                        if c in names])
        p = p.drop_duplicates(["game_id", "player_id", "stat"]).set_index(["game_id", "player_id", "stat"])
        for r in g.itertuples():
            k = (r.game_id, r.player_id, r.stat)
            if k in p.index:
                q = p.loc[k]
                found.append((r.eval_key, q["model_version"], q.get("engine_id") if "engine_id" in p.columns else None))
            else:
                found.append((r.eval_key, "NOT_IN_SOURCE_PMFS", None))
    F = pd.DataFrame(found, columns=["eval_key", "pmf_model_version", "pmf_engine_id"])
    m = m.merge(F, on="eval_key", how="left")
    m["pmf_version_matches_row"] = m["pmf_model_version"] == m["model_version"]
    # was a daily-fit lifecycle prediction available for the frozen rows (same game/player/stat, before cutoff)?
    fr = m[m["fit"] == "FROZEN_OPENING_ARTIFACTS"]
    alt = []
    for day, g in fr.groupby("slate_date"):
        runs = sorted(glob.glob(f"{OPS}/forecasts/{day}/F*/pmfs.parquet"))
        have = set()
        for f in runs:
            q = pd.read_parquet(f, columns=["game_id", "player_id", "stat", "model_version", "prediction_as_of"])
            have |= set(zip(q["game_id"], q["player_id"], q["stat"]))
        alt += [(r.eval_key, (r.game_id, r.player_id, r.stat) in have) for r in g.itertuples()]
    m = m.merge(pd.DataFrame(alt, columns=["eval_key", "daily_fit_lifecycle_prediction_exists"]), on="eval_key",
                how="left")

    # oriented outcome / probabilities (as mrd_p0)
    s = m[m["result"].isin(["WIN", "LOSS"])].copy()
    over = s["side"] == "OVER"
    s["y"] = np.where(over, s["result"] == "WIN", s["result"] == "LOSS").astype(float)
    s["pm"] = np.where(over, s["model_probability"], 1 - s["model_probability"])
    s["pk"] = np.where(over, s["fair_probability"], 1 - s["fair_probability"])
    s["pc"] = np.where(over, s["close_fair_probability"], 1 - s["close_fair_probability"])

    R = {"rows": int(len(m)), "settled": int(len(s))}
    R["attribution_table"] = (m.groupby(["fit", "source_kind", "model_version", "engine_id", "release_by_time",
                                         "release_commit_recorded", "frozen_commit", "artifact_jm1_final"],
                                        dropna=False).size().reset_index(name="n").astype(str).to_dict("records"))
    R["provenance_checks"] = {
        "receipt_missing": int(m["receipt"].isna().sum()),
        "pmf_found_in_source": int(m["pmf_model_version"].notna().sum()),
        "pmf_not_in_source": int((m["pmf_model_version"] == "NOT_IN_SOURCE_PMFS").sum()),
        "pmf_version_mismatch": int((~m["pmf_version_matches_row"] & m["pmf_model_version"].notna()
                                     & (m["pmf_model_version"] != "NOT_IN_SOURCE_PMFS")).sum()),
        "frozen_rows": int(len(fr)),
        "frozen_rows_with_daily_fit_lifecycle_prediction": int(m["daily_fit_lifecycle_prediction_exists"].fillna(False).sum()),
        "frozen_slates": sorted(fr["slate_date"].astype(str).unique().tolist()),
        "frozen_prediction_as_of_range": [str(fr["prediction_as_of"].min()), str(fr["prediction_as_of"].max())],
        "daily_rows_after_2026_11_24": int(((m["fit"] == "DAILY_WALK_FORWARD") &
                                            (pd.to_datetime(m["prediction_as_of"], utc=True) >= pd.Timestamp("2026-11-24", tz="UTC"))).sum()),
        "frozen_rows_after_2026_11_24": int((pd.to_datetime(fr["prediction_as_of"], utc=True) >= pd.Timestamp("2026-11-24", tz="UTC")).sum()),
        "engine_id_recorded_in_source": int(m["engine_id_recorded"].notna().sum()),
    }
    # reconciliation of the readiness-report population (3,722 same-time lines)
    R["reconciliation"] = {
        "settled_with_fair_all_versions": int(s["pk"].notna().sum()),
        "settled_with_fair_by_fit": s[s["pk"].notna()].groupby("fit").size().to_dict(),
        "settled_with_fair_by_stat_all": s[s["pk"].notna()].groupby("stat").size().to_dict(),
        "PTS_settled_with_fair_by_fit": s[s["pk"].notna() & (s["stat"] == "PTS")].groupby("fit").size().to_dict(),
    }
    # populations
    pops = {
        "ALL_MIXED_reference_only": s,
        "FROZEN_OPENING_ARTIFACTS": s[s["fit"] == "FROZEN_OPENING_ARTIFACTS"],
        "PRODUCTION_DAILY_FIT_cumulative": s[s["fit"] == "DAILY_WALK_FORWARD"],
        "CURRENT_SPEC_0f82c51_f6f0937": s[(s["fit"] == "DAILY_WALK_FORWARD") & s["release_by_time"].isin(CURRENT_SPEC)],
    }
    for eid, g in s[s["fit"] == "DAILY_WALK_FORWARD"].groupby("engine_id"):
        pops[f"ENGINE {eid}"] = g
    out = {}
    for name, D in pops.items():
        blk = {"ALL": metrics_block(D)}
        for st, g in D.groupby("stat"):
            blk[st] = metrics_block(g)
        out[name] = blk
    R["populations"] = out
    json.dump(R, open(f"{OUT}/attribution_results.json", "w"), indent=1, default=str)
    keep = ["eval_key", "slate_date", "game_id", "player_id", "stat", "forecast_id", "source_kind", "receipt",
            "model_version", "fit", "engine_id", "engine_id_recorded", "release_by_time", "release_commit_recorded",
            "frozen_commit", "artifact_jm1_final", "pmf_model_version", "pmf_version_matches_row",
            "daily_fit_lifecycle_prediction_exists", "prediction_as_of", "quote_received_at", "cutoff_utc", "result"]
    m[keep].astype(str).to_parquet(f"{OUT}/contract_attribution.parquet", index=False)
    # compact console summary
    print(json.dumps({k: R[k] for k in ("rows", "settled", "provenance_checks", "reconciliation")}, indent=1,
                     default=str))
    for name, blk in out.items():
        a = blk["ALL"]["same_time"]
        if "d_brier" in a:
            print(f"{name:60s} n={a['n']:5d} dBrier={a['d_brier']['point']:+.4f} "
                  f"[{a['d_brier']['lo']:+.4f},{a['d_brier']['hi']:+.4f}]")
        p = blk.get("PTS", {}).get("same_time", {})
        if "d_brier" in p:
            print(f"{'   PTS':60s} n={p['n']:5d} dBrier={p['d_brier']['point']:+.4f} "
                  f"[{p['d_brier']['lo']:+.4f},{p['d_brier']['hi']:+.4f}]")


if __name__ == "__main__":
    main()
