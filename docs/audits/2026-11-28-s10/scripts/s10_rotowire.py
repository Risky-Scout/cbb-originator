"""S10 Gate 3: empirical RotoWire availability effects on the 2026-27 season (redesignated PROTECTED -> DEVELOPMENT).

Data: Droplet prod/availability/rotowire/events.jsonl (append-only canonical events, identity as resolved at ingest) and the
Stage 09 LIVE rows (latest daily-model run before tip; production pregame p_play BEFORE availability is applied; outcomes
from the 11-27 evaluation state). Status per (row, horizon) = production rotowire_feed.player_state(events, as_of):
  H_RUN  as_of = the scoring run time (what production knew at its scoring instant)
  H_TIP  as_of = tip - 15 min (latest legitimate pregame news; a later horizon than production scored)
Unique player-games are the unit (one row per game x player); repeated messages never add rows.

Model: logit p_adj = logit p_base + delta_s. delta_s per graded category by offset-logistic MLE, empirical-Bayes pooled
(normal prior on delta across graded categories, method-of-moments tau^2). Expanding chronological folds by US/Eastern
tip date: every evaluated row is scored with deltas fitted only on rows of earlier dates.

    s10_rotowire.py EVENTS_JSONL LIVE_ROWS OUT_DIR
"""
import json, sys
import numpy as np, pandas as pd
from cbb_platform.prod import rotowire_feed as RF

ev_path, rows_path, out = sys.argv[1:4]
ev = pd.DataFrame([json.loads(l) for l in open(ev_path)])
d = pd.read_parquet(rows_path)
d["tip"] = pd.to_datetime(d["tip"], utc=True)
d["run_at"] = pd.to_datetime(d["run_at"], utc=True)
res = {"population": {"rows": int(len(d)), "games": int(d["game_id"].nunique()), "tip_min": str(d["tip"].min()), "tip_max": str(d["tip"].max()),
                      "exposure": "PROTECTED in Stage 09 (aggregates examined in Stage 08/09); REDESIGNATED DEVELOPMENT by owner directive s3.4 on 2026-11-28; cannot certify"}}

# ---------------------------------------------------------------- 3.3 normalization audit (every observed raw value)
mp = ev.groupby(["event_kind", "raw_status", "normalized_status"], dropna=False).size().reset_index(name="n")
res["normalization_table"] = mp.astype(str).to_dict("records")
res["events"] = {"total": int(len(ev)), "by_kind": ev["event_kind"].value_counts().to_dict(),
                 "by_status": ev["normalized_status"].value_counts().to_dict(),
                 "identity": ev["identity_resolution_status"].value_counts().to_dict(),
                 "unique_rotowire_players": int(ev["rotowire_player_id"].nunique()),
                 "knowable_range": [str(ev["knowable_at"].min()), str(ev["knowable_at"].max())],
                 "null_normalized_status": int(ev["normalized_status"].isna().sum())}
# silent-healthy check: a raw value whose text implies absence/doubt must not normalize to ACTIVE / NOT_LISTED
neg = ev["raw_status"].fillna("").str.contains(r"out|miss|doubt|won't|not |sidelined|ineligible|held|sit|unlikely", case=False, regex=True)
res["silent_healthy_violations"] = ev.loc[neg & ev["normalized_status"].isin(["ACTIVE", "NOT_LISTED"]), ["raw_status", "normalized_status"]].astype(str).to_dict("records")

# ---------------------------------------------------------------- status per row and horizon (production function)
def states_at(as_of_series):
    out = {}
    for t in pd.unique(as_of_series):
        s = RF.player_state(ev, t)
        s = s[s["identity_resolution_status"] == "RESOLVED"]
        out[t] = {(r.canonical_player_id, r.canonical_team_id): (r.effective_status, r.knowable_at, r.raw_status, r.gate) for r in s.itertuples()}
    return out


