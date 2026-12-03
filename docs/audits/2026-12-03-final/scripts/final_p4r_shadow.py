"""Final player candidate P4R — frozen prospective SHADOW collector (PROTOCOL_FINAL_PLAYER_P4R.json prospective_shadow +
amendment A2_shadow). Read-only on CBB production; writes only P4R_DIR. Never used for pricing or actionability.

    final_p4r_shadow.py run                 predict (pre-tip, latest production snapshot per game) + settle + audit (+ decide once)
    final_p4r_shadow.py selftest ET_DATE    rebuild one past slate without the pre-tip filter: invariants + feature parity report

Incumbent = the production player forecast exactly as persisted (forecast_players.parquet: p_play, min_mu (post R_RD),
min_sigma). P4R = the frozen F2025 fit (final_p4r_fit.json) applied through final_p4r.adjust (protection + KKT constrained
allocation), inputs built from production-knowable data only:
    role tier   rotation_s9.role_tier(model_inputs.role_l5_minutes_rank) of the run that produced the snapshot
    history     rotation_s9.history_features (the function the research rows were built with) on flagship.player_game_outcomes,
                same-team lines with tip < game tip and historical_knowable_at < prediction_as_of
    native      mu_nat = min_mu_s12_base (pre-R_RD), sigma_nat = min_sigma
    game script E|M_team| from the incumbent game model of the same snapshot (top_down_home/away, sd_m = VarianceParams.sd)
    absence     production CONFIRMED_UNAVAILABLE with p_play_base >= 0.5 and min_mu_base >= 10 (the R_RD population)
Scoring at the terminal decision (once): S10 harness common random numbers (seed per game, 400 sims, B1 law, Up < p), minutes
CRPS conditional on playing and unconditional, P4R - incumbent, game bootstrap B 1000 (seed 20261203).
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy.special import ndtr

QS = Path(os.environ.get("S14_SCRIPTS", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/scripts"))
sys.path.insert(0, str(QS))
import final_p4r as P4  # noqa: E402
from cbb_platform.game import params as GP, model as GMod  # noqa: E402
from cbb_platform.prod import rotation_s9 as R  # noqa: E402

H = P4.S.H                                              # S10 harness (B1 law, SIMS, SEED, P_OT) via the S12 harness
PROD = Path("/var/lib/sports-models/cbb-originator/prod")
OUT = Path(os.environ.get("P4R_DIR", "/var/lib/sports-models/cbb-originator/qa/final-p4r"))
T0 = pd.Timestamp(os.environ.get("P4R_T0", "2026-12-04T00:00:00Z"))
DEADLINE = pd.Timestamp("2027-02-15T23:59:59Z")
N_POP = 25000                                           # settled PLAYED player-games
PAR = json.load(open(P4.RES / "final_p4r_fit.json"))
CHALLENGER_ID = "FINAL-P4R@1849ed3/fit_lam_gamma:" + str(PAR["lam_gamma"])
V = GMod.VarianceParams(**GP.game_model()["variance"])
TIERS = list(P4.TIERS)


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


def current_sv():
    return json.loads((PROD / "state" / "CURRENT.json").read_text())["state_version"]


def con(sv):
    c = duckdb.connect(str(PROD / "state" / "versions" / sv / "increment.duckdb"), read_only=True)
    c.execute("SET TimeZone = 'UTC'")
    return c


def box_lines(sv):
    c = con(sv)
    try:
        L = c.execute("""select p.canonical_game_id game_id, p.canonical_team_id team_id, p.canonical_player_id player_id,
                                g.scheduled_tip_utc tip, p.minutes, p.starter, p.historical_knowable_at knowable_at
                         from flagship.player_game_outcomes p join flagship.games g on g.canonical_game_id = p.canonical_game_id
                         where g.season = 2027 and p.canonical_player_id is not null""").df()
    finally:
        c.close()
    for k in ("tip", "knowable_at"):
        L[k] = pd.to_datetime(L[k], utc=True)
    return L


def et_days(ts, back=0):
    d = ts.tz_convert("America/New_York").date()
    return [str(d - pd.Timedelta(days=i)) for i in range(back, -1, -1)]


def snapshot_rows(day):
    """latest production snapshot per game of ET `day`: players + incumbent game expectations + the run's role rank."""
    snaps = sorted((PROD / "ops" / "forecasts" / day).glob("F*/forecast_players.parquet"))
    out = []
    for sp in snaps:
        sd = sp.parent
        gp = sd / "game_pmfs.parquet"
        if not gp.exists():
            continue
        pl = pd.read_parquet(sp)
        if not len(pl):
            continue
        run = PROD / "runs" / str(pl["run_id"].iloc[0]) / "model_inputs.parquet"
        if not run.exists():
            continue
        mi = pd.read_parquet(run, columns=["game_id", "team_id", "player_id", "role_l5_minutes_rank"])
        g = pd.read_parquet(gp, columns=["game_id", "home_team_id", "away_team_id", "scheduled_tip_utc", "top_down_home",
                                         "top_down_away", "games_played_min", "snapshot_id", "prediction_as_of"])
        x = pl.merge(mi, on=["game_id", "team_id", "player_id"], how="left").merge(
            g.drop(columns=["prediction_as_of", "snapshot_id"]), on="game_id", how="inner")
        out.append(x)
    if not out:
        return None
    d = pd.concat(out, ignore_index=True)
    d["prediction_as_of"] = pd.to_datetime(d["prediction_as_of"], utc=True)
    last = d.groupby("game_id")["prediction_as_of"].transform("max")
    d = d[d["prediction_as_of"] == last].drop_duplicates(["game_id", "team_id", "player_id"]).reset_index(drop=True)
    d["tip"] = pd.to_datetime(d["scheduled_tip_utc"], utc=True)
    return d


