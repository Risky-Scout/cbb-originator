"""S14 WU0: live pre-tip SHADOW collector for the registered S13 TR challenger (PROTOCOL_S13.json, e921801,
declared 2026-12-02 00:55:54Z). Research only; reads production read-only; writes only WU0_DIR (append-only ledgers).

TR (frozen, unchanged): total_c = exp_home + exp_away of s12_t.fit_robust(nu = 8, passes = 2) on the SAME games, cutoff,
prior and rating params as the production fit; margin_c = incumbent margin. Incumbent = production top_down (gamma = 0).

    s14_tr_shadow.py run      predict (every eligible slate game with tip > now and no prediction yet) + settle + audit
    s14_tr_shadow.py audit    eligibility / integrity report only

predictions.jsonl  one row per game, written once, strictly before tip: ids, tip, predicted_at, information cutoff,
                   state_version, production ratings_state_id + its reproduction, incumbent and TR home/away/total,
                   model / parameter identities, same-time market quotes (GAME_TOTAL per book).
outcomes.jsonl     final score appended only after settlement + closing quotes (last capture before tip).
audit.json         every 2027 DI_VS_DI game with tip > T0: PREDICTED_PRETIP / MISSING_NO_PRETIP_PREDICTION / PENDING.
No retrospective prediction is ever written; a game first seen after its tip stays MISSING.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

PROD = Path("/var/lib/sports-models/cbb-originator/prod")
OUT = Path(os.environ.get("WU0_DIR", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/wu0"))
S12_T = Path(os.environ.get("S12_T", "/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp/s12_t.py"))
S12_T_SHA = "6eb40c9a7aa13dc1b8e64af52b62ca0268b20cba3bec25cf9fb1bd12e6a92145"
T0 = pd.Timestamp("2026-12-02T00:55:54Z")
NU, PASSES = 8.0, 2
CHALLENGER_ID = f"S13-TR-nu{int(NU)}-p{PASSES}@e921801/s12_t.py:{S12_T_SHA[:12]}"


def now():
    return pd.Timestamp.now(tz="UTC")


def jl(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def append(p, rows):
    if not rows:
        return
    with p.open("a") as f:
        for r in rows:
            f.write(json.dumps(r, default=str, sort_keys=True) + "\n")
        f.flush(); os.fsync(f.fileno())


def load_fit_robust():
    if hashlib.sha256(S12_T.read_bytes()).hexdigest() != S12_T_SHA:
        raise SystemExit("s12_t.py sha256 mismatch: frozen challenger code changed")
    sys.path.insert(0, str(S12_T.parent))
    import s12_t
    return s12_t.fit_robust


def increment(sv):
    return PROD / "state" / "versions" / sv / "increment.duckdb"


def market(day_dirs, gids, before):
    """GAME_TOTAL quotes of the latest capture with collector_received_at < before, per game: [book, point, over_dec, under_dec]."""
    files = sorted(f for d in day_dirs for f in (PROD / "ops" / "game_quotes" / d).glob("GQ*.parquet")) if day_dirs else []
    out = {}
    cols = ["capture_id", "game_id", "book", "market_type", "side", "point", "decimal", "collector_received_at"]
    for f in reversed(files):
        try:
            q = pd.read_parquet(f, columns=cols)
        except Exception:                                          # noqa: BLE001
            continue
        q = q[(q.market_type == "GAME_TOTAL") & q.game_id.isin(gids - set(out))]
        q = q[pd.to_datetime(q.collector_received_at, utc=True) < before]
        for g, x in q.groupby("game_id"):
            p = x.pivot_table(index=["book", "point"], columns="side", values="decimal", aggfunc="last").reset_index()
            for c in ("OVER", "UNDER"):
                if c not in p:
                    p[c] = np.nan
            out[g] = {"capture_id": x.capture_id.iloc[0], "received_at": x.collector_received_at.max(),
                      "books": [[b, float(pt), float(o), float(u)] for b, pt, o, u in zip(p.book, p.point, p.OVER, p.UNDER)]}
        if len(out) == len(gids):
            break
    return out


def et_days(ts, back=1):
    d = ts.tz_convert("America/New_York").date()
    return [str(d - pd.Timedelta(days=i)) for i in range(back, -1, -1)]


def predict(selftest_day=None):
    """selftest_day: reproduce on a past day's production snapshots WITHOUT tip / T0 filters and write only
    selftest.json (never the ledger) -- verifies the incumbent reproduction and the challenger pipeline."""
    from cbb_platform.game import forecast as GF, params as GP, ratings as GR
    fit_robust = load_fit_robust()
    t = now()
    done = set() if selftest_day else {r["game_id"] for r in jl(OUT / "predictions.jsonl")}
    gm = GP.game_model()
    rp = GR.RatingParams(**{k: gm["ratings"][k] for k in ("tau_days", "lam_off", "lam_def", "lam_pace", "rho_carry",
                                                          "lam_league", "carry_level", "carry_pace")})
    pri = GF.prior(2027)
    rows = []
    for day in ([selftest_day] if selftest_day else et_days(t, 0)):
        snaps = sorted((PROD / "ops" / "forecasts" / day).glob("F*/game_pmfs.parquet"))
        if not snaps:
            continue
        g = pd.concat([pd.read_parquet(s, columns=["snapshot_id", "game_id", "prediction_as_of", "home_team_id", "away_team_id",
                                                   "neutral_site", "scheduled_tip_utc", "state_version", "training_cutoff_utc",
                                                   "ratings_state_id", "top_down_home", "top_down_away", "target_exp_home",
                                                   "target_exp_away", "model_version", "params_sha256"]) for s in snaps])
        g = g.sort_values("prediction_as_of").drop_duplicates("game_id")       # earliest production snapshot per game
        g["tip"] = pd.to_datetime(g.scheduled_tip_utc, utc=True)
        if not selftest_day:
            g = g[(g.tip > T0) & (g.tip > t) & ~g.game_id.isin(done)]
        if not len(g):
            continue
        mk = market(et_days(t, 1) if not selftest_day else [selftest_day], set(g.game_id), t if not selftest_day else g.tip.min())
        for (sv, cut), grp in g.groupby(["state_version", "training_cutoff_utc"]):
            hist = GF.season_games(increment(sv), 2027)
            cut = pd.Timestamp(cut)
            r_inc = GR.fit(hist, cut, pri, rp)
            r_tr = fit_robust(hist, cut, pri, rp, NU, PASSES)
            neu = grp.neutral_site.astype("boolean").fillna(False).astype(bool).to_numpy()
            pi = r_inc.predict(grp.home_team_id.to_numpy(), grp.away_team_id.to_numpy(), neu)
            pt = r_tr.predict(grp.home_team_id.to_numpy(), grp.away_team_id.to_numpy(), neu)
            for i, x in enumerate(grp.itertuples()):
                tot_c = float(pt.exp_home.iloc[i] + pt.exp_away.iloc[i]); mar = float(x.top_down_home - x.top_down_away)
                rows.append({
                    "game_id": x.game_id, "home_team_id": x.home_team_id, "away_team_id": x.away_team_id,
                    "neutral_site": bool(neu[i]), "scheduled_tip_utc": x.tip.isoformat(), "predicted_at": now().isoformat(),
                    "information_cutoff_utc": cut.isoformat(), "state_version": sv, "ratings_games": int(r_inc.meta["games"]),
                    "production_snapshot_id": x.snapshot_id, "production_prediction_as_of": str(x.prediction_as_of),
                    "production_ratings_state_id": x.ratings_state_id, "reproduced_ratings_state_id": r_inc.meta["state_id"],
                    "incumbent_reproduced": bool(r_inc.meta["state_id"] == x.ratings_state_id
                                                 and abs(pi.exp_home.iloc[i] - x.top_down_home) < 1e-9),
                    "inc_exp_home": float(x.top_down_home), "inc_exp_away": float(x.top_down_away),
                    "inc_total": float(x.top_down_home + x.top_down_away), "inc_margin": mar,
                    "inc_target_total": float(x.target_exp_home + x.target_exp_away),
                    "tr_total": tot_c, "tr_exp_home": (tot_c + mar) / 2, "tr_exp_away": (tot_c - mar) / 2,
                    "tr_ratings_state_id": "TRB-" + r_tr.state_id()[3:],
                    "incumbent_model": x.model_version, "incumbent_params_sha256": x.params_sha256,
                    "prior_state_id": pri.meta["state_id"], "challenger_id": CHALLENGER_ID,
                    "market_at_prediction": mk.get(x.game_id)})
    if selftest_day:
        d = pd.DataFrame(rows)
        rep = {"day": selftest_day, "games": len(d), "incumbent_reproduced": int(d.incumbent_reproduced.sum()) if len(d) else 0,
               "tr_minus_inc_total": d.eval("tr_total - inc_total").describe().to_dict() if len(d) else None,
               "with_market": int(d.market_at_prediction.notna().sum()) if len(d) else 0, "example": rows[0] if rows else None}
        (OUT / "selftest.json").write_text(json.dumps(rep, indent=1, default=str)); print(json.dumps(rep, default=str)[:1500])
        return 0
    rows = [r for r in rows if pd.Timestamp(r["predicted_at"]) < pd.Timestamp(r["scheduled_tip_utc"])]
    append(OUT / "predictions.jsonl", rows)
    return len(rows)


def finals(gids):
    sv = json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]
    c = duckdb.connect(str(increment(sv)), read_only=True)
    try:
        d = c.execute("""select canonical_game_id game_id, home_points, away_points, scheduled_tip_utc
                         from flagship.games where canonical_game_id in (select unnest(?)) and home_points is not null
                         and away_points is not null""", [list(gids)]).df()
    finally:
        c.close()
    return d, sv


def settle():
    P = {r["game_id"]: r for r in jl(OUT / "predictions.jsonl")}
    have = {r["game_id"] for r in jl(OUT / "outcomes.jsonl")}
    todo = {g for g, r in P.items() if g not in have and pd.Timestamp(r["scheduled_tip_utc"]) < now()}
    if not todo:
        return 0
    d, sv = finals(todo)
    rows = []
    for x in d.itertuples():
        tip = pd.Timestamp(P[x.game_id]["scheduled_tip_utc"])
        cl = market(et_days(tip, 1), {x.game_id}, tip).get(x.game_id)
        rows.append({"game_id": x.game_id, "home_pts": int(x.home_points), "away_pts": int(x.away_points),
                     "settled_at": now().isoformat(), "settled_state_version": sv, "closing_market": cl})
    append(OUT / "outcomes.jsonl", rows)
    return len(rows)


def audit():
    sv = json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]
    c = duckdb.connect(str(increment(sv)), read_only=True)
    try:
        c.execute("SET TimeZone = 'UTC'")
        e = c.execute("""select canonical_game_id game_id, scheduled_tip_utc tip, home_points is not null final
                         from flagship.games where season = 2027 and game_universe = 'DI_VS_DI' and scheduled_tip_utc > ?
                         order by scheduled_tip_utc, canonical_game_id""", [T0.to_pydatetime()]).df()
    finally:
        c.close()
    P = {r["game_id"]: r for r in jl(OUT / "predictions.jsonl")}
    O = {r["game_id"] for r in jl(OUT / "outcomes.jsonl")}
    e["tip"] = pd.to_datetime(e.tip, utc=True)
    t = now()
    st = np.where(e.game_id.isin(P), "PREDICTED_PRETIP", np.where(e.tip <= t, "MISSING_NO_PRETIP_PREDICTION", "PENDING"))
    e["status"] = st
    fin = e[e.final.astype(bool)]
    pop = fin.head(600)                                          # registered population: first 600 finals after T0
    rep = {"at": t.isoformat(), "T0": T0.isoformat(), "state_version": sv, "challenger_id": CHALLENGER_ID,
           "eligible_scheduled": int(len(e)), "by_status": e.status.value_counts().to_dict(),
           "finals_after_T0": int(len(fin)), "population_so_far": int(len(pop)),
           "population_missing_pretip": int((pop.status != "PREDICTED_PRETIP").sum()),
           "population_settled_in_ledger": int(pop.game_id.isin(O).sum()),
           "incumbent_reproduced_all": bool(all(r["incumbent_reproduced"] for r in P.values())) if P else None,
           "missing_game_ids": e.loc[e.status == "MISSING_NO_PRETIP_PREDICTION", "game_id"].tolist(),
           "predicted_not_in_eligible": sorted(set(P) - set(e.game_id))}
    (OUT / "audit.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps({k: v for k, v in rep.items() if k != "missing_game_ids"}, default=str), flush=True)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "selftest":
        predict(sys.argv[2]); sys.exit(0)
    if sys.argv[1] == "run":
        n = predict(); m = settle()
        print(f"{now().isoformat()} predicted {n} settled {m}", flush=True)
    audit()