for H, col in (("H_RUN", "run_at"), ("H_TIP", None)):
    aso = d["run_at"] if col else d["tip"] - pd.Timedelta(minutes=15)
    cache = states_at(aso)
    vals = [cache[a].get((p, t)) for a, p, t in zip(aso, d["player_id"], d["team_id"])]
    d[f"{H}_status"] = [v[0] if v else "NO_REPORT" for v in vals]
    d[f"{H}_age_h"] = [(a - pd.Timestamp(v[1])).total_seconds() / 3600 if v else np.nan for a, v in zip(aso, vals)]
    d[f"{H}_raw"] = [v[2] if v else None for v in vals]
# production's own attached status (scoring run) for reconciliation
res["reconciliation_H_RUN_vs_production_attached"] = pd.crosstab(d["availability_status"].fillna("NA"), d["H_RUN_status"]).to_dict()

pl = d["played"].to_numpy() > 0
lp0 = np.log(np.clip(d["p_play"], 1e-6, 1 - 1e-6) / (1 - np.clip(d["p_play"], 1e-6, 1 - 1e-6)))
d["lp0"] = lp0
d["et_date"] = d["tip"].dt.tz_convert("America/New_York").dt.date
DET = ("OUT", "LONG_TERM_OUT", "SUSPENDED", "UNAVAILABLE")
GRADED = ("DOUBTFUL", "GTD", "QUESTIONABLE", "RETURN_DESIGNATION", "ACTIVE", "UNKNOWN", "NOT_LISTED")


def mle_delta(lp, y):
    """1-D offset-logistic MLE by Newton on the concave log likelihood; bounded at +/-12 (separation -> bound)."""
    dl = 0.0
    for _ in range(100):
        p = 1 / (1 + np.exp(-(lp + dl)))
        g, h = np.sum(y - p), np.sum(p * (1 - p))
        step = g / max(h, 1e-12)
        dl = float(np.clip(dl + np.clip(step, -2, 2), -12, 12))
        if abs(step) < 1e-10:
            break
    p = 1 / (1 + np.exp(-(lp + dl)))
    info = np.sum(p * (1 - p))
    return float(dl), float(1 / np.sqrt(max(info, 1e-9)))


def fit_eb(sub):
    est = {}
    for s in GRADED:
        m = sub["status"] == s
        if m.sum() == 0:
            continue
        dl, se = mle_delta(sub.loc[m, "lp0"].to_numpy(), sub.loc[m, "played"].to_numpy(float))
        est[s] = {"n": int(m.sum()), "plays": int(sub.loc[m, "played"].sum()), "mle": dl, "se": se}
    if not est:
        return est, None
    x = np.array([v["mle"] for v in est.values()]); v = np.array([v["se"] ** 2 for v in est.values()])
    w = 1 / v; mu = float(np.sum(w * x) / w.sum())
    tau2 = float(max(0.0, (np.sum((x - mu) ** 2) - np.sum(v) * (len(x) - 1) / len(x)) / max(len(x) - 1, 1))) if len(x) > 1 else 0.0
    for s, e in est.items():
        if tau2 > 0:
            b = e["se"] ** 2 / (e["se"] ** 2 + tau2)
            e["posterior"] = float(b * mu + (1 - b) * e["mle"]); e["shrink"] = float(b)
        else:
            e["posterior"] = mu; e["shrink"] = 1.0
    return est, {"mu": mu, "tau2": tau2}