def p4r_frame(d, L):
    """d: snapshot rows of some games. Returns per-player incumbent + P4R minutes inputs (final_p4r.adjust, frozen)."""
    cand = d[["game_id", "team_id", "player_id", "tip"]].assign(as_of=d["prediction_as_of"])
    hist = R.history_features(cand, L)
    d = d.merge(hist[["game_id", "team_id", "player_id", "tgi", "h_app_n"]], on=["game_id", "team_id", "player_id"], how="left")
    rank = d["role_l5_minutes_rank"].astype(float).fillna(99.0)
    d["role_tier"] = R.role_tier(rank)
    em = np.where(d.team_id == d.home_team_id, d.top_down_home - d.top_down_away, d.top_down_away - d.top_down_home)
    sdm = np.array([V.sd(float(h + a), float(n))[0] for h, a, n in zip(d.top_down_home, d.top_down_away, d.games_played_min)])
    A = sdm * np.sqrt(2 / np.pi) * np.exp(-em ** 2 / (2 * sdm ** 2)) + em * (1 - 2 * ndtr(-em / sdm))
    ti = np.array([TIERS.index(t) for t in d["role_tier"]])
    x = (A - np.array([P4.C_T[t] for t in TIERS])[ti]) / 10.0
    mu2 = d["min_mu"].to_numpy(float)
    mu_nat = d["min_mu_s12_base"].fillna(d["min_mu"]).to_numpy(float)
    cv = d["min_sigma"].to_numpy(float) / np.clip(mu_nat, 0.5, None)
    stab = d["h_app_n"].fillna(0).to_numpy(float) / np.clip(d["tgi"].fillna(0).to_numpy(float), 1, None)
    F = np.column_stack([mu2 / 10.0, cv, stab]) - np.array([PAR["centering_F"][t] for t in TIERS])[ti]
    absent = ((d["player_suppression"].fillna("") == "CONFIRMED_UNAVAILABLE") & (d["p_play_base"].fillna(0) >= 0.5)
              & (d["min_mu_base"].fillna(0) >= 10)).to_numpy()
    X = {"ti": ti, "x": x, "n": d["h_app_n"].fillna(0).to_numpy(float), "F": F, "absent": absent,
         "tg": pd.factorize(d["game_id"] + "|" + d["team_id"])[0]}
    q = d["p_play"].to_numpy(float)
    dp, s, prot, sup = P4.adjust(PAR, X, mu2, q)
    d = d.assign(A=A, x=x, cv=cv, stab=stab, absent_r_rd=absent, p4r_dmu=dp, p4r_sig_mult=s, protected=prot, suppressed=sup)
    return d


