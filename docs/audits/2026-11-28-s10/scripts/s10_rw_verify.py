"""S10 Gate 3 verification (no new estimation):
 (1) Newton offset-logistic MLE in s10_rotowire.py vs scipy.optimize (trusted reference) on every category / fold fit.
 (2) Indexed as-of lookup: player_state(events, T) depends only on the set {e : knowable_at < T and collected_at < T}
     (POSTGAME excluded), so it is constant for T in (a_k, a_k+1] with a = sorted max(knowable_at, collected_at). Queries are
     bucketed by k = #events with a < T and player_state is evaluated once per bucket. Equivalence with the per-query
     results already saved in gate3_rows.parquet is checked row by row (exact string equality).
    s10_rw_verify.py EVENTS_JSONL GATE3_ROWS OUT_JSON      (run with the Stage 09 research venv: scipy)
"""
import json, sys, time
import numpy as np, pandas as pd
from scipy.optimize import minimize
from scipy.special import expit
sys.path.insert(0, "docs/audits/2026-11-28-s10/scripts")

ev_path, rows_path, out = sys.argv[1:4]
g = pd.read_parquet(rows_path)
res = {}

# ---------------------------------------------------------------- (1) Newton vs scipy
src = open("docs/audits/2026-11-28-s10/scripts/s10_rotowire.py").read()
ns = {"np": np}
exec(src[src.index("def mle_delta"):src.index("def fit_eb")], ns)
lp = np.log(np.clip(g["p_play"], 1e-6, 1 - 1e-6) / (1 - np.clip(g["p_play"], 1e-6, 1 - 1e-6))).to_numpy()
y = g["played"].to_numpy(float)
g["et"] = pd.to_datetime(g["tip"], utc=True).dt.tz_convert("America/New_York").dt.date
cmp = []
for H in ("H_RUN", "H_TIP"):
    for D in [None] + sorted(g["et"].unique()):
        tr = np.ones(len(g), bool) if D is None else (g["et"] < D).to_numpy()
        for s in ("DOUBTFUL", "GTD", "QUESTIONABLE", "RETURN_DESIGNATION", "ACTIVE", "UNKNOWN", "NOT_LISTED"):
            m = tr & (g[f"{H}_status"] == s).to_numpy()
            if not m.any():
                continue
            dn, sen = ns["mle_delta"](lp[m], y[m])
            f = lambda b: -np.sum(y[m] * (lp[m] + b[0]) - np.logaddexp(0, lp[m] + b[0]))
            gr = lambda b: np.array([-np.sum(y[m] - expit(lp[m] + b[0]))])
            r = minimize(f, [0.0], jac=gr, method="L-BFGS-B", bounds=[(-12, 12)], options={"ftol": 1e-15, "gtol": 1e-12})
            p = expit(lp[m] + r.x[0]); se_ref = 1 / np.sqrt(np.sum(p * (1 - p)))
            cmp.append({"H": H, "fold": str(D), "status": s, "n": int(m.sum()), "plays": int(y[m].sum()), "newton": dn, "scipy": float(r.x[0]),
                        "abs_diff": abs(dn - float(r.x[0])), "se_newton": sen, "se_scipy": float(se_ref), "boundary": bool(abs(r.x[0]) > 11.9),
                        "loglik_newton_minus_scipy": float(f([dn]) - f(r.x))})
c = pd.DataFrame(cmp)
inter = c[~c["boundary"]]
res["newton_vs_scipy"] = {"fits": int(len(c)), "interior_fits": int(len(inter)), "max_abs_diff_interior": float(inter["abs_diff"].max()),
                          "max_se_abs_diff_interior": float((inter["se_newton"] - inter["se_scipy"]).abs().max()),
                          "boundary_fits(separation)": c[c["boundary"]][["H", "fold", "status", "n", "plays", "newton", "scipy"]].to_dict("records"),
                          "max_loglik_gap(newton-scipy, <=0 means newton at least as good)": float(c["loglik_newton_minus_scipy"].max())}
print(json.dumps({k: v for k, v in res["newton_vs_scipy"].items() if k != "boundary_fits(separation)"}), len(res["newton_vs_scipy"]["boundary_fits(separation)"]))

# ---------------------------------------------------------------- (2) indexed as-of lookup equivalence
import types; sys.modules.setdefault("requests", types.ModuleType("requests"))   # acquisition-only dependency; never called here
from cbb_platform.prod import rotowire_feed as RF
ev = pd.DataFrame([json.loads(l) for l in open(ev_path)])
a = np.maximum(pd.to_datetime(ev["knowable_at"], utc=True, format="ISO8601").to_numpy(),
               pd.to_datetime(ev["collected_at_utc"], utc=True, format="ISO8601").to_numpy())
A = np.sort(a)
t0 = time.time()
for H, aso in (("H_RUN", pd.to_datetime(g["run_at"], utc=True)), ("H_TIP", pd.to_datetime(g["tip"], utc=True) - pd.Timedelta(minutes=15))):
    q = aso.to_numpy()
    k = np.searchsorted(A, q, side="left")                 # events with a < T
    cache = {}
    for kk in np.unique(k):
        T = pd.Timestamp(q[k == kk].min()).tz_localize("UTC") if pd.Timestamp(q[k == kk].min()).tzinfo is None else pd.Timestamp(q[k == kk].min())
        s = RF.player_state(ev, T)
        s = s[s["identity_resolution_status"] == "RESOLVED"]
        cache[kk] = {(r.canonical_player_id, r.canonical_team_id): r.effective_status for r in s.itertuples()}
    st = [cache[kk].get((p, t), "NO_REPORT") for kk, p, t in zip(k, g["player_id"], g["team_id"])]
    eq = np.array(st) == g[f"{H}_status"].to_numpy()
    res[f"indexed_lookup_{H}"] = {"queries": int(len(q)), "distinct_query_instants": int(len(np.unique(q))), "buckets_evaluated": int(len(cache)),
                                  "rows_equal": int(eq.sum()), "rows_different": int((~eq).sum())}
    print(H, res[f"indexed_lookup_{H}"], f"{time.time()-t0:.0f}s", flush=True)
res["indexed_lookup_seconds_total"] = time.time() - t0
json.dump(res, open(out, "w"), indent=1, default=str)
