"""Prospective SHADOW collector for the final game candidate T1C (PROTOCOL_FINAL_GAME_T1C.json, 0ff51cb). Research only:
read-only on production, append-only ledgers in T1C_DIR, never used for pricing.

T1C (frozen): Delta_T = poss * (rule(c_h, z_h) + rule(c_a, z_a)) / 100 with the WU1-C rule of results/s14f_wu1c_fit.json and
the factor parameters of results/s14f_wu1c_factor_params.json (no re-estimation); margin = incumbent production margin.
Features z: factor_fit2 on the previous season (S12 GSP games.parquet, complete 2025-26) + current-season production box
(flagship.games x flagship.team_game_outcomes) with historical_knowable_at < the production snapshot's information cutoff.

    final_t1c_shadow.py run              predict (eligible games, tip > now, earliest production snapshot) + settle + audit
    final_t1c_shadow.py selftest DAY     parity: live-path z / T1C for a past ET day vs the retrospective f_z / f_t1c rows
    final_t1c_shadow.py audit
"""
import json
import os
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

QS = Path(os.environ.get("S14_SCRIPTS", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/scripts"))
sys.path.insert(0, str(QS))
import s14f_game as F  # noqa: E402
from cbb_platform.game import forecast as GF, model as GMod, params as GP  # noqa: E402

PROD = Path("/var/lib/sports-models/cbb-originator/prod")
OUT = Path(os.environ.get("T1C_DIR", "/var/lib/sports-models/cbb-originator/qa/final-t1c"))
RES = F.RES
T0 = pd.Timestamp(os.environ.get("T1C_T0", "2026-12-03T12:00:00Z"))
N_POP, DEADLINE = 1500, pd.Timestamp("2027-02-15T23:59:00Z")
RULE = json.load(open(RES / "s14f_wu1c_fit.json"))["rule"]
FP = json.load(open(RES / "s14f_wu1c_factor_params.json"))
CHALLENGER_ID = "FINAL-T1C@0ff51cb/wu1c_fit:" + str(RULE["lam_beta"])
MK = ("GAME_TOTAL", "SPREAD", "MONEYLINE")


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


def increment(sv):
    return PROD / "state" / "versions" / sv / "increment.duckdb"


def prod_box(sv, season=2027):
    c = duckdb.connect(str(increment(sv)), read_only=True)
    try:
        c.execute("SET TimeZone = 'UTC'")
        d = c.execute(f"""
            select g.canonical_game_id game_id, g.season, g.home_team_id home, g.away_team_id away,
                   coalesce(g.neutral_site, false) neutral, greatest(h.historical_knowable_at, a.historical_knowable_at) knowable_at,
                   h.fga h_fga, h.fgm h_fgm, h.three_pm h_three_pm, h.fta h_fta, h.orb h_orb, h.drb h_drb, h.tov_total h_tov_total,
                   a.fga a_fga, a.fgm a_fgm, a.three_pm a_three_pm, a.fta a_fta, a.orb a_orb, a.drb a_drb, a.tov_total a_tov_total
            from flagship.games g
            join flagship.team_game_outcomes h on h.canonical_game_id = g.canonical_game_id and h.canonical_team_id = g.home_team_id
            join flagship.team_game_outcomes a on a.canonical_game_id = g.canonical_game_id and a.canonical_team_id = g.away_team_id
            where g.season = {season} and g.game_universe = 'DI_VS_DI' and g.home_points is not null""").df()
    finally:
        c.close()
    d["knowable_at"] = pd.to_datetime(d.knowable_at, utc=True)
    return d


def feature_sv(sv):
    """the snapshot's state version, or CURRENT when retention pruned it (point-in-time via historical_knowable_at < cutoff)"""
    return sv if increment(sv).exists() else json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]


def history(sv):
    sv = feature_sv(sv)
    cols = ["game_id", "season", "home", "away", "neutral", "knowable_at"] + [f"{s}_{c}" for s in "ha" for c in
                                                                              ("fga", "fgm", "three_pm", "fta", "orb", "drb", "tov_total")]
    prev = F.SG.G(); prev = prev[prev.season == 2026][cols]
    prev["knowable_at"] = pd.to_datetime(prev.knowable_at, utc=True)
    return F.SG.side_long(pd.concat([prev, prod_box(sv)[cols]], ignore_index=True))


def t1c(L, cut, day):
    """day: home, away, neutral, exp_home, exp_away, poss -> Delta_T, z (same algebra as s14f_game.wu1c_feat / wu1c)."""
    h = L[L.knowable_at < cut]
    o = np.ravel(np.column_stack([day.home.to_numpy(), day.away.to_numpy()]))
    dd = np.ravel(np.column_stack([day.away.to_numpy(), day.home.to_numpy()]))
    loc = np.where(np.repeat(day.neutral.astype(bool).to_numpy(), 2), 0.0, np.tile([1.0, -1.0], len(day)))
    b = pd.DataFrame({"side": np.tile(["h", "a"], len(day))})
    for f in F.FF:
        ix, a, bb, hf = F.factor_fit2(h, cut, f, 2027, FP)
        b[f"z_{f}"] = np.array([a[ix[t]] if t in ix else 0.0 for t in o]) + np.array([bb[ix[t]] if t in ix else 0.0 for t in dd]) + hf * loc
    poss = np.repeat(day.poss.to_numpy(float), 2)
    exp = np.ravel(np.column_stack([day.exp_home.to_numpy(float), day.exp_away.to_numpy(float)]))
    b["c"] = 100.0 * exp / poss
    dp = poss * F.apply_rule(RULE, b) / 100.0
    return dp[0::2] + dp[1::2], b


def snapshots(day):
    snaps = sorted((PROD / "ops" / "forecasts" / day).glob("F*/game_pmfs.parquet"))
    if not snaps:
        return None
    g = pd.concat([pd.read_parquet(s, columns=["snapshot_id", "game_id", "prediction_as_of", "home_team_id", "away_team_id", "neutral_site",
                                               "scheduled_tip_utc", "state_version", "training_cutoff_utc", "ratings_state_id",
                                               "top_down_home", "top_down_away", "expected_possessions", "games_played_min",
                                               "target_exp_home", "target_exp_away", "model_version", "params_sha256"]) for s in snaps])
    g = g.sort_values("prediction_as_of").drop_duplicates("game_id")
    g["tip"] = pd.to_datetime(g.scheduled_tip_utc, utc=True)
    return g


def market(day_dirs, gids, before):
    files = sorted(f for d in day_dirs for f in (PROD / "ops" / "game_quotes" / d).glob("GQ*.parquet"))
    out, cols = {}, ["capture_id", "game_id", "book", "market_type", "side", "point", "decimal", "collector_received_at"]
    for f in reversed(files):
        try:
            q = pd.read_parquet(f, columns=cols)
        except Exception:                                          # noqa: BLE001
            continue
        q = q[q.market_type.isin(MK) & q.game_id.isin(gids - set(out))]
        q = q[pd.to_datetime(q.collector_received_at, utc=True) < before]
        for g, x in q.groupby("game_id"):
            out[g] = {"capture_id": x.capture_id.iloc[0], "received_at": str(x.collector_received_at.max()),
                      "quotes": [[b, m, s, None if pd.isna(p) else float(p), float(dec)] for b, m, s, p, dec in
                                 zip(x.book, x.market_type, x.side, x.point, x.decimal)]}
        if len(out) == len(gids):
            break
    return out


def et_days(ts, back=1):
    d = ts.tz_convert("America/New_York").date()
    return [str(d - pd.Timedelta(days=i)) for i in range(back, -1, -1)]


def pmf_summary(h, a, n):
    gm = GP.game_model(); v = GMod.VarianceParams(**gm["variance"]); adj = GMod.AdjustParams(**gm["adjust"])
    g = GF.canonical(GMod.build(GMod.targets(float(h), float(a), float(n), v, adj), GP.endgame_ot()))
    mv, mp = g.margin()
    return {"p_home": float(mp[mv > 0].sum() / max(mp[mv != 0].sum(), 1e-12)), "coherent": bool(GF.GM.coherence(g)["COHERENT"]),
            "pmf_sha256": g.sha256()}


def predict(selftest_day=None):
    t = now(); done = set() if selftest_day else {r["game_id"] for r in jl(OUT / "predictions.jsonl")}
    rows = []
    for day in ([selftest_day] if selftest_day else et_days(t, 0)):
        g = snapshots(day)
        if g is None:
            continue
        if not selftest_day:
            g = g[(g.tip > T0) & (g.tip > t) & ~g.game_id.isin(done)]
        if not len(g):
            continue
        mk = market(et_days(t, 1) if not selftest_day else [selftest_day], set(g.game_id), t if not selftest_day else g.tip.min())
        for (sv, cut), grp in g.groupby(["state_version", "training_cutoff_utc"]):
            L = history(sv); cut = pd.Timestamp(cut)
            day_ = pd.DataFrame({"home": grp.home_team_id.to_numpy(), "away": grp.away_team_id.to_numpy(),
                                 "neutral": grp.neutral_site.astype("boolean").fillna(False).astype(bool).to_numpy(),
                                 "exp_home": grp.top_down_home.to_numpy(float), "exp_away": grp.top_down_away.to_numpy(float),
                                 "poss": grp.expected_possessions.to_numpy(float)})
            dT, Z = t1c(L, cut, day_)
            for i, x in enumerate(grp.itertuples()):
                mi = float(x.top_down_home - x.top_down_away); ti = float(x.top_down_home + x.top_down_away); tc = ti + float(dT[i])
                ch, ca = (tc + mi) / 2, (tc - mi) / 2
                pi, pc = pmf_summary(x.top_down_home, x.top_down_away, x.games_played_min), pmf_summary(ch, ca, x.games_played_min)
                rows.append({"game_id": x.game_id, "home_team_id": x.home_team_id, "away_team_id": x.away_team_id,
                             "neutral_site": bool(day_.neutral[i]), "scheduled_tip_utc": x.tip.isoformat(), "predicted_at": now().isoformat(),
                             "information_cutoff_utc": cut.isoformat(), "state_version": sv, "features_state_version": feature_sv(sv), "production_snapshot_id": x.snapshot_id,
                             "production_prediction_as_of": str(x.prediction_as_of), "production_ratings_state_id": x.ratings_state_id,
                             "incumbent_model": x.model_version, "incumbent_params_sha256": x.params_sha256,
                             "games_played_min": int(x.games_played_min), "expected_possessions": float(x.expected_possessions),
                             "inc_exp_home": float(x.top_down_home), "inc_exp_away": float(x.top_down_away), "inc_total": ti, "inc_margin": mi,
                             "t1c_delta_total": float(dT[i]), "t1c_exp_home": ch, "t1c_exp_away": ca, "t1c_total": tc,
                             "z_home": {f: float(Z[f"z_{f}"].iloc[2 * i]) for f in F.FF}, "z_away": {f: float(Z[f"z_{f}"].iloc[2 * i + 1]) for f in F.FF},
                             "inc_pmf": pi, "t1c_pmf": pc, "challenger_id": CHALLENGER_ID, "market_at_prediction": mk.get(x.game_id)})
    if selftest_day:
        d = pd.DataFrame(rows)
        rep = {"day": selftest_day, "games": len(d)}
        if len(d):
            fz = pd.read_parquet(F.W / "f_z.parquet"); ft = pd.read_parquet(F.W / "f_t1c.parquet")
            m = d.merge(ft, on="game_id", how="left")
            rep["t1c_total_vs_retro"] = {"matched": int(m.exp_home.notna().sum()),
                                         "max_abs_diff_total": float(((m.t1c_total) - (m.exp_home + m.exp_away)).abs().max()),
                                         "max_abs_diff_inc_total": float((m.inc_total - (m.exp_home + m.exp_away - m.t1c_delta_total)).abs().max())}
            zz = []
            for r in rows:
                for s, key in (("h", "z_home"), ("a", "z_away")):
                    q = fz[(fz.game_id == r["game_id"]) & (fz.side == s)]
                    if len(q):
                        zz.append(max(abs(r[key][f] - float(q[f"z_{f}"].iloc[0])) for f in F.FF))
            rep["z_max_abs_diff_vs_retro"] = float(max(zz)) if zz else None
            rep["coherent_all"] = bool(all(r["inc_pmf"]["coherent"] and r["t1c_pmf"]["coherent"] for r in rows))
            rep["with_market"] = int(d.market_at_prediction.notna().sum())
        (OUT / "selftest.json").write_text(json.dumps(rep, indent=1, default=str)); print(json.dumps(rep, default=str))
        return 0
    rows = [r for r in rows if pd.Timestamp(r["predicted_at"]) < pd.Timestamp(r["scheduled_tip_utc"])]
    append(OUT / "predictions.jsonl", rows)
    return len(rows)


def settle():
    P = {r["game_id"]: r for r in jl(OUT / "predictions.jsonl")}
    have = {r["game_id"] for r in jl(OUT / "outcomes.jsonl")}
    todo = {g for g, r in P.items() if g not in have and pd.Timestamp(r["scheduled_tip_utc"]) < now()}
    if not todo:
        return 0
    sv = json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]
    c = duckdb.connect(str(increment(sv)), read_only=True)
    try:
        d = c.execute("""select canonical_game_id game_id, home_points, away_points from flagship.games
                         where canonical_game_id in (select unnest(?)) and home_points is not null and away_points is not null""",
                      [list(todo)]).df()
    finally:
        c.close()
    rows = []
    for x in d.itertuples():
        tip = pd.Timestamp(P[x.game_id]["scheduled_tip_utc"])
        rows.append({"game_id": x.game_id, "home_pts": int(x.home_points), "away_pts": int(x.away_points), "settled_at": now().isoformat(),
                     "settled_state_version": sv, "closing_market": market(et_days(tip, 1), {x.game_id}, tip).get(x.game_id)})
    append(OUT / "outcomes.jsonl", rows)
    return len(rows)