def predict(selftest_day=None):
    t = now()
    done = set() if selftest_day else {r["game_id"] for r in jl(OUT / "predictions_games.jsonl")}
    L = None
    rows, games = [], []
    for day in ([selftest_day] if selftest_day else et_days(t, 0)):
        d = snapshot_rows(day)
        if d is None:
            continue
        if not selftest_day:
            d = d[(d.tip > T0) & (d.tip > t) & ~d.game_id.isin(done)]
        if not len(d):
            continue
        L = box_lines(current_sv()) if L is None else L
        d = p4r_frame(d, L)
        for gid, g in d.groupby("game_id"):
            games.append({"game_id": gid, "scheduled_tip_utc": g.tip.iloc[0].isoformat(), "predicted_at": now().isoformat(),
                          "production_snapshot_id": g.snapshot_id.iloc[0], "production_prediction_as_of": g.prediction_as_of.iloc[0].isoformat(),
                          "production_run_id": g.run_id.iloc[0], "engine_id": g.engine_id.iloc[0], "challenger_id": CHALLENGER_ID,
                          "players": int(len(g)), "protected": int(g.protected.sum()), "suppressed_rows": int(g.suppressed.sum()),
                          "max_abs_team_sum_q_dmu": float(np.abs((g.p_play * g.p4r_dmu).groupby(g.team_id).sum()).max())})
            for x in g.itertuples():
                rows.append({"game_id": gid, "team_id": x.team_id, "player_id": x.player_id, "role_tier": x.role_tier,
                             "cold_start_class": x.cold_start_class, "p_play": float(x.p_play), "inc_mu": float(x.min_mu),
                             "inc_sigma": float(x.min_sigma), "p4r_mu": float(x.min_mu + x.p4r_dmu),
                             "p4r_sigma": float(x.min_sigma * x.p4r_sig_mult), "protected": bool(x.protected),
                             "suppressed": bool(x.suppressed), "x": float(x.x), "A": float(x.A), "tgi": float(x.tgi) if pd.notna(x.tgi) else None,
                             "h_app_n": float(x.h_app_n) if pd.notna(x.h_app_n) else None, "absent_r_rd": bool(x.absent_r_rd)})
    if selftest_day:
        return selftest_report(selftest_day, pd.DataFrame(rows), games)
    gok = {g["game_id"] for g in games if pd.Timestamp(g["predicted_at"]) < pd.Timestamp(g["scheduled_tip_utc"])}
    append(OUT / "predictions_players.jsonl", [r for r in rows if r["game_id"] in gok])
    append(OUT / "predictions_games.jsonl", [g for g in games if g["game_id"] in gok])
    return len(gok)


def replay(day):
    """End-to-end exercise (pre-T0 slate, scratch OUT/replay_DAY, never part of the population): predict without the pre-tip
    filter, settle from the production box, decide on that slate."""
    global OUT
    OUT = OUT / f"replay_{day}"; OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*.json*"):
        f.unlink()
    t = now(); d = p4r_frame(snapshot_rows(day), box_lines(current_sv()))
    games = [{"game_id": g, "scheduled_tip_utc": x.tip.iloc[0].isoformat()} for g, x in d.groupby("game_id")]
    append(OUT / "predictions_games.jsonl", games)
    append(OUT / "predictions_players.jsonl", [{"game_id": x.game_id, "team_id": x.team_id, "player_id": x.player_id, "role_tier": x.role_tier,
                                                "cold_start_class": x.cold_start_class, "p_play": float(x.p_play), "inc_mu": float(x.min_mu),
                                                "inc_sigma": float(x.min_sigma), "p4r_mu": float(x.min_mu + x.p4r_dmu),
                                                "p4r_sigma": float(x.min_sigma * x.p4r_sig_mult)} for x in d.itertuples()])
    n = settle()
    pop = sorted({r["game_id"] for r in jl(OUT / "outcomes_games.jsonl")})
    decide(pop)
    print(json.dumps({"replay_day": day, "games_settled": n, "sec": round((now() - t).total_seconds(), 1)}))