def ll(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


for H in ("H_RUN", "H_TIP"):
    x = d.assign(status=d[f"{H}_status"])
    tab = x.groupby("status").agg(player_games=("played", "size"), games=("game_id", "nunique"), players=("player_id", "nunique"),
                                  play_rate=("played", "mean"), mean_p_base=("p_play", "mean"),
                                  median_age_h=(f"{H}_age_h", "median")).reset_index()
    # conditional minutes given play vs the incumbent conditional mean
    cm = x[x["played"] > 0].assign(res=lambda z: z["y_min"] - z["min_mu"]).groupby("status").agg(played_n=("res", "size"), cond_min_bias=("res", "mean"))
    tab = tab.merge(cm, on="status", how="left")
    hres = {"table": tab.to_dict("records")}
    # deterministic categories: realized play among them (should be 0)
    hres["deterministic_out_realized_play"] = {s: [int(x.loc[x["status"] == s, "played"].sum()), int((x["status"] == s).sum())] for s in DET if (x["status"] == s).any()}
    # chronological expanding folds
    dates = sorted(x["et_date"].unique())
    padj = x["p_play"].to_numpy(float).copy(); fitted_on = np.zeros(len(x), int)
    for D in dates:
        tr, evm = x[x["et_date"] < D], (x["et_date"] == D).to_numpy()
        est, hyper = fit_eb(tr)
        for s, e in est.items():
            m = evm & (x["status"] == s).to_numpy()
            padj[m] = 1 / (1 + np.exp(-(x.loc[m, "lp0"].to_numpy() + e["posterior"])))
            fitted_on[m] = e["n"]
    y = x["played"].to_numpy(float)
    chrono = {}
    for s in GRADED:
        m = (x["status"] == s).to_numpy()
        if not m.any():
            continue
        sc = m & (fitted_on > 0)
        chrono[s] = {"rows": int(m.sum()), "rows_scored_with_prior_fit": int(sc.sum()),
                     "logloss_base": float(ll(y[sc], x["p_play"].to_numpy()[sc]).mean()) if sc.any() else None,
                     "logloss_adj": float(ll(y[sc], padj[sc]).mean()) if sc.any() else None,
                     "brier_base": float(((x["p_play"].to_numpy()[sc] - y[sc]) ** 2).mean()) if sc.any() else None,
                     "brier_adj": float(((padj[sc] - y[sc]) ** 2).mean()) if sc.any() else None,
                     "paired_logloss_delta_game_bootstrap": None}
        if sc.sum() >= 5:
            dl = ll(y[sc], padj[sc]) - ll(y[sc], x["p_play"].to_numpy()[sc])
            g = pd.factorize(x.loc[sc, "game_id"])[0]
            rng = np.random.default_rng(20261129)
            bs = []
            for _ in range(1000):
                pick = rng.integers(0, g.max() + 1, g.max() + 1)
                vv = np.concatenate([dl[g == k] for k in pick])
                bs.append(vv.mean())
            chrono[s]["paired_logloss_delta_game_bootstrap"] = [float(dl.mean()), float(np.quantile(bs, .025)), float(np.quantile(bs, .975))]
    hres["chronological"] = chrono
    est, hyper = fit_eb(x)
    hres["final_fit_all_rows"] = {"estimates": est, "hyper": hyper,
                                  "note": "development fit on the full redesignated window; NOT certified; probability effect shown at the category mean baseline"}
    for s, e in est.items():
        mb = x.loc[x["status"] == s, "p_play"].mean()
        e["p_effect_at_mean_base"] = [float(mb), float(1 / (1 + np.exp(-(np.log(mb / (1 - mb)) + e["posterior"]))))]
    res[H] = hres
# ACTIVE-history question: NO_REPORT players who missed their last game(s): is the baseline too pessimistic?
x = d[d["H_RUN_status"] == "NO_REPORT"]
ab = x.assign(b=pd.cut(x["h_miss_streak"].fillna(0), [-0.5, 0.5, 1.5, 3.5, 99], labels=["0", "1", "2-3", "4+"])).groupby("b", observed=True).agg(
    n=("played", "size"), play=("played", "mean"), p_base=("p_play", "mean"))
res["no_report_by_miss_streak"] = ab.reset_index().astype({"b": str}).to_dict("records")
d[["game_id", "team_id", "player_id", "tip", "run_at", "p_play", "played", "y_min", "min_mu", "starter", "H_RUN_status", "H_RUN_age_h", "H_RUN_raw",
   "H_TIP_status", "H_TIP_age_h", "availability_status"]].to_parquet(f"{out}/gate3_rows.parquet", index=False)
json.dump(res, open(f"{out}/gate3_rotowire.json", "w"), indent=1, default=str)
for H in ("H_RUN", "H_TIP"):
    print(H); print(pd.DataFrame(res[H]["table"]).to_string()); print(json.dumps(res[H]["chronological"], indent=0)[:3000])
    print(json.dumps(res[H]["final_fit_all_rows"], indent=0, default=str)[:3000])
print(res["no_report_by_miss_streak"]); print("silent healthy", res["silent_healthy_violations"])
