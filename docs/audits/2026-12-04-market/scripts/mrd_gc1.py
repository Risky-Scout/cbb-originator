#!/usr/bin/env python3
"""MRD-GC1 (PROTOCOL_MRD_GC1.json): information-conditioned margin calibration, the single §16 game correction.

    mrd_gc1.py fit     beta_s per stratum (EN/EH/LN/LH) on 2022-23 -> mrd/gc1/mrd_gc1_fit.json; gwork/f_gc1.parquet (2022-27)
    mrd_gc1.py dev     s14f_game.evaluate('gc1', 'margin') (criteria 1-6 unchanged) -> results/s14f_eval_gc1.json
    mrd_gc1.py prod    G7: 2026-27 production contracts repriced from the frozen PMFs, GC1 vs incumbent vs market
    mrd_gc1.py all     fit, dev, prod in order

Read-only on production and the S12 GSP cache; writes qa/s14-20261202/{gwork/f_gc1.parquet, results/, mrd/gc1/} only.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import s14_game as SG  # noqa: E402
import s14f_game as SF  # noqa: E402

Q = Path("/var/lib/sports-models/cbb-originator/qa/s14-20261202")
OUTD = Q / "mrd" / "gc1"
EARLY_DAYS = 21
CLIP = (0.5, 1.0)
STRATA = ("EN", "EH", "LN", "LH")


def log(*a):
    print(pd.Timestamp.now(tz="UTC").strftime("%H:%M:%S"), *a, flush=True)


def games():
    g = SG.G()[["game_id", "season", "game_date_et", "neutral", "home_pts", "away_pts"]].copy()
    g["game_date_et"] = pd.to_datetime(g["game_date_et"])
    start = g.groupby("season")["game_date_et"].transform("min")
    g["days"] = (g["game_date_et"] - start).dt.days
    return g


def stratum(neutral, days):
    e = np.asarray(days) <= EARLY_DAYS
    n = np.asarray(neutral).astype(bool)
    return np.where(e & n, "EN", np.where(e, "EH", np.where(n, "LN", "LH")))


def fit():
    OUTD.mkdir(parents=True, exist_ok=True)
    base = SF.base_frame("inc")
    g = games()
    d = base.merge(g, on="game_id")
    d["s"] = stratum(d["neutral"].fillna(False), d["days"])
    d["mu"] = d["exp_home"] - d["exp_away"]
    d["M"] = d["home_pts"] - d["away_pts"]
    est = d[d["season"].isin([2022, 2023]) & d["M"].notna()]
    beta, rep = {}, {}
    for s in STRATA:
        x = est[est["s"] == s]
        b_raw = float((x["mu"] * x["M"]).sum() / (x["mu"] ** 2).sum())
        beta[s] = float(np.clip(b_raw, *CLIP))
        rep[s] = {"n": int(len(x)), "beta_raw": b_raw, "beta": beta[s],
                  "se": float(np.sqrt(((x["M"] - b_raw * x["mu"]) ** 2).sum() / max(len(x) - 1, 1) / (x["mu"] ** 2).sum()))}
    out = {"protocol": "PROTOCOL_MRD_GC1.json", "estimation": "2022-2023 inc_hist", "early_days": EARLY_DAYS, "clip": CLIP,
           "beta": beta, "strata": rep, "fitted_at": pd.Timestamp.now(tz="UTC").isoformat()}
    json.dump(out, open(OUTD / "mrd_gc1_fit.json", "w"), indent=1)
    log("fit", json.dumps(rep))
    a = d[d["season"].between(2022, 2027)].copy()
    a["b"] = a["s"].map(beta)
    delta = (a["b"] - 1.0) * a["mu"]
    f = pd.DataFrame({"game_id": a["game_id"], "exp_home": a["exp_home"] + delta / 2, "exp_away": a["exp_away"] - delta / 2})
    f.to_parquet(SG.W / "f_gc1.parquet", index=False)
    log("f_gc1", len(f), "by season", a.groupby("season").size().to_dict(), "mean |delta|", float(delta.abs().mean()),
        "strata", a.groupby("s").size().to_dict())


def dev():
    SF.evaluate("gc1", "margin")


def prod():
    os.environ.setdefault("MRD_B", "2000")
    import mrd_p0 as MP
    beta = json.load(open(OUTD / "mrd_gc1_fit.json"))["beta"]
    finals, db = MP.finals_and_conf()
    cand, _best = MP.load_game_evals()
    pmfs = MP.load_pmfs(set(cand["pmf_sha256"]))
    cand = cand[cand["pmf_sha256"].isin(pmfs.keys())].join(finals[["hp", "ap"]], on="game_id")
    cand = cand[cand["hp"].notna() & cand["fair_p"].notna() & cand["model_p"].notna()].copy()
    cand["y"] = [MP.outcome(a, b, c, e) for a, b, c, e in zip(cand["market_type"], cand["point"], cand["hp"], cand["ap"])]
    cand = cand[cand["y"].notna()].copy()
    cand["b"] = cand["market_type"].map(MP.base)
    g27 = games()
    start27 = g27.loc[g27["season"] == 2027, "game_date_et"].min()
    meta = {s: v[1] for s, v in pmfs.items()}
    mu = {s: MP.Dist.mean(v[0].m) for s, v in pmfs.items()}
    cand["mu"] = cand["pmf_sha256"].map(mu)
    cand["neutral"] = cand["pmf_sha256"].map(lambda s: bool(meta[s].get("neutral_site")))
    cand["days"] = (pd.to_datetime(cand["slate_date"].astype(str)) - start27).dt.days
    cand["s"] = stratum(cand["neutral"], cand["days"])
    cand["delta"] = (cand["s"].map(beta) - 1.0) * cand["mu"]
    p_gc1 = []
    for sh, mt, pt, dl in zip(cand["pmf_sha256"], cand["market_type"], cand["point"], cand["delta"]):
        dist, b = pmfs[sh][0], MP.base(mt)
        if b in ("SPREAD", "MONEYLINE"):
            x = 0.0 if b == "MONEYLINE" else -float(pt)
            p_gc1.append(MP.p_gt(dist.m, x, dl)[0])
        elif b == "HOME_TEAM_TOTAL":
            p_gc1.append(MP.p_gt(dist.h, float(pt), dl / 2)[0])
        elif b == "AWAY_TEAM_TOTAL":
            p_gc1.append(MP.p_gt(dist.a, float(pt), -dl / 2)[0])
        else:
            p_gc1.append(MP.contract_p(dist, mt, pt))     # totals unchanged
    cand["p_gc1"] = p_gc1
    # incumbent through the same repricing path (authentication: equals model_p)
    cand["p_inc"] = [MP.contract_p(pmfs[s][0], mt, pt) for s, mt, pt in zip(cand["pmf_sha256"], cand["market_type"], cand["point"])]
    res = {"protocol": "PROTOCOL_MRD_GC1.json G7", "beta": beta, "state_increment": db,
           "contracts": int(len(cand)), "games": int(cand["game_id"].nunique()),
           "reprice_inc_max_abs": float((cand["p_inc"] - cand["model_p"]).abs().max()),
           "strata_games": cand.drop_duplicates("game_id")["s"].value_counts().to_dict(),
           "mean_abs_delta_games": float(cand.drop_duplicates("game_id")["delta"].abs().mean()), "by": {}}
    groups = [("G7_POOLED_SPREAD_ALT_SPREAD_ML", cand[cand["market_type"].isin(["SPREAD", "ALT_SPREAD", "MONEYLINE"])]),
              ("ALL_MARGIN_AFFECTED", cand[cand["b"] != "GAME_TOTAL"])]
    groups += [(k, v) for k, v in cand.groupby("market_type")]
    groups += [(f"STRATUM_{k}", v[v["b"].isin(["SPREAD", "MONEYLINE"])]) for k, v in cand.groupby("s")]
    rel = {"CURRENT_SPEC": cand["pmf_sha256"].map(lambda s: MP.release_at(meta[s]["prediction_as_of"])).isin(MP.CURRENT_SPEC)}
    groups += [("CURRENT_SPEC_SPREAD_ALT_SPREAD_ML", cand[rel["CURRENT_SPEC"] & cand["market_type"].isin(["SPREAD", "ALT_SPREAD", "MONEYLINE"])])]
    for k, S in groups:
        if len(S) < 30:
            res["by"][k] = {"n": int(len(S))}
            continue
        y, cl = S["y"].to_numpy(), S["game_id"].to_numpy()
        res["by"][k] = {"gc1_vs_incumbent": MP.paired(S["p_gc1"].to_numpy(), S["p_inc"].to_numpy(), y, cl),
                        "gc1_vs_market": MP.paired(S["p_gc1"].to_numpy(), S["fair_p"].to_numpy(), y, cl),
                        "incumbent_vs_market": MP.paired(S["p_inc"].to_numpy(), S["fair_p"].to_numpy(), y, cl)}
    G = res["by"]["G7_POOLED_SPREAD_ALT_SPREAD_ML"]["gc1_vs_incumbent"]["d_brier"]
    res["G7"] = {"point": G["point"], "ub": G["hi"], "pass": bool(G["point"] <= 0 and G["hi"] <= 0.001)}
    json.dump(res, open(OUTD / "mrd_gc1_prod.json", "w"), indent=1, default=float)
    log("G7", res["G7"], "contracts", res["contracts"], "reprice", res["reprice_inc_max_abs"])


if __name__ == "__main__":
    c = sys.argv[1]
    for step in (("fit", "dev", "prod") if c == "all" else (c,)):
        log("step", step)
        {"fit": fit, "dev": dev, "prod": prod}[step]()
