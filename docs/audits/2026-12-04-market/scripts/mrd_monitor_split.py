#!/usr/bin/env python3
"""MRD-A0b — split the production monitor's market benchmark (ops/reports/cumulative.json → market_benchmark; the source
of the readiness report's 3,722 lines / PTS 992) by the fitted model that produced each line's probability.

Uses the live release's own cbb_platform.prod.prospective_monitor (load / player_table / line_table / market_benchmark),
read-only (python -B; nothing written outside $MRD_OUT). The line's model is the model_version of the quote-side record
line_table keeps (first by record_id). Also reports how many lines were quoted under more than one fit and what the
hash-ordered "first" record choice does to them.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from cbb_platform.prod import prospective_monitor as PM

OPS = Path("/var/lib/sports-models/cbb-originator/prod/ops")
OUT = Path(os.environ.get("MRD_OUT", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/mrd")) / "attribution"
FROZEN = "cbb-v2-jm1-final-shadow-1.0.0"
KEY = ["game_id", "player_id", "market", "line"]


def fit_of(v):
    return "FROZEN_OPENING_ARTIFACTS" if v == FROZEN else ("DAILY_WALK_FORWARD" if str(v).startswith("cbb-jm1-2026-27-")
                                                            else f"OTHER:{v}")


def bench(lt_s):
    r = PM.market_benchmark(lt_s)
    return {"lines": r.get("lines"), "d_brier": r.get("brier_model_minus_market"),
            "d_logloss": r.get("log_loss_model_minus_market"), "model_brier": r.get("model_brier"),
            "market_brier": r.get("market_brier")}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    ev = PM.load(OPS)
    players = PM.player_table(ev)
    lt = PM.line_table(ev, players)
    qs = ev["quote_sides"]
    first = qs.sort_values("record_id").drop_duplicates(KEY)
    lt = lt.merge(first[KEY + ["model_version", "prediction_as_of"]].rename(
        columns={"prediction_as_of": "first_prediction_as_of"}), on=KEY, how="left")
    lt["fit"] = lt["model_version"].map(fit_of)
    nfit = qs.assign(fit=qs["model_version"].map(fit_of)).groupby(KEY)["fit"].nunique().rename("n_fits")
    lt = lt.join(nfit, on=KEY)
    lt_s = lt[lt["settled"] & ~lt["push"] & lt["market_p_over"].notna() & lt["clean"].fillna(True).astype(bool)]
    R = {"source": "cbb_platform.prod.prospective_monitor (live release), same filter as cumulative.json",
         "all_reproduced": bench(lt_s),
         "by_fit": {}, "lines_quoted_under_two_fits": int((lt_s["n_fits"] > 1).sum())}
    for f, g in lt_s.groupby("fit"):
        R["by_fit"][f] = {"all": bench(g), "by_market": {m: bench(x) for m, x in g.groupby("market")}}
    # earliest-record variant for lines quoted under two fits (what an as-of-first-quote rule would have scored)
    two = lt_s[lt_s["n_fits"] > 1]
    if len(two):
        earliest = qs.sort_values("prediction_as_of").drop_duplicates(KEY)[KEY + ["model_version"]]
        e = two[KEY].merge(earliest, on=KEY)
        R["two_fit_lines_kept_fit"] = two["fit"].value_counts().to_dict()
        R["two_fit_lines_earliest_fit"] = e["model_version"].map(fit_of).value_counts().to_dict()
    json.dump(R, open(OUT / "monitor_split.json", "w"), indent=1, default=str)
    print(json.dumps(R, indent=1, default=str))


if __name__ == "__main__":
    main()