def selftest_report(day, d, games):
    rep = {"day": day, "games": len(games), "players": int(len(d))}
    if len(d):
        prot = d.protected.to_numpy()
        rep.update({
            "protected_rows": int(prot.sum()),
            "protected_identical": bool(np.allclose(d.loc[prot, "p4r_mu"], d.loc[prot, "inc_mu"], rtol=0, atol=0)
                                        and np.allclose(d.loc[prot, "p4r_sigma"], d.loc[prot, "inc_sigma"], rtol=0, atol=0)),
            "cold_no_history_all_protected": bool(d.loc[d.cold_start_class == "COLD_NO_HISTORY", "protected"].all()),
            "absent_all_protected": bool(d.loc[d.absent_r_rd, "protected"].all()),
            "q0_all_protected": bool(d.loc[d.p_play <= 0, "protected"].all()),
            "max_abs_team_sum_q_dmu": float(max(g["max_abs_team_sum_q_dmu"] for g in games)),
            "bounds_ok": bool(((d.p4r_mu >= np.minimum(1.0, d.inc_mu) - 1e-9) & (d.p4r_mu <= np.maximum(38.0, d.inc_mu) + 1e-9)).all()),
            "changed_rows": int((~prot & ((d.p4r_mu != d.inc_mu) | (d.p4r_sigma != d.inc_sigma))).sum()),
            "suppressed_rows": int(d.suppressed.sum()),
            "tier_counts": d.role_tier.value_counts().to_dict(),
            "x_by_tier_mean": d.groupby("role_tier").x.mean().round(4).to_dict(),
            "dmu_by_tier_mean_abs": (d.p4r_mu - d.inc_mu).abs().groupby(d.role_tier).mean().round(4).to_dict(),
            "h_app_n_missing": int(d.h_app_n.isna().sum())})
    (OUT / "selftest.json").write_text(json.dumps(rep, indent=1, default=str)); print(json.dumps(rep, default=str))
    return 0


def settle():
    G = {r["game_id"]: r for r in jl(OUT / "predictions_games.jsonl")}
    have = {r["game_id"] for r in jl(OUT / "outcomes_games.jsonl")}
    todo = [g for g, r in G.items() if g not in have and pd.Timestamp(r["scheduled_tip_utc"]) < now()]
    if not todo:
        return 0
    sv = current_sv(); c = con(sv)
    try:
        fin = set(c.execute("""select canonical_game_id from flagship.games where canonical_game_id in (select unnest(?))
                               and home_points is not null""", [todo]).df().iloc[:, 0])
        b = c.execute("""select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, minutes
                         from flagship.player_game_outcomes where canonical_game_id in (select unnest(?))""", [sorted(fin)]).df()
    finally:
        c.close()
    if not fin:
        return 0
    P = [r for r in jl(OUT / "predictions_players.jsonl") if r["game_id"] in fin]
    mins = {(r.game_id, r.team_id, r.player_id): r.minutes for r in b.itertuples()}
    rows = []
    for r in P:
        m = mins.get((r["game_id"], r["team_id"], r["player_id"]))
        m = 0 if m is None or pd.isna(m) else int(m)
        rows.append({"game_id": r["game_id"], "team_id": r["team_id"], "player_id": r["player_id"], "minutes": m, "played": m > 0})
    append(OUT / "outcomes_players.jsonl", rows)
    append(OUT / "outcomes_games.jsonl", [{"game_id": g, "settled_at": now().isoformat(), "settled_state_version": sv} for g in sorted(fin)])
    return len(fin)


def audit():
    G = {r["game_id"]: r for r in jl(OUT / "predictions_games.jsonl")}
    O = pd.DataFrame(jl(OUT / "outcomes_players.jsonl"))
    t = now()
    played = O[O["played"]] if len(O) else O
    order = sorted({g for g in (O.game_id.unique() if len(O) else [])}, key=lambda g: (G[g]["scheduled_tip_utc"], g))
    cum, pop = 0, []
    if len(O):
        npl = played.groupby("game_id").size()
        for g in order:
            if cum >= N_POP:
                break
            pop.append(g); cum += int(npl.get(g, 0))
    terminal = bool(cum >= N_POP or t >= DEADLINE)
    rep = {"at": t.isoformat(), "T0": T0.isoformat(), "challenger_id": CHALLENGER_ID, "games_predicted": len(G),
           "games_settled": int(O.game_id.nunique()) if len(O) else 0, "played_player_games_settled": int(len(played)),
           "population_games": len(pop), "population_played": cum, "terminal_condition_reached": terminal,
           "population_ids_sha": hashlib.sha256(",".join(pop).encode()).hexdigest()}
    (OUT / "audit.json").write_text(json.dumps(rep, indent=1, default=str)); print(json.dumps(rep, default=str), flush=True)
    if terminal and not (OUT / "decision.json").exists() and pop:
        decide(pop)


