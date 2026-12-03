"""Final player candidate P4R5C (P4R + WU5-C FG3M component) — frozen prospective SHADOW collector
(PROTOCOL_FINAL_PLAYER_P4R.json amendment A3_p4r5c_shadow). Owner authorization 2026-12-03: compact acquisition of 2026-27
CBBD shooting plays for autonomous P4R5C prospective validation. Read-only on CBB production and on qa/final-p4r; writes only
P4R5C_DIR. Never used for pricing or actionability. The API key comes from the unit EnvironmentFile and is never printed/logged.

    final_p4r5c_shadow.py run              acquire (bounded) + capture (pre-tip) + settle + audit (+ decide once)
    final_p4r5c_shadow.py backfill         season-to-date shot acquisition (/plays/team greedy cover, cap 260 calls)
    final_p4r5c_shadow.py freeze           compute the frozen factor constants (L_2026 THREE) -> P4R5C_DIR/frozen_params.json
    final_p4r5c_shadow.py selftest DAY     factors for one past slate (coverage, distribution, box-parity) without writing state
    final_p4r5c_shadow.py replay DAY       end-to-end scoring exercise on the P4R replay of DAY (pre-T0; scratch dir)

Factor (identical to s14f_player.wu5c_fit / factors, FG3M part): window W = THREE attempts/makes of the player's 2026-27 games
knowable before the P4R prediction_as_of + 0.5 x his 2025-26 THREE counts (qa/s14 f5_shots_2026, shot-play derived);
ph = (m + k L) / (a + k) with k_THREE (frozen s14f_wu5c_fit.json) and L = 2025-26 league THREE rate (previous season, as the
F2026 evaluation used 2024-25); f3 = a ph / m if a >= 10 and m > 0 else 1; factor = clip(f3 ** omega_FG3M, 0.8, 1.25).
Stat scoring = S10 harness stat_block (as development) on the P4R shadow's CRN minutes draws:
    INC   incumbent minutes law, production native stat means (model_inputs {stat}_mu at anchor min_mu_s12_base)
    P4R   P4R minutes law, same stat means
    P4R5C P4R minutes law, FG3M mean x factor
"""
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

import final_p4r_shadow as PS  # noqa: E402  (frozen P4R collector: helpers + identical CRN draws)

H, R = PS.H, PS.R
PROD = PS.PROD
P4R_DIR = Path(os.environ.get("P4R_DIR", "/var/lib/sports-models/cbb-originator/qa/final-p4r"))
OUT = Path(os.environ.get("P4R5C_DIR", "/var/lib/sports-models/cbb-originator/qa/final-p4r5c"))
F5 = Path(os.environ.get("F5_DIR", "/var/lib/sports-models/cbb-originator/qa/s14-20261202/f5"))
T0 = pd.Timestamp(os.environ.get("P4R5C_T0", "2026-12-05T00:00:00Z"))
DEADLINE = pd.Timestamp("2027-02-15T23:59:59Z")
N_POP = 25000
WU5 = json.load(open(PS.P4.RES / "s14f_wu5c_fit.json"))
K3, OM3 = WU5["k"]["THREE"]["k"], WU5["omega_FG3M"]["omega"]
API = "https://api.collegebasketballdata.com"
RANGES = {"rim": "RIM", "jumper": "JUMPER", "three_pointer": "THREE", "free_throw": "FT"}
DAILY_CAP, BACKFILL_CAP, TOTAL_CAP, SPACING, TIMEOUT = 60, 260, 4000, 1.0, 180
ST, COMBOS = list(H.ST), dict(H.COMBOS)
STATS12 = ST + list(COMBOS)
BOX = {"PTS": "points", "REB": "reb", "AST": "ast", "FG3M": "three_pm", "STL": "stl", "BLK": "blk", "TOV": "tov"}
TIERS = PS.TIERS
CHALLENGER_ID = PS.CHALLENGER_ID.replace("FINAL-P4R@", "FINAL-P4R5C@") + f"/omega3:{OM3:.6f}"