def audit():
    sv = json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]
    c = duckdb.connect(str(increment(sv)), read_only=True)
    try:
        c.execute("SET TimeZone = 'UTC'")
        e = c.execute("""select canonical_game_id game_id, scheduled_tip_utc tip, home_points is not null final from flagship.games
                         where season = 2027 and game_universe = 'DI_VS_DI' and scheduled_tip_utc > ?
                         order by scheduled_tip_utc, canonical_game_id""", [T0.to_pydatetime()]).df()
    finally:
        c.close()
    P = {r["game_id"] for r in jl(OUT / "predictions.jsonl")}; O = {r["game_id"] for r in jl(OUT / "outcomes.jsonl")}
    e["tip"] = pd.to_datetime(e.tip, utc=True); t = now()
    e["status"] = np.where(e.game_id.isin(P), "PREDICTED_PRETIP", np.where(e.tip <= t, "MISSING_NO_PRETIP_PREDICTION", "PENDING"))
    fin = e[e.final.astype(bool)]; pop = fin.head(N_POP)
    terminal = bool(len(pop) >= N_POP or t >= DEADLINE)
    rep = {"at": t.isoformat(), "T0": T0.isoformat(), "challenger_id": CHALLENGER_ID, "state_version": sv,
           "eligible_scheduled": int(len(e)), "by_status": e.status.value_counts().to_dict(), "finals_after_T0": int(len(fin)),
           "population_so_far": int(len(pop)), "population_missing_pretip": int((pop.status != "PREDICTED_PRETIP").sum()),
           "population_settled_in_ledger": int(pop.game_id.isin(O).sum()), "terminal_condition_reached": terminal,
           "registered_population_ids_sha": __import__("hashlib").sha256(",".join(pop.game_id).encode()).hexdigest()}
    (OUT / "audit.json").write_text(json.dumps(rep, indent=1, default=str)); print(json.dumps(rep, default=str), flush=True)
    if terminal and not (OUT / "decision.json").exists():
        decide(pop)