def score_game(gid, g):
    """S10 CRN minutes CRPS for both laws of one game (rows identical for protected players -> differences exactly 0)."""
    rng = np.random.default_rng(np.random.SeedSequence([H.SEED, int(gid.encode().hex()[-12:], 16)]))
    S = H.SIMS
    dur = R.duration(rng.random(S), H.P_OT)
    Z = rng.standard_normal((S, len(g))); Up = rng.random((S, len(g)))
    p = g["p_play"].to_numpy(float); act = Up < p[None]
    yv = np.where(g["played"].to_numpy(bool), g["minutes"].to_numpy(float), 0.0); pl = g["played"].to_numpy(bool)
    k = np.arange(1, S + 1)[:, None]; out = {}
    for tag in ("inc", "p4r"):
        loc, sc, bn = H.b1_params(g[f"{tag}_mu"].to_numpy(float), g[f"{tag}_sigma"].to_numpy(float))
        M = R.b1_draw(loc, sc, H.B1_Q[bn], ndtr(Z), dur); X = act * M
        Ms, Xs = np.sort(M, 0), np.sort(X, 0)
        out[f"crps_c_{tag}"] = np.where(pl, np.abs(M - yv[None]).mean(0) - (Ms * (2 * k - S - 1)).sum(0) / S ** 2, np.nan)
        out[f"crps_u_{tag}"] = np.abs(X - yv[None]).mean(0) - (Xs * (2 * k - S - 1)).sum(0) / S ** 2
    return out


def decide(pop):
    """registered terminal rule, evaluated exactly once on the registered population."""
    P = pd.DataFrame([r for r in jl(OUT / "predictions_players.jsonl") if r["game_id"] in set(pop)])
    O = pd.DataFrame([r for r in jl(OUT / "outcomes_players.jsonl") if r["game_id"] in set(pop)])
    d = P.merge(O, on=["game_id", "team_id", "player_id"], how="inner")
    parts = []
    for gid, g in d.groupby("game_id", sort=True):
        g = g.reset_index(drop=True); parts.append(g.assign(**score_game(gid, g)))
    e = pd.concat(parts, ignore_index=True)
    e["dc"] = e.crps_c_p4r - e.crps_c_inc; e["du"] = e.crps_u_p4r - e.crps_u_inc
    u, inv = np.unique(e.game_id.to_numpy(), return_inverse=True)
    idx = np.random.default_rng(20261203).integers(0, len(u), (1000, len(u)))

    def boot(mask, col):
        x = e[col].to_numpy(float); ok = mask & np.isfinite(x)
        s_, n_ = np.bincount(inv[ok], x[ok], len(u)), np.bincount(inv[ok], None, len(u))
        b = s_[idx].sum(1) / np.maximum(n_[idx].sum(1), 1)
        return {"d": float(x[ok].mean()) if ok.any() else None, "lo": float(np.quantile(b, .025)), "hi": float(np.quantile(b, .975)), "n": int(ok.sum())}
    allm = np.ones(len(e), bool)
    pops = {"overall": allm, **{f"tier={t}": (e.role_tier == t).to_numpy() for t in TIERS},
            "cold=COLD_NO_HISTORY": (e.cold_start_class == "COLD_NO_HISTORY").to_numpy()}
    M = {k: {"crps_c": boot(m, "dc"), "crps_u": boot(m, "du")} for k, m in pops.items()}
    prot_ok = all((M[k]["crps_c"]["d"] is None or M[k]["crps_c"]["d"] <= 0) and (M[k]["crps_u"]["d"] is None or M[k]["crps_u"]["d"] <= 0)
                  for k in pops if k != "overall")
    conf = bool(M["overall"]["crps_c"]["hi"] < 0 and prot_ok)
    dec = {"decided_at": now().isoformat(), "challenger_id": CHALLENGER_ID, "population_games": len(pop), "scored_rows": int(len(e)),
           "metrics": M, "decision": "CONFIRMED" if conf else "REJECTED",
           "rule": "overall minutes crps_c 95% game-bootstrap UB < 0 AND TOP5 / ROTATION_6_8 / BENCH_9PLUS / COLD_NO_HISTORY crps_c and crps_u points <= 0"}
    (OUT / "decision.json").write_text(json.dumps(dec, indent=1, default=str)); print(json.dumps(dec, default=str), flush=True)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "selftest":
        predict(sys.argv[2]); sys.exit(0)
    if sys.argv[1] == "replay":
        replay(sys.argv[2]); sys.exit(0)
    if sys.argv[1] == "run":
        n = predict(); m = settle(); print(f"{now().isoformat()} predicted {n} games, settled {m}", flush=True)
    audit()