# ============================================================================ acquisition (compact, bounded)
def calls_used():
    return sum(1 for _ in open(OUT / "acq_requests.jsonl")) if (OUT / "acq_requests.jsonl").exists() else 0


def get(path, params, key, cap, tag, n):
    if n[0] >= cap or calls_used() >= TOTAL_CAP:
        return None
    n[0] += 1
    t0 = time.time()
    try:
        req = urllib.request.Request(f"{API}{path}?{urllib.parse.urlencode(params)}",
                                     headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                                              "Accept-Encoding": "gzip", "User-Agent": "cbb-originator-research"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read(); st = r.status
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
        plays = json.loads(body)
        PS.append(OUT / "acq_requests.jsonl", [{"at": PS.now().isoformat(), "req": tag, "status": st, "bytes": len(body),
                                                "sha256": hashlib.sha256(body).hexdigest(), "n_plays": len(plays), "sec": round(time.time() - t0, 2)}])
        time.sleep(SPACING)
        return plays
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        PS.append(OUT / "acq_requests.jsonl", [{"at": PS.now().isoformat(), "req": tag, "error": type(e).__name__, "status": getattr(e, "code", None)}])
        time.sleep(5)
        return None


def reduce(plays):
    out = []
    for p in plays or []:
        si = p.get("shotInfo") or {}
        rg = RANGES.get(si.get("range")); sh = si.get("shooter") or {}
        sid = sh.get("id") if isinstance(sh, dict) else sh
        if rg is not None and sid is not None:
            out.append((str(p.get("id")), str(p.get("gameId")), str(p.get("teamId")), str(sid), rg, int(bool(si.get("made")))))
    return pd.DataFrame(out, columns=["play_id", "cbbd_game_id", "cbbd_team_id", "athlete_id", "rg", "made"])


def finals(c):
    return c.execute("""select g.canonical_game_id game_id, regexp_extract(g.source_record_key, 'id=([0-9]+)', 1) cbbd_game_id,
                               g.game_date_et, g.home_team_id, g.away_team_id
                        from flagship.games g where g.season = 2027 and g.home_points is not null and g.has_player_box_score
                          and g.source_system like 'CBBD%'""").df()


def have_games():
    parts = sorted((OUT / "parts").glob("*.parquet"))
    return set(pd.concat([pd.read_parquet(f, columns=["cbbd_game_id"]) for f in parts]).cbbd_game_id) if parts else set()


def acquire(backfill=False):
    key = os.environ.get("CBBD_API_KEY")
    if not key:
        PS.append(OUT / "acq_runs.jsonl", [{"at": PS.now().isoformat(), "status": "NO_KEY"}]); return 0
    (OUT / "parts").mkdir(parents=True, exist_ok=True)
    c = PS.con(PS.current_sv())
    try:
        G = finals(c)
        teams = c.execute("select canonical_team_id, school from core.teams").df()
    finally:
        c.close()
    import duckdb                                  # frozen history core.teams (the increment holds only new teams)
    h = duckdb.connect(os.environ.get("CBB_HISTORY_CANDIDATE", "/var/lib/sports-models/cbb-originator/history/cbb_production_history_minimal.duckdb"), read_only=True)
    try:
        teams = pd.concat([h.execute("select canonical_team_id, school from core.teams").df(), teams]).drop_duplicates("canonical_team_id", keep="last")
    finally:
        h.close()
    G["game_date_et"] = pd.to_datetime(G.game_date_et).dt.date.astype(str)
    have = have_games(); miss = G[~G.cbbd_game_id.isin(have)]
    n = [0]; cap = BACKFILL_CAP if backfill else DAILY_CAP; got = 0
    if backfill:                                   # greedy team cover of every missing final (amendment A2 method)
        name = dict(zip(teams.canonical_team_id, teams.school)); left = set(miss.game_id)
        by_team = {}
        for g in miss.itertuples():
            for t in (g.home_team_id, g.away_team_id):
                by_team.setdefault(t, set()).add(g.game_id)
        want = set(miss.cbbd_game_id)
        while left and n[0] < cap:
            t = max(by_team, key=lambda x: len(by_team[x] & left))
            if not by_team[t] & left or t not in name:
                by_team.pop(t, None)
                if not by_team:
                    break
                continue
            pl = get("/plays/team", {"season": 2027, "team": name[t], "shootingPlaysOnly": "true"}, key, cap, f"team:{name[t]}", n)
            covered = by_team.pop(t)
            if pl is not None:
                x = reduce(pl); x = x[x.cbbd_game_id.isin(want)]
                x.to_parquet(OUT / "parts" / f"team_{hashlib.sha1(name[t].encode()).hexdigest()[:10]}_{PS.now():%Y%m%dT%H%M%S}.parquet", index=False)
                got += x.cbbd_game_id.nunique(); left -= covered
    else:                                          # daily: /plays/date per missing ET date (<= 3 most recent), then per-game fill
        for d in sorted(miss.game_date_et.unique())[-3:]:
            pl = get("/plays/date", {"date": d, "shootingPlaysOnly": "true", "utcOffset": -5}, key, cap, f"date:{d}", n)
            if pl is not None:
                x = reduce(pl); x = x[x.cbbd_game_id.isin(set(miss.cbbd_game_id))]
                x.to_parquet(OUT / "parts" / f"date_{d}_{PS.now():%Y%m%dT%H%M%S}.parquet", index=False); got += x.cbbd_game_id.nunique()
        have = have_games(); tries = pd.Series([r.get("req", "") for r in PS.jl(OUT / "acq_requests.jsonl")]).value_counts()
        for g in G[~G.cbbd_game_id.isin(have)].sort_values("game_date_et", ascending=False).itertuples():
            if tries.get(f"game:{g.cbbd_game_id}", 0) >= 3:
                continue                           # bounded retries per game
            pl = get(f"/plays/game/{g.cbbd_game_id}", {"shootingPlaysOnly": "true"}, key, cap, f"game:{g.cbbd_game_id}", n)
            if pl is None:
                if n[0] >= cap:
                    break
                continue
            x = reduce(pl); x.to_parquet(OUT / "parts" / f"game_{g.cbbd_game_id}.parquet", index=False); got += int(len(x) > 0)
    rep = {"at": PS.now().isoformat(), "mode": "backfill" if backfill else "daily", "calls": n[0], "games_added": got,
           "finals": int(len(G)), "finals_with_shots": int(G.cbbd_game_id.isin(have_games()).sum()), "calls_total": calls_used()}
    PS.append(OUT / "acq_runs.jsonl", [rep]); print(json.dumps(rep), flush=True)
    return got


def shots_2027(c):
    """acquired 2026-27 shot summaries mapped to canonical ids via the production box (game_id=..;athleteId_record=..)."""
    parts = sorted((OUT / "parts").glob("*.parquet"))
    if not parts:
        return pd.DataFrame(columns=["game_id", "player_id", "knowable_at", "a3", "m3"])
    a = pd.concat([pd.read_parquet(f) for f in parts], ignore_index=True).drop_duplicates("play_id")
    a = a[a.rg == "THREE"].groupby(["cbbd_game_id", "athlete_id"]).made.agg(a3="size", m3="sum").reset_index()
    pm = c.execute("""select regexp_extract(source_record_key, 'game_id=([0-9]+)', 1) cbbd_game_id,
                             regexp_extract(source_record_key, 'athleteId_record=([0-9]+)', 1) athlete_id,
                             canonical_game_id game_id, canonical_player_id player_id, historical_knowable_at knowable_at,
                             three_pa, three_pm
                      from flagship.player_game_outcomes where season = 2027 and canonical_player_id is not null""").df()
    x = pm.merge(a, on=["cbbd_game_id", "athlete_id"], how="inner")
    x["knowable_at"] = pd.to_datetime(x.knowable_at, utc=True)
    return x[["game_id", "player_id", "knowable_at", "a3", "m3", "three_pa", "three_pm"]]


def box_2027(c):
    x = c.execute("""select canonical_game_id game_id, canonical_player_id player_id, historical_knowable_at knowable_at,
                            three_pa, three_pm from flagship.player_game_outcomes
                     where season = 2027 and canonical_player_id is not null""").df()
    x["knowable_at"] = pd.to_datetime(x.knowable_at, utc=True)
    return x


def prev_2026():
    s = pd.read_parquet(F5 / "f5_shots_2026.parquet", columns=["player_id", "a_THREE", "m_THREE"])
    return s.groupby("player_id")[["a_THREE", "m_THREE"]].sum() * 0.5


def freeze():
    b = pd.read_parquet(F5 / "f5_box_2023_2026.parquet"); s = pd.read_parquet(F5 / "f5_shots_2026.parquet")
    m = b[b.season == 2026][["game_id", "team_id", "player_id"]].merge(s, on=["game_id", "team_id", "player_id"], how="left")
    L = float(m.m_THREE.fillna(0).sum() / m.a_THREE.fillna(0).sum())
    out = {"frozen_at": PS.now().isoformat(), "k_THREE": K3, "omega_FG3M": OM3, "L_THREE_2026": L, "clip": [0.8, 1.25],
           "min_a": 10, "prev_weight": 0.5, "source": "s14f_wu5c_fit.json + qa/s14 f5 (2025-26 shot plays, canonical ids)"}
    (OUT / "frozen_params.json").write_text(json.dumps(out, indent=1)); print(json.dumps(out))


def factors(players, as_of, tip, S27, prev, L):
    """players: DataFrame with player_id; as_of/tip scalars. Returns f3 + window counts (shot-derived) for each row."""
    cur = S27[(S27.knowable_at < as_of)].groupby("player_id")[["a3", "m3"]].sum()
    a = cur.a3.reindex(players.player_id).fillna(0).to_numpy(float) + prev.a_THREE.reindex(players.player_id).fillna(0).to_numpy(float)
    m = cur.m3.reindex(players.player_id).fillna(0).to_numpy(float) + prev.m_THREE.reindex(players.player_id).fillna(0).to_numpy(float)
    ph = (m + K3 * L) / (a + K3)
    f3 = np.where((a >= 10) & (m > 0), a * ph / np.where(m > 0, m, 1), 1.0)
    return np.clip(f3 ** OM3, 0.8, 1.25), a, m


# ============================================================================ capture (pre-tip)
def snapshot_dir(sid, tip):
    for day in PS.et_days(pd.Timestamp(tip), 1):
        p = PROD / "ops" / "forecasts" / day / sid
        if p.exists():
            return p
    hits = list((PROD / "ops" / "forecasts").glob(f"*/{sid}"))
    return hits[0] if hits else None


def capture(only=None, out=None):
    out = out or OUT; t = PS.now()
    G = PS.jl(P4R_DIR / "predictions_games.jsonl") if only is None else only
    done = {r["game_id"] for r in PS.jl(out / "capture_games.jsonl")}
    todo = [g for g in G if g["game_id"] not in done and (only is not None or
            (pd.Timestamp(g["scheduled_tip_utc"]) > T0 and pd.Timestamp(g["scheduled_tip_utc"]) > t))]
    if not todo:
        return 0
    fp = json.load(open(OUT / "frozen_params.json")); L = fp["L_THREE_2026"]
    c = PS.con(PS.current_sv())
    try:
        S27 = shots_2027(c); B27 = box_2027(c)
    finally:
        c.close()
    prev = prev_2026(); P = pd.DataFrame(PS.jl(P4R_DIR / "predictions_players.jsonl") if only is None else [])
    rows, games = [], []
    for g in todo:
        sd = snapshot_dir(g["production_snapshot_id"], g["scheduled_tip_utc"])
        if sd is None:
            continue
        mi = pd.read_parquet(PROD / "runs" / g["production_run_id"] / "model_inputs.parquet",
                             columns=["game_id", "team_id", "player_id", "min_mu_s12_base", "min_mu"] + [f"{s}_mu" for s in ST])
        mi = mi[mi.game_id == g["game_id"]].reset_index(drop=True)
        if only is None:
            pl = P[P.game_id == g["game_id"]][["team_id", "player_id"]]
            mi = pl.merge(mi, on=["team_id", "player_id"], how="left")
        as_of = pd.Timestamp(g["production_prediction_as_of"])
        f3, a, m = factors(mi, as_of, g["scheduled_tip_utc"], S27, prev, L)
        cb = B27[B27.knowable_at < as_of].groupby("player_id")[["three_pa", "three_pm"]].sum()
        ab = cb.three_pa.reindex(mi.player_id).fillna(0).to_numpy(float) + prev.a_THREE.reindex(mi.player_id).fillna(0).to_numpy(float)
        mb = cb.three_pm.reindex(mi.player_id).fillna(0).to_numpy(float) + prev.m_THREE.reindex(mi.player_id).fillna(0).to_numpy(float)
        phb = (mb + K3 * L) / (ab + K3); f3b = np.clip(np.where((ab >= 10) & (mb > 0), ab * phb / np.where(mb > 0, mb, 1), 1.0) ** OM3, 0.8, 1.25)
        anchor = mi.min_mu_s12_base.fillna(mi.min_mu).to_numpy(float)
        for i, x in enumerate(mi.itertuples()):
            rows.append({"game_id": g["game_id"], "team_id": x.team_id, "player_id": x.player_id, "anchor": float(anchor[i]),
                         **{f"{s}_mu": float(getattr(x, f"{s}_mu")) for s in ST}, "f3": float(f3[i]), "a3_window": float(a[i]),
                         "m3_window": float(m[i]), "f3_box_diag": float(f3b[i])})
        games.append({"game_id": g["game_id"], "scheduled_tip_utc": g["scheduled_tip_utc"], "captured_at": PS.now().isoformat(),
                      "production_snapshot_id": g["production_snapshot_id"], "production_prediction_as_of": g["production_prediction_as_of"],
                      "players": int(len(mi)), "adjusted": int((f3 != 1).sum()), "challenger_id": CHALLENGER_ID})
    ok = {x["game_id"] for x in games if only is not None or pd.Timestamp(x["captured_at"]) < pd.Timestamp(x["scheduled_tip_utc"])}
    PS.append(out / "capture_players.jsonl", [r for r in rows if r["game_id"] in ok])
    PS.append(out / "capture_games.jsonl", [x for x in games if x["game_id"] in ok])
    return len(ok)


# ============================================================================ settle / audit / decide
def settle(out=None):
    out = out or OUT
    C = {r["game_id"]: r for r in PS.jl(out / "capture_games.jsonl")}
    have = {r["game_id"] for r in PS.jl(out / "outcomes_games.jsonl")}
    todo = [g for g, r in C.items() if g not in have and pd.Timestamp(r["scheduled_tip_utc"]) < PS.now()]
    if not todo:
        return 0
    sv = PS.current_sv(); c = PS.con(sv)
    try:
        fin = set(c.execute("select canonical_game_id from flagship.games where canonical_game_id in (select unnest(?)) and home_points is not null",
                            [todo]).df().iloc[:, 0])
        b = c.execute(f"""select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, minutes,
                                 {', '.join(BOX.values())} from flagship.player_game_outcomes where canonical_game_id in (select unnest(?))""",
                      [sorted(fin)]).df()
    finally:
        c.close()
    if not fin:
        return 0
    bx = {(r.game_id, r.team_id, r.player_id): r for r in b.itertuples()}
    rows = []
    for r in PS.jl(out / "capture_players.jsonl"):
        if r["game_id"] not in fin:
            continue
        x = bx.get((r["game_id"], r["team_id"], r["player_id"]))
        mins = 0 if x is None or pd.isna(x.minutes) else int(x.minutes)
        rows.append({"game_id": r["game_id"], "team_id": r["team_id"], "player_id": r["player_id"], "minutes": mins, "played": mins > 0,
                     **{f"y_{s}": (int(getattr(x, col)) if x is not None and pd.notna(getattr(x, col)) else 0) for s, col in BOX.items()}})
    PS.append(out / "outcomes_players.jsonl", rows)
    PS.append(out / "outcomes_games.jsonl", [{"game_id": g, "settled_at": PS.now().isoformat(), "settled_state_version": sv} for g in sorted(fin)])
    return len(fin)


def audit():
    C = {r["game_id"]: r for r in PS.jl(OUT / "capture_games.jsonl")}
    O = pd.DataFrame(PS.jl(OUT / "outcomes_players.jsonl")); t = PS.now()
    pop, cum = [], 0
    if len(O):
        npl = O[O.played].groupby("game_id").size()
        for g in sorted(O.game_id.unique(), key=lambda g: (C[g]["scheduled_tip_utc"], g)):
            if cum >= N_POP:
                break
            pop.append(g); cum += int(npl.get(g, 0))
    p4r_dec = (P4R_DIR / "decision.json")
    terminal = bool(cum >= N_POP or t >= DEADLINE)
    rep = {"at": t.isoformat(), "T0": T0.isoformat(), "challenger_id": CHALLENGER_ID, "games_captured": len(C),
           "games_settled": int(O.game_id.nunique()) if len(O) else 0, "population_games": len(pop), "population_played": cum,
           "terminal_condition_reached": terminal, "p4r_decision_available": p4r_dec.exists(), "acq_calls_total": calls_used(),
           "population_ids_sha": hashlib.sha256(",".join(pop).encode()).hexdigest()}
    (OUT / "audit.json").write_text(json.dumps(rep, indent=1)); print(json.dumps(rep), flush=True)
    if terminal and pop and p4r_dec.exists() and not (OUT / "decision.json").exists():
        decide(pop, OUT, json.loads(p4r_dec.read_text())["decision"])


def score_game(gid, g):
    """CRN identical to final_p4r_shadow.score_game (seed per game, dur, Z, Up), then S10 stat_block for INC / P4R / P4R5C."""
    rng = np.random.default_rng(np.random.SeedSequence([H.SEED, int(gid.encode().hex()[-12:], 16)]))
    S = H.SIMS
    dur = R.duration(rng.random(S), H.P_OT)
    Z = rng.standard_normal((S, len(g))); rng.random((S, len(g)))     # Up (participation) is not used by the stat scores
    pl = g["played"].to_numpy(bool)
    yst = {s: g[f"y_{s}"].to_numpy(int) for s in ST}
    for c_, parts in COMBOS.items():
        yst[c_] = sum(yst[p_] for p_ in parts)
    mus = np.column_stack([g[f"{s}_mu"].to_numpy(float) for s in ST]); mus5 = mus.copy(); mus5[:, ST.index("FG3M")] *= g["f3"].to_numpy(float)
    out = {}
    for tag, mcol, scol, mm in (("inc", "inc_mu", "inc_sigma", mus), ("p4r", "p4r_mu", "p4r_sigma", mus), ("p5c", "p4r_mu", "p4r_sigma", mus5)):
        loc, sc, bn = H.b1_params(g[mcol].to_numpy(float), g[scol].to_numpy(float))
        M = R.b1_draw(loc, sc, H.B1_Q[bn], PS.ndtr(Z), dur)
        for s, v in H.stat_block(M, mm, g["anchor"].to_numpy(float), yst).items():
            out[f"{s}_{tag}"] = np.where(pl, v, np.nan)
    return out


def decide(pop, out, p4r_decision):
    P = pd.DataFrame([r for r in PS.jl(P4R_DIR / "predictions_players.jsonl" if out == OUT else out / "p4r_players.jsonl") if r["game_id"] in set(pop)])
    C = pd.DataFrame([r for r in PS.jl(out / "capture_players.jsonl") if r["game_id"] in set(pop)])
    O = pd.DataFrame([r for r in PS.jl(out / "outcomes_players.jsonl") if r["game_id"] in set(pop)])
    d = P.merge(C, on=["game_id", "team_id", "player_id"], how="inner").merge(O, on=["game_id", "team_id", "player_id"], how="inner")
    d = d[d.played & np.isfinite(d.anchor) & (d.anchor > 0)].reset_index(drop=True)
    parts = [g.reset_index(drop=True).assign(**score_game(gid, g.reset_index(drop=True))) for gid, g in d.groupby("game_id", sort=True)]
    e = pd.concat(parts, ignore_index=True)
    u, inv = np.unique(e.game_id.to_numpy(), return_inverse=True)
    idx = np.random.default_rng(20261203).integers(0, len(u), (1000, len(u)))

    def boot(mask, x):
        ok = mask & np.isfinite(x); s_, n_ = np.bincount(inv[ok], x[ok], len(u)), np.bincount(inv[ok], None, len(u))
        b = s_[idx].sum(1) / np.maximum(n_[idx].sum(1), 1)
        return {"d": float(x[ok].mean()) if ok.any() else None, "lo": float(np.quantile(b, .025)), "hi": float(np.quantile(b, .975)),
                "p_ge0": float((b >= 0).mean()), "n": int(ok.sum())}
    pops = {"overall": np.ones(len(e), bool), **{f"tier={t}": (e.role_tier == t).to_numpy() for t in TIERS},
            "cold=COLD_NO_HISTORY": (e.cold_start_class == "COLD_NO_HISTORY").to_numpy()}
    lv = {s: float(np.nanmean(e[f"{s}_p5c"])) for s in STATS12}
    M = {k: {"P4R5C_vs_INC": {s: boot(m, (e[f"{s}_p5c"] - e[f"{s}_inc"]).to_numpy(float)) for s in STATS12},
             "P4R5C_vs_P4R_FG3M": boot(m, (e["FG3M_p5c"] - e["FG3M_p4r"]).to_numpy(float))} for k, m in pops.items()}
    prot = [k for k in pops if k != "overall"]
    g3 = M["overall"]["P4R5C_vs_P4R_FG3M"]
    gate = {"p4r_minutes_shadow": p4r_decision,
            "fg3m_component_ub_lt0": g3["hi"] < 0, "fg3m_component_p_x2": min(1.0, 2 * g3["p_ge0"]),
            "fg3m_component_protected_points": all((M[k]["P4R5C_vs_P4R_FG3M"]["d"] is None) or M[k]["P4R5C_vs_P4R_FG3M"]["d"] <= 0.005 * lv["FG3M"] for k in prot),
            "stats12_overall_ub_le_0.005_level": all(M["overall"]["P4R5C_vs_INC"][s]["hi"] <= 0.005 * lv[s] for s in STATS12),
            "stats12_protected_points_le_0.005_level": all((M[k]["P4R5C_vs_INC"][s]["d"] is None) or M[k]["P4R5C_vs_INC"][s]["d"] <= 0.005 * lv[s]
                                                          for k in prot for s in STATS12)}
    conf = bool(p4r_decision == "CONFIRMED" and gate["fg3m_component_ub_lt0"] and gate["fg3m_component_p_x2"] <= 0.05
                and gate["fg3m_component_protected_points"] and gate["stats12_overall_ub_le_0.005_level"] and gate["stats12_protected_points_le_0.005_level"])
    dec = {"decided_at": PS.now().isoformat(), "challenger_id": CHALLENGER_ID, "population_games": len(pop), "scored_played_rows": int(len(e)),
           "levels_P4R5C": lv, "gate": gate, "metrics": M, "decision": "CONFIRMED" if conf else "REJECTED",
           "rule": "P4R minutes shadow CONFIRMED AND FG3M (P4R5C-P4R) UB<0, one-sided bootstrap p x2 <= 0.05, protected FG3M points <= 0.005 level "
                   "AND 12-stat (P4R5C-INC) overall UB <= 0.005 level and protected points <= 0.005 level"}
    (out / "decision.json").write_text(json.dumps(dec, indent=1, default=str)); print(json.dumps({k: dec[k] for k in ("decision", "gate", "scored_played_rows")}, default=str), flush=True)


# ============================================================================ checks
def selftest(day):
    d = PS.snapshot_rows(day); fp = json.load(open(OUT / "frozen_params.json"))
    c = PS.con(PS.current_sv())
    try:
        S27 = shots_2027(c); B27 = box_2027(c)
    finally:
        c.close()
    prev = prev_2026(); res = []
    for gid, g in d.groupby("game_id"):
        f3, a, m = factors(g, g.prediction_as_of.iloc[0], g.tip.iloc[0], S27, prev, fp["L_THREE_2026"]); res.append(pd.DataFrame({"f3": f3, "a": a}))
    r = pd.concat(res, ignore_index=True)
    j = S27.merge(B27, on=["game_id", "player_id"], suffixes=("", "_b"))
    rep = {"day": day, "players": len(r), "share_adjusted": float((r.f3 != 1).mean()), "f3_mean": float(r.f3.mean()), "f3_sd": float(r.f3.std()),
           "f3_q05_q95": [float(r.f3.quantile(.05)), float(r.f3.quantile(.95))], "share_a_ge10": float((r.a >= 10).mean()),
           "shots_2027_player_games": int(len(S27)), "shot_vs_box_3pa_exact": float((j.a3 == j.three_pa_b).mean()) if len(j) else None,
           "shot_vs_box_3pm_exact": float((j.m3 == j.three_pm_b).mean()) if len(j) else None,
           "F2026_reference": WU5["F2026_factor_summary"]["f5c_f3"]}
    (OUT / "selftest.json").write_text(json.dumps(rep, indent=1)); print(json.dumps(rep))


def replay(day):
    """implementation exercise on the P4R replay of DAY (pre-T0, never part of the population)."""
    rd = P4R_DIR / f"replay_{day}"; out = OUT / f"replay_{day}"; out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.json*"):
        f.unlink()
    d = PS.snapshot_rows(day)
    G = [{"game_id": g, "scheduled_tip_utc": x.tip.iloc[0].isoformat(), "production_snapshot_id": x.snapshot_id.iloc[0],
          "production_run_id": x.run_id.iloc[0], "production_prediction_as_of": x.prediction_as_of.iloc[0].isoformat()} for g, x in d.groupby("game_id")]
    (out / "p4r_players.jsonl").write_text((rd / "predictions_players.jsonl").read_text())
    capture(only=G, out=out); settle(out=out)
    pop = sorted({r["game_id"] for r in PS.jl(out / "outcomes_games.jsonl")})
    decide(pop, out, "REPLAY_NOT_A_DECISION")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    cmd = sys.argv[1]
    if cmd == "freeze":
        freeze()
    elif cmd == "backfill":
        acquire(backfill=True)
    elif cmd == "selftest":
        selftest(sys.argv[2])
    elif cmd == "replay":
        replay(sys.argv[2])
    elif cmd == "run":
        today = str(PS.now().date())
        if PS.now().hour >= 12 and not any(r.get("mode") == "daily" and r["at"][:10] == today for r in PS.jl(OUT / "acq_runs.jsonl")):
            acquire(backfill=False)                # once per UTC day, first run after 12:00 UTC (after the morning sync)
        n = capture(); m = settle(); print(f"{PS.now().isoformat()} captured {n} games, settled {m}", flush=True)
        audit()