def pmf_full(h, a, n):
    gm = GP.game_model(); v = GMod.VarianceParams(**gm["variance"]); adj = GMod.AdjustParams(**gm["adjust"])
    return GF.canonical(GMod.build(GMod.targets(float(h), float(a), float(n), v, adj), GP.endgame_ot()))


def decide(pop):
    """registered terminal rule (PROTOCOL_FINAL_GAME_T1C.json): evaluated exactly once on the registered population."""
    P = {r["game_id"]: r for r in jl(OUT / "predictions.jsonl")}; O = {r["game_id"]: r for r in jl(OUT / "outcomes.jsonl")}
    ids = [g for g in pop.game_id if g in P and g in O]
    rows = []
    for g in ids:
        p, o = P[g], O[g]; ym, yt = o["home_pts"] - o["away_pts"], o["home_pts"] + o["away_pts"]
        gi = pmf_full(p["inc_exp_home"], p["inc_exp_away"], p["games_played_min"]); gc = pmf_full(p["t1c_exp_home"], p["t1c_exp_away"], p["games_played_min"])
        r = {"game_id": g, "date": p["scheduled_tip_utc"][:10], "dseT": (yt - p["t1c_total"]) ** 2 - (yt - p["inc_total"]) ** 2}
        cl = (o.get("closing_market") or {}).get("quotes") or []
        sp = [q[3] for q in cl if q[1] == "SPREAD" and q[2] == "HOME" and q[3] is not None]
        sp_home = float(np.median(sp)) if sp else np.nan
        for tag, gg in (("i", gi), ("c", gc)):
            mv, mp = gg.margin(); tv, tp = gg.total()
            Ft = np.cumsum(tp); r[f"crpsT_{tag}"] = float(((Ft - (tv >= yt)) ** 2).sum() + max(0, tv[0] - yt))
            pw = float(mp[mv > 0].sum() / max(mp[mv != 0].sum(), 1e-12)); r[f"pw_{tag}"] = pw
            if np.isfinite(sp_home):
                x = mv + sp_home; pu = float(mp[x == 0].sum()); r[f"pc_{tag}"] = float(mp[x > 0].sum()) / max(1 - pu, 1e-12)
        r["win"] = np.nan if ym == 0 else float(ym > 0)
        r["cover"] = np.nan if not np.isfinite(sp_home) or ym + sp_home == 0 else float(ym + sp_home > 0)
        rows.append(r)
    d = pd.DataFrame(rows); eps = 1e-12
    ll = lambda pw: -(d.win * np.log(np.clip(pw, eps, 1 - eps)) + (1 - d.win) * np.log(np.clip(1 - pw, eps, 1 - eps)))  # noqa: E731
    X = {"dseT": d.dseT.to_numpy(float), "dcrpsT_pmf": (d.crpsT_c - d.crpsT_i).to_numpy(float), "dllML": (ll(d.pw_c) - ll(d.pw_i)).to_numpy(float),
         "dbrierATS": (((d.get("pc_c", np.nan) - d.cover) ** 2) - ((d.get("pc_i", np.nan) - d.cover) ** 2)).to_numpy(float)}
    dd = d.date.to_numpy(); B = {}
    u, inv = np.unique(dd, return_inverse=True); idx = np.random.default_rng(20261130).integers(0, len(u), (2000, len(u)))
    for k, x in X.items():
        ok = np.isfinite(x); s_, n_ = np.bincount(inv[ok], x[ok], len(u)), np.bincount(inv[ok], None, len(u))
        b = s_[idx].sum(1) / np.maximum(n_[idx].sum(1), 1)
        B[k] = {"d": float(np.nanmean(x)), "lo": float(np.quantile(b, .025)), "hi": float(np.quantile(b, .975)), "n": int(ok.sum())}
    conf = B["dseT"]["hi"] < 0 and B["dcrpsT_pmf"]["d"] <= 0 and B["dllML"]["hi"] <= 0.001 and B["dbrierATS"]["hi"] <= 0.001
    dec = {"decided_at": now().isoformat(), "challenger_id": CHALLENGER_ID, "population": int(len(pop)), "scored": int(len(d)),
           "missing_or_unsettled": int(len(pop) - len(d)), "metrics": B,
           "decision": "CONFIRMED" if conf else "REJECTED", "rule": "dseT UB < 0 AND production-PMF total CRPS point <= 0 AND ML log loss UB <= 0.001 AND ATS Brier UB <= 0.001 (closing HOME spread median across books, pushes void)"}
    (OUT / "decision.json").write_text(json.dumps(dec, indent=1, default=str)); print(json.dumps(dec, default=str), flush=True)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "selftest":
        predict(sys.argv[2]); sys.exit(0)
    if sys.argv[1] == "run":
        n = predict(); m = settle(); print(f"{now().isoformat()} predicted {n} settled {m}", flush=True)
    audit()
