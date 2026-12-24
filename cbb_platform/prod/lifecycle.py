"""THE daily production lifecycle (America/New_York): line-independent forecast snapshots + morning settlement/refit.

    PYTHONPATH=. .venv/bin/python -m cbb_platform.prod.lifecycle morning-stage --stage prep|walkforward|forecast|exports|health
    PYTHONPATH=. .venv/bin/python -m cbb_platform.prod.lifecycle morning-recover [--date D]                  08:00 ET
    PYTHONPATH=. .venv/bin/python -m cbb_platform.prod.lifecycle refresh  --window HH:MM  10:00 / 13:00 / 16:00 / 18:00 ET
    PYTHONPATH=. .venv/bin/python -m cbb_platform.prod.lifecycle forecast [--window INITIAL]   (one snapshot now)
    PYTHONPATH=. .venv/bin/python -m cbb_platform.prod.lifecycle schedule                  (the fixed schedule, JSON)

07:00 ET  the morning chain of D (prod.morning_stages; one systemd oneshot + cgroup PER STAGE, in this order, each a
    fresh process that exits before the next starts -- 2026-11-13 a single morning process was OOM-killed in step 4
    after step 3 had promoted the day's model):
    1. PREP: shadow tick (prod.shadow_tick): CBBD sync of the prior night's final games + settlement of prior
       predictions; CBB_Grades for D-1 (prod.exports; only valid pre-tip priced receipts are graded)
    2. WALK_FORWARD: the authorized daily walk-forward update (walk_forward below -> walkforward.daily.morning:
       eligibility -> training rows -> refit -> existing hard gates -> atomic promotion, else the last-known-good
       version stays ACTIVE)
    3. INITIAL_FORECAST: the INITIAL forecast snapshot of D's full eligible slate (below)
    4. EXPORTS: the D exports (Distributions always; Boards when priced receipts exist)
    5. HEALTH: the stage receipts aggregated into the daily health record
08:00 ET  morning recovery (prod.morning_stages.recover): resumes the first incomplete stage of the durable state
    machine <ops_root>/morning/<D>/progress.json (never refits once D's version was promoted)
10:00 / 13:00 / 16:00 / 18:00 ET  refresh(window): RotoWire availability refresh -> re-forecast ONLY the games whose
    availability changed (cutoff not yet passed) -> new immutable snapshot -> D exports regenerated. Without
    ROTOWIRE_API_KEY the refresh is recorded as BLOCKED_NO_KEY and no forecast changes (nothing new is knowable).

MODEL FORECAST vs BETTING OPPORTUNITY (directive §10): a forecast snapshot needs no sportsbook quote. It runs the
existing scorer (prod.run.daily, unchanged, on the ACTIVE model) with NO quotes and buys nothing; the official priced
prediction of each game remains the shadow tick's single pre-cutoff (TIP_MINUS_1H) run, which collects quotes.

Evidence (immutable, never overwritten; a later snapshot never rewrites an earlier one):
    <ops_root>/forecasts/<D>/<snapshot_id>/snapshot.json         window, times, model version, state, games (+cutoffs)
    <ops_root>/forecasts/<D>/<snapshot_id>/pmfs.parquet          complete PMFs (prod.pmf_evidence, directive §13)
    <ops_root>/forecasts/<D>/<snapshot_id>/forecast_players.parquet   expected minutes, P(play), availability per player
    <ops_root>/forecasts/index.jsonl                              one line per snapshot
Only games whose production cutoff is still in the future are forecast: a refresh after a game's cutoff can never
change that game's official forecast, and nothing later is ever backfilled into an earlier snapshot.

Nothing here fits outside the authorized walk-forward step, recalibrates, or changes minutes / PMF / pricing /
dependence / thresholds. No WizardOfOdds publication, no wagering (PC.WAGERING_ENABLED stays False).
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from cbb_platform.prod import (config as PC, engine as ENG, history_extract as HX, loader as LD, ops_store as OS, pmf_evidence as PE,
                               run as RN, shadow_tick as SH, state as ST)

LIFECYCLE_VERSION = "cbb-prod-daily-lifecycle-1.0.0"
TZ = "America/New_York"
# The morning chain starts AFTER the 06:00 ET training cutoff (walkforward.config.refit_cutoff): by then the as-of state
# the fit trains on is frozen (no later sync can change it), so the chain's FEATURE_WARMUP stage prepares exactly that
# state. Measured 2026-11-16..18: D-1 finals reach the state 01:53-04:23 ET; NBA daily holds the shared heavy lock
# ~04:37-05:28 ET; the post-final pregame-feature backlog is 35-49 min. The old 01:30 ET warmup ran BEFORE the late
# finals, so the 07:00 walk-forward deferred on the backlog and INITIAL ran on the D-2 model (11-17, 11-18).
MORNING_TIME_ET = "06:10"
FEATURES_WARMUP_TIME_ET = None        # no standalone timer: the warmup is morning stage 2/6 (FEATURE_WARMUP)
ROTOWIRE_REFRESH_TIMES_ET = ("10:00", "13:00", "16:00", "18:00")       # exactly four; no other fixed refresh time
ROTOWIRE_LIGHT_POLL_TIMES_ET = ("08:30",)   # acquisition ONLY (no forecast / fit / simulation / PMF); writer lock for health only
SCHEDULE_ET = ((MORNING_TIME_ET, "MORNING"),) + tuple((t, "ROTOWIRE_REFRESH") for t in ROTOWIRE_REFRESH_TIMES_ET)
INITIAL = "INITIAL"
# ---- shared cross-model heavy-job lock (operational only; nothing here reaches a forecast). Only the walk-forward step
# takes it. Not acquired within the wait -> DEFERRED_SHARED_LOCK: the last-known-good ACTIVE model stays, the rest of
# the morning still runs (the day is never left without forecasts), and the REFIT_RETRY_TIME_ET (08:00 ET) morning
# recovery (prod.morning_stages.recover) retries it once; a retry that promotes re-forecasts as window REFIT_RETRY.
REFIT_RETRY = "REFIT_RETRY"
REFIT_RETRY_TIME_ET = "08:00"
DEFERRED_SHARED_LOCK = "DEFERRED_SHARED_LOCK"
# 07:00 feature catch-up bound (2026-11-11: an unbounded catch-up of ~190 newly eligible games ran the morning into its
# 2 h systemd timeout and SIGTERM, so no 07:00 forecast was made). The morning first fills the pregame feature cache
# with the warmup's own builder inside this budget; an unfinished backlog DEFERS the refit (ACTIVE kept, the day is
# forecast with it) and the 08:00 retry / next warmup continue from the persisted cache. Fits and gates are unchanged.
DEFERRED_FEATURE_BACKLOG = "DEFERRED_FEATURE_BACKLOG"
RETRYABLE_DEFERRALS = (DEFERRED_SHARED_LOCK, DEFERRED_FEATURE_BACKLOG)
# The state the refit trains on is the latest version as-of the training cutoff (point in time). When no sync confirmed
# it within PC.MAX_STATE_AGE_AT_REFIT_CUTOFF_MINUTES before that cutoff, the refit is refused rather than trained on a
# stale state; no later refresh can legally change the as-of state, so this deferral is not retried at 08:00.
DEFERRED_STATE_REFRESH_FAILED = "DEFERRED_STATE_REFRESH_FAILED"
MORNING_FEATURE_BUDGET_ENV = "CBB_MORNING_FEATURE_BUDGET_MIN"
MORNING_FEATURE_BUDGET_MIN = 30.0     # worst case 07:00 total ~80 min (tick + 30 + refit ~35 + forecast)
HEAVY_LOCK_ENV, HEAVY_WAIT_ENV, MIN_MEM_ENV = "CBB_HEAVY_LOCK", "CBB_HEAVY_LOCK_WAIT_SEC", "CBB_MIN_MEMAVAILABLE_MB"
WF_KEYS = ("DAILY_REFIT_STATUS", "DAILY_MODEL_PROMOTION", "ACTIVE_MODEL_VERSION", "CANDIDATE_MODEL_VERSION", "note", "reason",
           "run_id")
ROTOWIRE_KEY_ENV = "ROTOWIRE_API_KEY"
PLAYER_COLS = ["game_id", "team_id", "player_id", "min_mu", "min_sigma", "p_play", "availability_status",
               "availability_received_at", "player_suppression", "cold_start_class", "role_diagnostic"]


@dataclass
class Life:
    ops_root: Path = PC.OPS_ROOT
    prod_root: Path = PC.PROD_ROOT
    history_db: Path | None = None
    model_root: Path | None = None           # walk-forward store root (ACTIVE model); None -> walkforward.config default
    export_root: Path | None = None
    clock: object = None
    sims: int = PC.SIMS
    artifact_paths: dict | None = None
    rotowire_enabled: bool | None = None     # None -> enabled iff ROTOWIRE_API_KEY is set and the smoke PASSED
    rotowire_web_client: object = None       # injectable prod.rotowire_web_acquire.WebClient (tests); None -> env session

    def now(self) -> pd.Timestamp:
        return SH._utc(self.clock()) if self.clock else pd.Timestamp.now(tz="UTC")

    @property
    def state_root(self) -> Path: return Path(self.prod_root) / "state"
    @property
    def runs(self) -> Path: return Path(self.prod_root) / "runs"
    @property
    def exports(self) -> Path:
        return Path(self.export_root or os.environ.get("CBB_EXPORT_ROOT") or Path(self.prod_root) / "exports")
    def forecasts(self, *p) -> Path: return Path(self.ops_root).joinpath("forecasts", *p)


def schedule_spec() -> dict:
    """The fixed daily schedule the Droplet units implement (deploy/droplet/systemd/cbb-lifecycle-*)."""
    return {"timezone": TZ, "morning_recovery": {"at": REFIT_RETRY_TIME_ET, "steps": [
        "evaluate the durable morning state machine (ops/morning/<D>/progress.json); complete -> ALREADY_COMPLETE",
        "else resume the first incomplete stage (the same chain; PASS stages are skipped; never a refit after a promotion)"]},
        "morning": {"at": MORNING_TIME_ET, "stage_units": ["cbb-originator-morning-prep", "cbb-originator-morning-warmup",
                    "cbb-originator-walkforward",
                    "cbb-originator-morning-forecast", "cbb-originator-morning-exports", "cbb-originator-morning-health"],
                    "steps": [
        "prior-day settlement (shadow tick: CBBD sync of final games, settlement)", "prior-day Grades export",
        "pregame feature warmup over the frozen training-cutoff state (FEATURE_WARMUP)",
        "daily walk-forward update (existing gates; last-known-good retained on failure)",
        "INITIAL forecast snapshot ONLY on a same-day model decision (a retryable walk-forward deferral holds INITIAL "
        "for the 08:00 recovery instead of forecasting on the D-2 model)",
        "Distributions export", "Boards export (forecast universe; market consensus when quotes exist)"]},
        "rotowire_refresh": {"at": list(ROTOWIRE_REFRESH_TIMES_ET), "steps": [
            "RotoWire availability refresh (BLOCKED_NO_KEY without ROTOWIRE_API_KEY)",
            "re-forecast only games with an availability change and a future cutoff", "PMFs persisted",
            "Boards / Distributions regenerated"]},
        "features_warmup": {"at": [], "stage_of": "morning", "steps": [
            "morning stage FEATURE_WARMUP, after PREP (D-1 sync, settlement, reconciliation, Grades) and after the "
            "training cutoff: pre-build the immutable per-game pregame feature cache over the frozen as-of state the "
            "walk-forward then fits (same code path)",
            "shared heavy lock, hard time budget; no refit / promotion / forecast / simulation / PMF; no writer lock"]},
        "rotowire_light_poll": {"at": list(ROTOWIRE_LIGHT_POLL_TIMES_ET), "steps": [
            "RotoWire WEB acquisition only (snapshot + injury news into the event store; narrows the overnight news gap)",
            "no forecast, no refit, no simulation, no PMF; CBB writer lock only, never the shared heavy lock"]},
        "official_prediction": "per game, the shadow tick's single run inside [cutoff - SCORE_LEAD_MINUTES, cutoff) "
                               f"(cutoff {PC.VALIDATED_PREDICTION_CUTOFF}); a refresh after the cutoff never changes it",
        "other_fixed_rotowire_refresh_times": []}


def window_label(window: str) -> str:
    if window == INITIAL:
        return "INITIAL_0700"
    if window == REFIT_RETRY:
        return "REFIT_RETRY_" + REFIT_RETRY_TIME_ET.replace(":", "")
    if window not in ROTOWIRE_REFRESH_TIMES_ET:
        raise ValueError(f"refresh window {window!r} is not one of {ROTOWIRE_REFRESH_TIMES_ET}")
    return "ROTOWIRE_" + window.replace(":", "")


def et_date(t) -> date:
    return SH._utc(t).tz_convert(TZ).date()


# ============================================================================ the slate of one ET date
def slate(st: dict, day: date, now: pd.Timestamp) -> pd.DataFrame:
    """Eligible D-I games of ET date `day` that have no result and whose production cutoff is still in the future."""
    sch = SH.schedule(st)
    d = pd.to_datetime(sch["game_date_et"]).dt.date
    g = sch[(d == day) & (sch["game_universe"] == "DI_VS_DI") & ~sch["not_played"] & sch["home_points"].isna()
            & (sch["cutoff"] > now)]
    return g.sort_values(["cutoff", "canonical_game_id"]).reset_index(drop=True)


def quote_slate(st: dict, day: date, now: pd.Timestamp) -> pd.DataFrame:
    """Game-line capture slate (Release B): the slate() games, kept until their TIP rather than their prediction cutoff.
    Captures between cutoff and tip are live, pregame close evidence only (CLV); the frozen evaluation still prices
    strictly at the quote state as of the cutoff (game_exports.freeze -> game_quotes.as_of)."""
    sch = SH.schedule(st)
    d = pd.to_datetime(sch["game_date_et"]).dt.date
    g = sch[(d == day) & (sch["game_universe"] == "DI_VS_DI") & ~sch["not_played"] & sch["home_points"].isna()
            & (sch["scheduled_tip_utc"] > now)]
    return g.sort_values(["scheduled_tip_utc", "canonical_game_id"]).reset_index(drop=True)


def snapshots(life: Life, day: date | None = None) -> list[dict]:
    rows = OS.read_jsonl(life.forecasts("index.jsonl"))
    return [r for r in rows if day is None or r.get("slate_date") == day.isoformat()]


def _model(life: Life, now: pd.Timestamp):
    """The ACTIVE walk-forward version (its training cutoff <= now), else the frozen opening artifacts. Hash-verified."""
    from cbb_platform.prod import model_source as MS
    from cbb_platform.walkforward import config as WC
    return MS.scoring_model(now, Path(life.model_root or WC.STORE_ROOT), life.artifact_paths)


# ============================================================================ RotoWire availability refresh
INITIAL_AVAILABILITY_ENV = "CBB_INITIAL_AVAILABILITY"     # ON (default) | OFF: INITIAL / REFIT_RETRY consume availability


def rotowire_state(life: Life) -> str:
    """ROTOWIRE_SOURCE (prod/config.rotowire_source) selects the acquisition source; unset keeps the legacy rule.
    WEB is ENABLED only with a configured subscriber session AND a PASS live-acceptance marker."""
    if life.rotowire_enabled is not None:
        return "ENABLED" if life.rotowire_enabled else "DISABLED"
    src = PC.rotowire_source()
    if src == "DISABLED":
        return "DISABLED"
    if src == "WEB":
        if not os.environ.get(PC.ROTOWIRE_WEB_COOKIE_ENV):
            return "BLOCKED_NO_WEB_SESSION"
        from cbb_platform.prod import rotowire_web_acquire as RWW
        acc = OS.read_json(Path(life.ops_root) / "markers" / RWW.ACCEPTANCE_MARKER, {}) or {}
        return "ENABLED" if acc.get("status") == "PASS" else "DISABLED_WEB_ACCEPTANCE_NOT_PASSED"
    if not os.environ.get(ROTOWIRE_KEY_ENV):
        return "BLOCKED_NO_KEY"
    smoke = OS.read_json(Path(life.ops_root) / "markers" / "ROTOWIRE_SMOKE.json", {})
    return "ENABLED" if smoke.get("status") == "PASS" else "DISABLED_SMOKE_NOT_PASSED"


def availability_changes(life: Life, games: pd.DataFrame, now: pd.Timestamp) -> tuple[list, dict]:
    """Games whose point-in-time availability (RotoWire event store, knowable < now) differs from the status their
    latest snapshot priced with. Returns (affected game ids, per-game changed players)."""
    from cbb_platform.prod import rotowire_feed as RW
    ev = RW.EventStore(PC.ROTOWIRE_ROOT).frame()
    sg = games.rename(columns={"scheduled_tip_utc": "start_time"}) if "start_time" not in games else games
    if "feature_cutoff" not in sg:                 # the slate's validated production cutoff IS the feature cutoff
        sg = sg.assign(feature_cutoff=sg["cutoff"])  # (run.daily: feature_cutoff != prediction cutoff -> FUTURE_LEAKAGE)
    av, _ = RW.availability_frame(ev, sg, now)
    cur = {(r.game_id, r.player_id): r.status for r in av.itertuples(index=False)} if len(av) else {}
    affected, changed = [], {}
    for gid in games["canonical_game_id"]:
        prev = latest_players(life, gid)
        before = {} if prev is None else {(gid, p): s for p, s in zip(prev["player_id"], prev["availability_status"])}
        keys = {k for k in set(cur) | set(before) if k[0] == gid}
        diff = sorted(k[1] for k in keys if (cur.get(k) or None) != (before.get(k) if isinstance(before.get(k), str) else None))
        if diff:
            affected.append(gid)
            changed[gid] = diff
    return affected, changed


# ============================================================================ refresh catch-up (INC-20261206)
# A refresh forecasts (1) every eligible pre-cutoff game WITHOUT an actually saved forecast -- no indexed FORECAST snapshot
# whose saved files hold the game (a missed / failed / partial morning, a TBD tip that became EXACT, a universe
# reclassification) -- and then (2) the already-forecast games whose availability changed; each list nearest cutoff first.
# The work runs in passes of at most CBB_REFRESH_BATCH_GAMES games; every pass is its own snapshot (PMFs -> players ->
# snapshot.json -> index LAST), so a watchdog abort or OOM loses only the pass in flight. A further pass takes only as many
# games as its conservative cost estimate still fits in CBB_REFRESH_FORECAST_BUDGET_SEC (the Phase B watchdog is 1800 s
# and the exports + health follow the forecasts). Measured production pass cost 2026-11-25..12-06 (55 snapshots):
# 234 s + 15.9 s/game; the estimate is 300 s + 18 s/game, scaled up when a pass of this refresh ran slower than estimated.
REFRESH_BATCH_ENV, REFRESH_BATCH_GAMES = "CBB_REFRESH_BATCH_GAMES", 24
REFRESH_BUDGET_ENV, REFRESH_BUDGET_SEC = "CBB_REFRESH_FORECAST_BUDGET_SEC", 1200.0
PASS_FIXED_SEC, PASS_PER_GAME_SEC = 300.0, 18.0


def _env_num(name: str, default: float) -> float:
    v = os.environ.get(name)
    try:
        return float(v) if v not in (None, "") else float(default)
    except ValueError:
        return float(default)


def saved_forecast_games(life: Life, day: date) -> set:
    """Games of ET slate `day` with an actually saved forecast: an indexed FORECAST snapshot that requested the game AND
    whose saved player PMFs (pmfs.parquet) -- and, with the game layer on (CBB_GAME_MODEL=SHADOW), whose saved game
    PMFs (game_pmfs.parquet) -- contain it. A partial snapshot never reaches the index; a requested game missing from
    the saved files (not scored, game-layer failure) is not saved."""
    from cbb_platform.game import forecast as GF
    need_game = GF.mode() == "SHADOW"
    out: set = set()
    for s in snapshots(life, day):
        if s.get("status") != "FORECAST" or not s.get("snapshot_id"):
            continue
        sdir = life.forecasts(day.isoformat(), s["snapshot_id"])
        try:
            have = set(pd.read_parquet(sdir / PE.FILE, columns=["game_id"])["game_id"])
            if need_game:
                have &= set(pd.read_parquet(sdir / GF.FILE, columns=["game_id"])["game_id"])
        except (OSError, ValueError, KeyError):
            continue
        out |= have & set(s.get("games") or [])
    return out


def missing_forecasts(life: Life, games: pd.DataFrame, day: date) -> list:
    """Slate games (already ordered by cutoff, game id) without an actually saved forecast, nearest cutoff first."""
    saved = saved_forecast_games(life, day)
    return [g for g in games["canonical_game_id"] if g not in saved]


def refresh_plan(life: Life, now: pd.Timestamp) -> dict:
    """The refresh work queue at `now`: games missing a saved forecast, then saved games whose availability changed;
    each nearest cutoff first. Without an enabled availability source only the missing games are queued."""
    day = et_date(now)
    st = ST.current(life.state_root)
    if st is None:
        return {"queue": [], "missing": [], "reforecast": [], "changed": {}, "rotowire": None, "cutoffs": {}}
    games = slate(st, day, now)
    miss = missing_forecasts(life, games, day)
    rw = rotowire_state(life)
    changed: dict = {}
    if rw == "ENABLED" and len(games):
        affected, changed = availability_changes(life, games, now)
        redo = [g for g in games["canonical_game_id"] if g in set(affected) and g not in set(miss)]
    else:
        redo = []
    return {"queue": miss + redo, "missing": miss, "reforecast": redo, "changed": changed, "rotowire": rw,
            "cutoffs": {g: c.isoformat() for g, c in zip(games["canonical_game_id"], games["cutoff"])}}


def pass_estimate_sec(n: int) -> float:
    return PASS_FIXED_SEC + PASS_PER_GAME_SEC * n


def refresh_forecasts(life: Life, window: str, clock=time.monotonic) -> dict:
    """The refresh forecast: refresh_plan() worked off in bounded, individually saved passes (see the section note)."""
    import gc
    batch = max(1, int(_env_num(REFRESH_BATCH_ENV, REFRESH_BATCH_GAMES)))
    budget = _env_num(REFRESH_BUDGET_ENV, REFRESH_BUDGET_SEC)
    plan = refresh_plan(life, life.now())
    queue = list(plan["queue"])
    info = {"missing_saved": len(plan["missing"]), "reforecast_changed": len(plan["reforecast"]), "batch_games": batch,
            "budget_sec": budget, "missing_ids": plan["missing"]}
    t0, passes, durs = clock(), [], []
    if not queue:
        passes.append(forecast(life, window, planned=[], plan_info={**info, "pass": 1, "changed": {}}))
    slow = 1.0                                             # observed / estimated cost of the passes run so far (>= 1)
    while queue:
        take = queue[:batch]
        if passes:                                         # a further pass: as many games as still fit the budget
            n = int(((budget - (clock() - t0)) / slow - PASS_FIXED_SEC) // PASS_PER_GAME_SEC)
            if n < 1:
                break
            take = queue[:min(batch, n)]
        ts = clock()
        rec = forecast(life, window, planned=take,
                       plan_info={**info, "pass": len(passes) + 1, "queued_after": len(queue) - len(take),
                                  "changed": {g: plan["changed"][g] for g in take if g in plan["changed"]}})
        durs.append(clock() - ts)
        slow = max(slow, durs[-1] / pass_estimate_sec(len(take)))
        passes.append(rec)
        queue = queue[len(take):]
        gc.collect()
        if rec.get("status") not in ("FORECAST", "NO_FORECAST_DUE"):
            break                                          # BLOCKED: later passes would block the same way
    return {"passes": passes, "deferred": queue, "plan": {**info, "missing_ids": plan["missing"]},
            "pass_sec": [round(d, 1) for d in durs], "elapsed_sec": round(clock() - t0, 1)}


def _merge_game_forecast(gfs: list) -> dict:
    """The passes' game_forecast sections as one (health reads status / games_due / game_pmfs / failed)."""
    if len(gfs) <= 1:
        return gfs[0] if gfs else {}
    st = [g.get("status") for g in gfs]
    worst = next((x for x in ("FAILED", "PARTIAL") if x in st), None) or next((x for x in st if x != "COMPLETE"), st[-1])
    out = {**gfs[-1], "status": worst, "passes": gfs}
    # Each pass can supply different games to the same board. A later
    # fresh pass must not hide a stale or unverifiable earlier prediction.
    flags = [(g.get("ratings_fresh") or {}).get("TEAM_RATINGS_FRESH")
             for g in gfs if g.get("game_pmfs")]
    if flags:
        combined = False if False in flags else True if all(f is True for f in flags) else None
        # Keep individual counters on their own receipts for mixed states.
        if any(f is not combined for f in flags):
            out["ratings_fresh"] = {"TEAM_RATINGS_FRESH": combined, "per_pass": flags}
        else:
            out["ratings_fresh"] = {**(out.get("ratings_fresh") or {}), "TEAM_RATINGS_FRESH": combined}
    for k in ("games_due", "game_pmfs", "failed"):
        out[k] = int(sum(int(g.get(k) or 0) for g in gfs))
    return out


def merge_passes(rr: dict) -> dict:
    """One refresh-level forecast record from the passes (health / publication summary; each pass keeps its snapshot)."""
    ps = rr["passes"]
    fc = [p for p in ps if p.get("status") == "FORECAST"]
    first = (fc or ps)[0]
    out = {k: first.get(k) for k in ("window", "slate_date", "executed_at", "model_version", "engine_id", "rotowire_refresh",
                                     "note", "availability_source")}
    out["status"] = "FORECAST" if fc else first.get("status")
    out["snapshot_id"] = fc[-1]["snapshot_id"] if fc else first.get("snapshot_id")
    out["snapshot_ids"] = [p.get("snapshot_id") for p in ps]
    out["games"] = [g for p in ps for g in (p.get("games") or [])]
    for k in ("games_forecast", "players_forecast", "stat_predictions", "pmfs_persisted"):
        out[k] = int(sum(int(p.get(k) or 0) for p in fc))
    out["games_not_scored"] = {g: r for p in fc for g, r in (p.get("games_not_scored") or {}).items()}
    out["availability_changes"] = {g: c for p in ps for g, c in (p.get("availability_changes") or {}).items()}
    out["game_forecast"] = _merge_game_forecast([p.get("game_forecast") or {} for p in fc])
    out["catchup"] = {**rr["plan"], "passes": len(ps), "pass_sec": rr["pass_sec"], "deferred": rr["deferred"],
                      "elapsed_sec": rr["elapsed_sec"]}
    if first.get("reason"):
        out["reason"] = first["reason"]
    return out


def latest_players(life: Life, gid: str) -> pd.DataFrame | None:
    for s in reversed(snapshots(life)):
        if gid in s.get("games", []):
            p = life.forecasts(s["slate_date"], s["snapshot_id"], "forecast_players.parquet")
            if p.exists():
                d = pd.read_parquet(p)
                return d[d["game_id"] == gid]
    return None


# ============================================================================ one forecast snapshot
def forecast(life: Life, window: str = INITIAL, now=None, game_ids=None, planned=None, plan_info=None) -> dict:
    """planned: a refresh pass's games (refresh_forecasts); None keeps the window's own selection."""
    now = SH._utc(now) if now is not None else life.now()
    day = et_date(now)
    sid = "F" + now.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    rec = {"snapshot_id": sid, "version": LIFECYCLE_VERSION, "window": window_label(window), "slate_date": day.isoformat(),
           "scheduled_time_et": {INITIAL: MORNING_TIME_ET, REFIT_RETRY: REFIT_RETRY_TIME_ET}.get(window, window), "executed_at": now.isoformat(),
           "wagering_enabled": PC.WAGERING_ENABLED, "quotes_used": 0, "paid_requests": 0}
    try:
        LD.verify(life.artifact_paths)
    except LD.ArtifactIntegrityError as e:
        return {**rec, "status": "BLOCKED", "reason": e.reason}
    st = ST.current(life.state_root)
    if st is None:
        return {**rec, "status": "BLOCKED", "reason": "LIVE_DATA_FEED_UNAVAILABLE (no promoted 2026-27 state)"}
    games = slate(st, day, now)
    if game_ids is not None:
        games = games[games["canonical_game_id"].isin(set(game_ids))]
    if window in (INITIAL, REFIT_RETRY):                       # a REFIT_RETRY re-forecasts every pre-cutoff game
        # Stage 05 closure: INITIAL / REFIT_RETRY are production forecasts (PMFs, Distributions, Boards), so they consume the
        # point-in-time availability already knowable (light polls, prior-day news) under the same enablement rule as the
        # refresh windows; they never acquire. CBB_INITIAL_AVAILABILITY=OFF restores the news-free INITIAL (fallback).
        rec["availability_source"] = (rotowire_state(life) if (os.environ.get(INITIAL_AVAILABILITY_ENV) or "ON").upper() != "OFF"
                                      else "DISABLED_BY_" + INITIAL_AVAILABILITY_ENV)
    else:
        rw = rotowire_state(life)
        rec["rotowire_refresh"] = rec["availability_source"] = rw
        if planned is not None:                            # a bounded refresh pass (missing saved forecasts first)
            rec["catchup"] = {k: v for k, v in (plan_info or {}).items() if k != "changed"}
            rec["availability_changes"] = (plan_info or {}).get("changed", {})
            games = games[games["canonical_game_id"].isin(set(planned))]
        elif rw != "ENABLED":
            games = games.iloc[0:0]
            rec["note"] = "no availability source refreshed: no forecast changed (prior snapshots stand)"
        else:
            affected, changed = availability_changes(life, games, now)
            rec["availability_changes"] = changed
            games = games[games["canonical_game_id"].isin(affected)]
    rec["games"] = games["canonical_game_id"].tolist()
    rec["cutoffs"] = {g: c.isoformat() for g, c in zip(games["canonical_game_id"], games["cutoff"])}
    rec["scheduled_tips"] = {g: t.isoformat() for g, t in zip(games["canonical_game_id"], games["scheduled_tip_utc"])}
    sdir = life.forecasts(day.isoformat(), sid)
    if not len(games):
        rec.update(status="NO_FORECAST_DUE", forecasts=0, pmfs_persisted=0)
        OS.write_once(sdir / "snapshot.json", rec)
        OS.append_jsonl(life.forecasts("index.jsonl"), [_index(rec)])
        return rec
    if life.history_db is None:
        life.history_db = HX.resolve()
    model = _model(life, now)
    ident = model.identity
    s = RN.daily(now, quotes_paths=[], state_root=life.state_root, history_db=life.history_db,
                 ledger_path=sdir / "forecast_ledger.jsonl", run_root=life.runs, horizon_hours=PC.ODDS_PROP_WINDOW_HOURS,
                 sims=life.sims, game_ids=rec["games"], sync_log=Path(life.prod_root) / "sync" / "sync_log.jsonl",
                 odds_cache_root=Path(life.prod_root) / "cache" / "raw", odds_collections=None,
                 odds_ledger=Path(life.prod_root) / "cache" / "odds_production_requests.jsonl",
                 odds_record=Path(life.prod_root) / "odds" / "integration_validation.json",
                 side_monitor_path=sdir / "side_monitor.jsonl", model=model,
                 rotowire_root=PC.ROTOWIRE_ROOT if rec.get("availability_source") == "ENABLED" else None)
    run_dir = Path(s.get("run_dir") or life.runs / s["run_id"])
    eng = (s.get("model_identity") or {}).get("engine_id") or ENG.engine_id()   # the engine that scored this run
    pe = PE.from_run(run_dir, s["run_id"], now, ident["model_version"], rec["games"], engine_id=eng)
    w = PE.write(sdir / PE.FILE, pe) if len(pe) else {"pmfs": 0}
    if len(pe):                                       # the snapshot file is the one canonical payload
        w["run_copy"] = PE.dereference_run(run_dir, s["run_id"], sdir / PE.FILE)["status"]
    players = pd.DataFrame(columns=PLAYER_COLS)
    if (run_dir / "model_inputs.parquet").exists():
        mi = pd.read_parquet(run_dir / "model_inputs.parquet")
        prov = [c for c in mi.columns if c in ("p_play_base", "min_mu_base", "min_mu_s12_base") or c.startswith("rw_")]   # S11/S12 provenance
        players = mi[[c for c in PLAYER_COLS if c in mi.columns] + prov].drop_duplicates(["game_id", "player_id"])
        players = players[players["game_id"].isin(rec["games"])].reset_index(drop=True)
    players = players.assign(snapshot_id=sid, run_id=s["run_id"], prediction_as_of=now.isoformat(),
                             model_version=ident["model_version"], engine_id=eng)
    sdir.mkdir(parents=True, exist_ok=True)
    players.to_parquet(sdir / "forecast_players.parquet", index=False)
    scored = sorted(s.get("banks", {}))
    rec.update(status="FORECAST", run_id=s["run_id"], prediction_as_of=now.isoformat(),
               model_version=ident["model_version"], engine_id=eng, code_commit=ENG.code_commit(),
               model_kind=ident.get("model_kind"), training_cutoff=ident.get("training_cutoff"),
               model_source_status=ident.get("model_source_status"),
               artifact_sha256=ident.get("artifact_sha256"), state_version=st["manifest"]["state_version"],
               readiness_state=s.get("readiness_state"), run_reasons=s.get("run_reasons"),
               games_forecast=len(scored), games_not_scored={g: s.get("game_reasons", {}).get(g) for g in rec["games"]
                                                             if g not in scored},
               players_forecast=int(pe[["game_id", "player_id"]].drop_duplicates().shape[0]) if len(pe) else 0,
               stat_predictions=int(pe["prediction_receipt_id"].nunique()) if len(pe) else 0,
               pmfs_persisted=int(w.get("pmfs", 0)), pmfs_sha256=w.get("sha256"),
               availability=s.get("availability"))
    rec["game_forecast"] = game_forecast(sdir, rec, games, st, day,
                                         mi if (run_dir / "model_inputs.parquet").exists() else None)
    OS.write_once(sdir / "snapshot.json", rec)
    OS.append_jsonl(life.forecasts("index.jsonl"), [_index(rec)])
    return rec


def game_forecast(sdir: Path, rec: dict, games: pd.DataFrame, st: dict, day: date, model_inputs) -> dict:
    """Release B (SHADOW): one GameJointPMF per game of this snapshot, same instant / state / training cutoff as the
    player snapshot. CBB_GAME_MODEL != SHADOW -> NOT_ENABLED. Never raises: a game-layer failure is recorded and the
    player forecast stands."""
    from cbb_platform.game import forecast as GF
    if GF.mode() != "SHADOW":
        return {"status": "NOT_ENABLED", "mode": GF.mode()}
    from cbb_platform.walkforward import config as WC
    try:
        g = GF.forecast(sdir, rec, games, st["increment_db"], pd.Timestamp(WC.refit_cutoff(day)), model_inputs,
                        PC.PRODUCTION_SEASON)
    except Exception as e:                                 # noqa: BLE001 - isolated from the player outputs
        return {"status": "FAILED", "mode": "SHADOW", "reason": f"{type(e).__name__}: {str(e)[:300]}"}
    return {k: g.get(k) for k in ("status", "mode", "games_due", "game_pmfs", "ratings", "ratings_fresh", "availability_baseline",
                                  "params_sha256", "elapsed_s", "file_sha256")} | {"failed": len(g.get("failed") or [])}


def _index(rec: dict) -> dict:
    return {**{k: rec.get(k) for k in ("snapshot_id", "slate_date", "window", "executed_at", "prediction_as_of", "status",
                                       "games", "cutoffs", "model_version", "pmfs_persisted", "rotowire_refresh",
                                       "availability_source")},
            "model_source_status": (rec.get("model_source_status") or {}).get("status")}


# ============================================================================ the scheduled jobs
def exports_for(life: Life, day: date, historical: str = "always") -> dict:
    """historical="always": the morning PREP / EXPORTS stages and the CLI `lifecycle exports` (explicit request)
    rebuild the cumulative Performance / Game Performance workbooks. historical="recovery": quote wakes and
    availability refreshes rebuild them only to recover a missing / failed one after today's morning EXPORTS passed
    (exports.historical_recovery; at most once per day and reason)."""
    from cbb_platform.prod import exports as EX
    return EX.daily(day.isoformat(), ops_root=Path(life.ops_root), runs_root=life.runs, out_root=life.exports,
                    history_db=life.history_db or HX.resolve(), state_root=life.state_root, now=life.now(),
                    historical=historical,
                    morning_done=historical == "recovery" and morning_exports_passed(life, day))


def morning_exports_passed(life: Life, day: date) -> bool:
    """True when the durable morning record of ET day `day` has its EXPORTS stage PASS."""
    from cbb_platform.prod import morning_stages as MS
    try:
        return (MS.load(Path(life.ops_root), day).get("EXPORTS") or {}).get("STATUS") == MS.PASS
    except Exception:                                   # noqa: BLE001 - unreadable record: defer to the morning chain
        return False


# ============================================================================ walk-forward under the shared heavy lock
def _mem_available_mb(meminfo: Path = Path("/proc/meminfo")) -> float | None:
    try:
        for ln in Path(meminfo).read_text().splitlines():
            if ln.startswith("MemAvailable:"):
                return int(ln.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def acquire_heavy_lock(path: str, wait_s: float, sleep=time.sleep, clock=time.monotonic):
    """Exclusive flock(2) on the shared heavy lock, waiting at most wait_s. Returns the open fd (held until closed;
    the kernel releases it on exit, crash or kill) or None. Never deletes or rewrites the lock file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o660)
    deadline = clock() + float(wait_s)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if clock() >= deadline:
                os.close(fd)
                return None
            sleep(max(0.0, min(5.0, deadline - clock())))


WARMUP_BUDGET_ENV, WARMUP_WAIT_ENV = "CBB_WARMUP_BUDGET_MIN", "CBB_WARMUP_HEAVY_LOCK_WAIT_SEC"


def warmup_day(now) -> date:
    """The morning a manual `features-warmup` serves: today's if it runs before the morning chain, else tomorrow's."""
    t = SH._utc(now).tz_convert(TZ)
    return t.date() if t.strftime("%H:%M") < MORNING_TIME_ET else (t + pd.Timedelta(days=1)).date()


def features_warmup(life: Life, budget_min: float | None = None, runner=None, day: date | None = None) -> dict:
    """Pregame-feature warmup (walkforward.daily.warm_features): fills the immutable per-game feature cache the day's
    walk-forward reads, under the shared heavy lock, inside a hard time budget. Scheduling only: no refit, no
    promotion, no forecast, no simulation, no PMF, no ops-state write (CBB writer lock not taken). `day` is explicit
    for the morning FEATURE_WARMUP stage; STATE_FROZEN records whether it ran after the training cutoff (only then is
    the as-of state it builds over final -- the exact state the fit trains on)."""
    from cbb_platform.walkforward import config as WC
    budget = float(budget_min if budget_min is not None else os.environ.get(WARMUP_BUDGET_ENV, "150")) * 60.0
    lock, wait = os.environ.get(HEAVY_LOCK_ENV), float(os.environ.get(WARMUP_WAIT_ENV, "900"))
    day = day or warmup_day(life.now())
    cut = pd.Timestamp(WC.refit_cutoff(day))
    rec = {"lifecycle": "FEATURES_WARMUP", "serves_morning": day.isoformat(), "started_at": life.now().isoformat(),
           "heavy_lock": lock, "budget_s": budget, "training_cutoff": cut.isoformat(),
           "STATE_FROZEN": bool(life.now() >= cut)}
    fd, t0 = None, time.monotonic()
    if lock:
        fd = acquire_heavy_lock(lock, wait)
        rec["lock_wait_s"] = round(time.monotonic() - t0, 1)
        rec["lock_result"] = "ACQUIRED" if fd is not None else "NOT_ACQUIRED"
        if fd is None:
            rec["status"] = "DEFERRED_SHARED_LOCK"
            OS.append_jsonl(Path(life.prod_root) / "walkforward_attempts" / f"warmup-{day.isoformat()}.jsonl", [rec])
            return rec
    else:
        rec["lock_result"] = "NOT_CONFIGURED"
    try:
        from cbb_platform.walkforward import daily as WD
        run = runner or WD.warm_features
        try:
            rec["warmup"] = run(day, root=Path(life.model_root or WC.STORE_ROOT), state_root=life.state_root,
                                budget_s=max(0.0, budget - (time.monotonic() - t0)))
            rec["status"] = rec["warmup"].get("status")
        except Exception as e:                           # noqa: BLE001 -- the cache is append-only; nothing to undo
            rec.update(status="FAIL", reason=f"{type(e).__name__}: {e}"[:400])
    finally:
        if fd is not None:
            os.close(fd)
    rec["finished_at"] = life.now().isoformat()
    OS.append_jsonl(Path(life.prod_root) / "walkforward_attempts" / f"warmup-{day.isoformat()}.jsonl", [rec])
    return rec


def wf_attempts_path(life: Life, day: date) -> Path:
    return Path(life.prod_root) / "walkforward_attempts" / f"{day.isoformat()}.jsonl"


def state_freshness(life: Life, day: date) -> dict:
    """The state the day's refit would train on (eligibility.state_asof at the training cutoff) and the latest instant
    a successful sync (PROMOTED, or UNCHANGED = same version re-confirmed) confirmed it, no later than the cutoff."""
    from cbb_platform.walkforward import config as WC, eligibility as EL
    cut = WC.refit_cutoff(day)
    st = EL.state_asof(life.state_root, cut)
    out = {"training_cutoff": cut.isoformat(), "state_version": None, "confirmed_at": None, "STATE_AGE_MIN": None,
           "max_age_min": PC.MAX_STATE_AGE_AT_REFIT_CUTOFF_MINUTES, "STATE_FRESH": None,
           "FAILED_RETRYABLE_REQUESTS": 0, "FAILED_NONRETRYABLE_REQUESTS": 0, "last_sync_before_cutoff": None}
    log = OS.read_jsonl(Path(life.prod_root) / "sync" / "sync_log.jsonl")
    before = [r for r in log if r.get("finished_at") and SH._utc(r["finished_at"]) <= cut]
    if before:                                  # the completed-stage request failures the refit's state still carries
        last = before[-1]
        fails = [f for f in last.get("completed_request_failures") or [] if f.get("ATTEMPT_TIME")]
        out.update(FAILED_RETRYABLE_REQUESTS=sum(bool(f.get("RETRYABLE")) for f in fails),
                   FAILED_NONRETRYABLE_REQUESTS=sum(not f.get("RETRYABLE") for f in fails),
                   last_sync_before_cutoff={k: last.get(k) for k in ("sync_id", "status", "outcome", "finished_at")})
    if st is None:
        return out
    seen = [SH._utc(st["source_cutoff"])]
    for r in log:
        if r.get("status") in ("PROMOTED", "UNCHANGED") and r.get("state_version") == st["state_version"] \
                and r.get("source_cutoff") and r.get("finished_at") and SH._utc(r["finished_at"]) <= cut:
            seen.append(min(SH._utc(r["source_cutoff"]), cut))
    conf = max(seen)
    age = (cut - conf).total_seconds() / 60.0
    out.update(state_version=st["state_version"], confirmed_at=conf.isoformat(), STATE_AGE_MIN=round(age, 1),
               STATE_FRESH=age <= PC.MAX_STATE_AGE_AT_REFIT_CUTOFF_MINUTES)
    return out


def walk_forward(life: Life, day: date, attempt: str = "MORNING_0700", runner=None, warm_runner=None) -> dict:
    """One authorized walk-forward attempt (walkforward.daily.morning: existing gates, atomic promotion, last-known-good
    kept on any failure). The shared heavy lock (env CBB_HEAVY_LOCK) is held for exactly this step."""
    lock, wait = os.environ.get(HEAVY_LOCK_ENV), float(os.environ.get(HEAVY_WAIT_ENV, "1800"))
    rec = {"attempt": attempt, "day": day.isoformat(), "heavy_lock": lock, "lock_wait_limit_s": wait,
           "started_at": life.now().isoformat()}
    fd, t0 = None, time.monotonic()
    if lock:
        fd = acquire_heavy_lock(lock, wait)
        rec["lock_wait_s"] = round(time.monotonic() - t0, 1)
        rec["lock_result"] = "ACQUIRED" if fd is not None else "NOT_ACQUIRED"
        if fd is None:
            rec.update(DAILY_REFIT_STATUS=DEFERRED_SHARED_LOCK, DAILY_MODEL_PROMOTION="NOT_ATTEMPTED",
                       note="shared heavy lock busy; last-known-good ACTIVE model retained")
            OS.append_jsonl(wf_attempts_path(life, day), [rec])
            return rec
    else:
        rec["lock_result"] = "NOT_CONFIGURED"
    try:
        need = os.environ.get(MIN_MEM_ENV)
        have = _mem_available_mb()
        rec["mem_available_mb_at_start"] = None if have is None else round(have, 1)
        if need and have is not None and have < float(need):
            rec.update(DAILY_REFIT_STATUS="FAIL", DAILY_MODEL_PROMOTION="NOT_ATTEMPTED",
                       reason=f"RESOURCE: MemAvailable {have:.0f} MB < {float(need):.0f} MB; last-known-good retained")
        elif (fresh := state_freshness(life, day)) and fresh["STATE_FRESH"] is False:
            rec["state_freshness"] = fresh
            rec.update(DAILY_REFIT_STATUS=DEFERRED_STATE_REFRESH_FAILED, DAILY_MODEL_PROMOTION="NOT_ATTEMPTED",
                       reason=f"STATE_STALE_AT_CUTOFF: state {fresh['state_version']} last confirmed "
                              f"{fresh['confirmed_at']}, {fresh['STATE_AGE_MIN']} min before the training cutoff "
                              f"{fresh['training_cutoff']} (max {fresh['max_age_min']}); last-known-good ACTIVE retained")
        else:
            rec["state_freshness"] = fresh
            from cbb_platform.walkforward import config as WC, daily as WD
            run = runner or WD.morning
            warm = warm_runner or (WD.warm_features if runner is None else None)
            root = Path(life.model_root or WC.STORE_ROOT)
            try:
                if warm is not None:                     # bounded catch-up first: the refit then only fits
                    budget = float(os.environ.get(MORNING_FEATURE_BUDGET_ENV, MORNING_FEATURE_BUDGET_MIN)) * 60.0
                    t1 = time.monotonic()
                    fw = warm(day, root=root, state_root=life.state_root, budget_s=budget)
                    rec["feature_catchup"] = {**{k: fw.get(k) for k in ("status", "included_games", "cached_before",
                                                                         "cutoffs_todo", "cutoffs_built", "games_built")},
                                              "budget_s": budget, "elapsed_s": round(time.monotonic() - t1, 1)}
                    if fw.get("status") == "BUDGET_EXHAUSTED":
                        rec.update(DAILY_REFIT_STATUS=DEFERRED_FEATURE_BACKLOG, DAILY_MODEL_PROMOTION="NOT_ATTEMPTED",
                                   note=f"pregame feature backlog {fw.get('cutoffs_todo')} cutoffs > the morning budget "
                                        f"({fw.get('cutoffs_built')} built and kept); last-known-good ACTIVE model "
                                        "retained and used for today's forecast")
                if rec.get("DAILY_REFIT_STATUS") != DEFERRED_FEATURE_BACKLOG:
                    wf = run(day, root=root, state_root=life.state_root, now=life.now())
                    rec.update({k: wf.get(k) for k in WF_KEYS})
                    for k in ("memory_mb", "prior_day_completeness"):
                        if wf.get(k) is not None:
                            rec[k] = wf[k]
            except Exception as e:                       # noqa: BLE001 -- promotion is atomic: ACTIVE is unchanged
                rec.update(DAILY_REFIT_STATUS="FAIL", DAILY_MODEL_PROMOTION="NOT_PROMOTED",
                           reason=f"{type(e).__name__}: {e}"[:400])
                if runner is None:                       # the morning job's stage markers (walkforward.daily.PROGRESS)
                    rec["failed_stage"] = WD.PROGRESS.get("stage")
                    rec["memory_mb"] = dict(WD.PROGRESS.get("memory_mb") or {})
    finally:
        if fd is not None:
            os.close(fd)
    rec["finished_at"] = life.now().isoformat()
    OS.append_jsonl(wf_attempts_path(life, day), [rec])
    return rec


# ============================================================================ daily health record (no secrets)
def health_path(life: Life, day: date) -> Path:
    return Path(life.prod_root) / "health" / f"{day.isoformat()}.json"


FORECAST_SUMMARY = ("snapshot_id", "window", "executed_at", "model_version", "engine_id", "games_forecast", "players_forecast",
                    "stat_predictions", "pmfs_persisted", "games_not_scored", "game_forecast")


def training_freshness(life: Life, day: date) -> dict:
    """TRAINING_FRESHNESS of D (walkforward.freshness.evaluate): ACTIVE_MODEL_TRAINING_THROUGH vs D-1, the D-1
    partition, and whether the latest full-slate forecast of D ran on that model. Any read error -> FAIL."""
    from cbb_platform.walkforward import config as WC, freshness as FR
    try:
        return FR.evaluate(Path(life.model_root or WC.STORE_ROOT), day, Path(life.ops_root))
    except Exception as e:                         # noqa: BLE001 -- an unreadable store must never look fresh
        return {"TRAINING_FRESHNESS": FR.FAIL, "EXPECTED_TRAINING_THROUGH": FR.expected_training_through(day).isoformat(),
                "ACTIVE_MODEL_TRAINING_THROUGH": None, "ACTIVE_BLOCKER": FR.STALE_TRAINING_MODEL,
                "reason": f"EVALUATION_ERROR {type(e).__name__}: {e}"[:300]}


def model_source_state(life: Life, day: date) -> dict:
    """Stage 07: every frozen-model substitution of ET date D (prod.model_source DEGRADED events: lifecycle snapshots
    AND quote ticks) -- never silent. Unreadable log -> UNVERIFIED (also a blocker: it cannot be shown absent)."""
    from cbb_platform.prod import model_source as MS
    from cbb_platform.walkforward import config as WC
    p = Path(life.model_root or WC.STORE_ROOT) / "manifests" / MS.DEGRADED_LOG
    try:
        recs = OS.read_jsonl(p) if p.exists() else []
    except Exception as e:                         # noqa: BLE001
        return {"PLAYER_MODEL_SOURCE": "UNVERIFIED", "reason": f"{type(e).__name__}: {e}"[:200]}
    ev = [r for r in recs if SH._utc(r["as_of"]).tz_convert("America/New_York").date() == day]
    if not ev:
        return {"PLAYER_MODEL_SOURCE": "OK", "DEGRADED_EVENTS": 0}
    return {"PLAYER_MODEL_SOURCE": "DEGRADED", "DEGRADED_EVENTS": len(ev),
            "FALLBACK_CODES": sorted({r.get("fallback_code") for r in ev}),
            "ACTUAL_MODEL": ev[-1]["actual"]["model_version"], "EXPECTED_MODEL": ev[-1]["expected"].get("expected_version"),
            "FIRST_AT": ev[0]["as_of"], "LAST_AT": ev[-1]["as_of"], "RECOVERY": ev[-1].get("recovery")}


RETENTION_MAX_AGE_H = 26.0              # the retention timer runs every 6 h; one missed day is visible, not silent


def retention_state(life: Life) -> dict:
    """The latest storage-retention summary record (ops/retention/storage_retention.jsonl) and its age."""
    try:
        recs = [r for r in OS.read_jsonl(Path(life.ops_root) / "retention" / "storage_retention.jsonl") if r.get("summary")]
    except Exception as e:                         # noqa: BLE001
        return {"RETENTION_STATE": "FAIL", "reason": f"{type(e).__name__}: {e}"[:200]}
    if not recs:
        return {"RETENTION_STATE": "NOT_RECORDED"}
    last = recs[-1]
    age = (life.now() - SH._utc(last["at"])).total_seconds() / 3600.0
    return {"RETENTION_STATE": "PASS" if age <= RETENTION_MAX_AGE_H else "STALE", "LAST_AT": last.get("at"),
            "AGE_H": round(age, 1), "CHANGED": last.get("changed"), "RECLAIMED_BYTES": last.get("reclaimed_bytes")}


def availability_state(h: dict) -> dict:
    """Every availability window recorded today (08:30 poll + refresh windows): its status; FAIL-like -> DEGRADED."""
    wins = {k: v for k, v in h.items() if k.startswith("availability_") and isinstance(v, dict)}
    good = ("FORECAST", "NO_CHANGE", "NO_AVAILABILITY_CHANGE", "NO_GAMES", "NO_FORECAST_DUE", "OK", "PASS", None)
    st = {k.removeprefix("availability_"): v.get("status") or (v.get("forecast") or {}).get("status")
          if isinstance(v.get("forecast"), dict) else v.get("status") for k, v in wins.items()}
    bad = {k: v for k, v in st.items() if v not in good}
    return {"AVAILABILITY_STATE": "NONE_YET" if not wins else ("DEGRADED" if bad else "PASS"), "WINDOWS": st,
            "FAILED_WINDOWS": bad}


def health(life: Life, day: date, **sections) -> dict:
    """Merge this step's machine-readable summary into <prod_root>/health/<D>.json (one file per ET date)."""
    p = health_path(life, day)
    h = OS.read_json(p, {}) or {}
    h.update({"et_date": day.isoformat(), "code_sha": os.environ.get("CBB_CODE_COMMIT") or SH.source_commit(),
              "updated_at": life.now().isoformat(), "rotowire_mode": _rotowire_mode(),
              "automatic_wagering": "DISABLED", "wizardofodds_publication": "DISABLED"})
    for k, v in sections.items():
        h[k] = v
    for k, v in latest_poll_receipts(life.ops_root, day).items():   # light polls acquired outside the writer lock
        cur = h.get(k)
        if k not in sections and (not isinstance(cur, dict) or str(cur.get("finished_at") or "") < str(v["finished_at"])):
            h[k] = v
    h["training_freshness"] = training_freshness(life, day)   # durable model store + forecast index (never a fit)
    h["retention"] = retention_state(life)
    h["model_source"] = model_source_state(life, day)
    for k, v in sections.items():                  # the newest forecast of the day (morning, retry or refresh)
        if isinstance(v, dict) and v.get("status") == "FORECAST" and (k == "forecast" or v.get("snapshot_id")):
            h["latest_forecast"] = {k: v.get(k) for k in FORECAST_SUMMARY}
    ex = sections.get("exports")
    if isinstance(ex, dict):
        h["export_paths"] = {k: (v or {}).get("path") for k, v in ex.items() if isinstance(v, dict)}
    h["receipt"] = receipt(h)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(h, indent=1, default=str))
    os.replace(tmp, p)
    return h


def board_status(export_status: str | None, quote_refresh: dict, real_quotes: bool) -> str | None:
    """Why there is (no) Board today, explicitly -- never a silent absence: WRITTEN; NONE_QUOTE_INTEGRATION_NOT_VALIDATED
    (quotes not acquired: the gate is closed); NONE_NO_REAL_QUOTES (acquired, no sportsbook player-prop quote);
    NONE_NO_VALID_OFFER (real quotes, none executable / matched)."""
    if export_status is None:
        return None
    if export_status == "WRITTEN":
        return "WRITTEN"
    if export_status.startswith("ABORTED"):
        return export_status                       # a defect (e.g. ABORTED_DUPLICATE_BOARD_KEYS), never a quote cause
    if not real_quotes and str(quote_refresh.get("reason") or "").startswith("QUOTE_INTEGRATION_NOT_VALIDATED"):
        return "NONE_QUOTE_INTEGRATION_NOT_VALIDATED"
    return "NONE_NO_REAL_QUOTES" if not real_quotes else "NONE_NO_VALID_OFFER"


def game_state(h: dict, lf: dict, no_games: bool) -> dict:
    """Release B game-layer health. NOT_ENABLED when CBB_GAME_MODEL is off. GAME_FORECAST_COMPLETE judges the model
    (every due game has a coherent PMF); GAME_MARKETS_STATE says why there is (no) market: VALID_MARKETS /
    NO_MARKET_AVAILABLE (quotes captured, none for these games) / NOT_CAPTURED / CAPTURE_FAILED -- a missing market
    is never a MODEL_FAILURE. Shadow-only: never part of DAY_OPERATIONAL."""
    gf = (lf or {}).get("game_forecast") or {}
    if not gf or gf.get("status") == "NOT_ENABLED":
        return {"TEAM_RATINGS_FRESH": "NOT_ENABLED", "GAME_FORECAST_COMPLETE": "NOT_ENABLED",
                "GAME_MARKETS_STATE": "NOT_ENABLED"}
    gx = (h.get("exports") or {}).get("game_lines") or {}
    gq = h.get("game_quotes") or {}
    if gx.get("rows_with_market"):
        mk = "VALID_MARKETS"
    elif gq.get("status") == "FAILED":
        mk = "CAPTURE_FAILED"
    elif gq.get("status") == "COMPLETE":
        mk = "NO_MARKET_AVAILABLE"
    else:
        mk = "NOT_CAPTURED"
    return {"TEAM_RATINGS_FRESH": (gf.get("ratings_fresh") or {}).get("TEAM_RATINGS_FRESH"),
            "GAME_FORECAST_COMPLETE": True if no_games else (gf.get("status") == "COMPLETE"
                                                              or ("MODEL_FAILURE: " + str(gf.get("status")))),
            "GAME_MARKETS_STATE": mk}


def receipt(h: dict) -> dict:
    """The machine-readable daily production receipt: a pure summary of the health sections already recorded today
    (derived on every health write; it computes nothing new and never reads model state)."""
    wf = h.get("walk_forward") or {}
    lf = h.get("latest_forecast") or {}
    fc = h.get("forecast") or {}
    ex = h.get("exports") or {}
    qr = h.get("quote_refresh") or {}
    acqs = sorted([v["rotowire_web_acquisition"] for k, v in h.items() if k.startswith("availability_")
                   and isinstance(v, dict) and isinstance(v.get("rotowire_web_acquisition"), dict)],
                  key=lambda a: str(a.get("at") or a.get("acquisition_id") or ""))
    last = acqs[-1] if acqs else {}
    ok = [a for a in acqs if a.get("auth") == "PASS" and a.get("news_status") == "PROCESSED"
          and a.get("snapshot_status") == "PROCESSED"]
    st = lambda k: (ex.get(k) or {}).get("status") if isinstance(ex.get(k), dict) else None
    errors, warnings, classes = [], [], []

    def warn(text: str, cls: str) -> None:        # every warning stays in WARNINGS; the class says what it means now
        warnings.append(text)
        classes.append({"warning": text, "class": cls})

    mo = h.get("morning") or {}                    # the stage-aware morning record (prod.morning_stages.summary)
    fo = forecast_operational(h)
    if not wf and mo.get("MORNING_WALK_FORWARD_STATUS") in (None, "NOT_STARTED"):
        warn("MORNING_NOT_RECORDED", ACTIVE_BLOCKER)   # no walk-forward evidence at all for this ET date (yet / killed)
    if mo and not mo.get("MORNING_COMPLETE"):
        fh = mo.get("FIRST_HISTORICAL_FAILURE") or (
            "INITIAL_FORECAST" if mo.get("MORNING_INITIAL_FORECAST_STATUS") == "FAIL" else None)
        nxt = mo.get("FIRST_INCOMPLETE_STAGE")
        warn("MORNING_INCOMPLETE: " + (f"first incomplete stage {nxt}" if nxt else "chain settled, nothing recoverable")
             + f"; first historical failure {fh or 'UNCLASSIFIED'}"
             + (f"; INITIAL forecast {mo.get('MORNING_INITIAL_FORECAST_HISTORICAL_STATUS')}"
                if mo.get("MORNING_INITIAL_FORECAST_HISTORICAL_STATUS") else "")
             + (f"; forecast {fo['STATE']} by {fo['SNAPSHOT_ID']} ({fo['WINDOW']})" if fo["STATE"] == RECOVERED else "")
             + ("; RECOVERY_REQUIRED" if mo.get("RECOVERY_REQUIRED") else ""),
             RECOVERED_HISTORICAL if fo["STATE"] in (PASS_STATE, RECOVERED) and not mo.get("RECOVERY_REQUIRED")
             else ACTIVE_BLOCKER)
    for stg, m in (mo.get("STAGE_MEMORY") or {}).items():
        pk = (m or {}).get("PEAK_RSS_MB")
        if pk is not None and pk > 2800:           # above the unit MemoryHigh (2800M): reclaim throttling, low headroom
            warn(f"MEMORY_HIGH_EXCEEDED: {stg} peak RSS {pk:.0f} MB > MemoryHigh 2800 MB (MemoryMax 3200 MB)",
                 INFORMATIONAL)
    if wf.get("DAILY_REFIT_STATUS") == "FAIL":
        errors.append(f"WALK_FORWARD_FAIL: {wf.get('reason')}")
    if wf.get("DAILY_REFIT_STATUS") in RETRYABLE_DEFERRALS:
        warn(f"WALK_FORWARD_{wf.get('DAILY_REFIT_STATUS')}", ACTIVE_BLOCKER)
    if wf.get("DAILY_REFIT_STATUS") == DEFERRED_STATE_REFRESH_FAILED:
        errors.append(f"WALK_FORWARD_{DEFERRED_STATE_REFRESH_FAILED}: {wf.get('reason')}")
    pdc = wf.get("prior_day_completeness") or {}
    if pdc.get("STATUS") not in (None, "COMPLETE"):   # deferred to the next cutoff by design: never a blocker
        warn(f"{pdc['STATUS']}: {pdc.get('INCOMPLETE_FINAL')} incomplete"
             + (f", {pdc.get('UNRECONCILED_FINAL')} box-unreconciled" if "UNRECONCILED_FINAL" in pdc else "")
             + f" of {pdc.get('FINAL_GAMES')} prior-day finals", INFORMATIONAL)
    sf = wf.get("state_freshness") or {}
    if sf.get("FAILED_RETRYABLE_REQUESTS") or sf.get("FAILED_NONRETRYABLE_REQUESTS"):
        warn(f"PRE_REFIT_REQUEST_FAILURES: {sf.get('FAILED_RETRYABLE_REQUESTS')} retryable, "
             f"{sf.get('FAILED_NONRETRYABLE_REQUESTS')} non-retryable completed-stage requests failed", INFORMATIONAL)
    tf = h.get("training_freshness") or {}
    tfs = tf.get("TRAINING_FRESHNESS")
    if tfs == "FAIL":                              # hard gate: a stale fit never looks healthy
        warn(f"{tf.get('ACTIVE_BLOCKER') or 'STALE_TRAINING_MODEL'}: ACTIVE {tf.get('ACTIVE_MODEL_VERSION')} trained "
             f"through {tf.get('ACTIVE_MODEL_TRAINING_THROUGH')}, expected {tf.get('EXPECTED_TRAINING_THROUGH')}"
             + (f"; full-slate forecast {(tf.get('FULL_SLATE_FORECAST') or {}).get('snapshot_id')} on "
                f"{(tf.get('FULL_SLATE_FORECAST') or {}).get('model_version')}"
                if tf.get("FULL_SLATE_FORECAST_ON_FRESH_MODEL") is False else "")
             + (f"; unaccepted D-1 gaps {tf.get('UNACCEPTED_GAPS')}" if tf.get("UNACCEPTED_GAPS") else "")
             + (f"; {tf.get('reason')}" if tf.get("reason") else ""), ACTIVE_BLOCKER)
    elif tfs == "PASS" and not tf.get("PREVIOUS_DAY_CLASSIFICATION_RECORDED"):
        warn("PREVIOUS_DAY_CLASSIFICATION_NOT_RECORDED", INFORMATIONAL)
    if tfs == "PASS" and tf.get("TRAINING_DATA_LAG"):
        warn(f"TRAINING_DATA_LAG: all {tf.get('PREVIOUS_DAY_FINAL_GAMES')} in-scope {tf.get('PREVIOUS_DAY_DATE')} games "
             f"deferred ({tf.get('PREVIOUS_DAY_EXCLUSION_REASONS')}); latest included game date "
             f"{tf.get('LATEST_GAME_DATE_INCLUDED')}", INFORMATIONAL)
    ms = h.get("model_source") or {}
    if ms.get("PLAYER_MODEL_SOURCE") in ("DEGRADED", "UNVERIFIED"):   # Stage 07: a frozen substitution is never healthy
        warn(f"MODEL_SOURCE_FALLBACK: {ms.get('DEGRADED_EVENTS')} scoring run(s) used {ms.get('ACTUAL_MODEL')} instead of "
             f"{ms.get('EXPECTED_MODEL')} ({', '.join(ms.get('FALLBACK_CODES') or [])}){'; ' + ms['reason'] if ms.get('reason') else ''}",
             ACTIVE_BLOCKER)
    real = bool((ex.get("raw_quote_rows") or 0) > 0 or ((h.get("quote_refresh_totals") or {}).get("receipts") or 0) > 0)
    board = board_status(st("boards"), qr, real)
    bx = ex.get("boards") if isinstance(ex.get("boards"), dict) else {}
    valid_rows = bx.get("rows_with_valid_market")
    market = None if board is None else ("VALID_MARKETS" if valid_rows else
                                         board_status("NONE", qr, real))      # why no market field is populated
    if fc and fc.get("status") not in (None, "FORECAST", "NO_GAMES"):
        warn(f"FORECAST_{fc.get('status')}" + (f" (recovered by {fo['SNAPSHOT_ID']} {fo['WINDOW']})"
                                               if fo["STATE"] == RECOVERED else ""),
             RECOVERED_HISTORICAL if fo["STATE"] == RECOVERED else ACTIVE_BLOCKER)
    if last and last.get("auth") not in (None, "PASS"):
        errors.append(f"ROTOWIRE_AUTH_{last.get('auth')}")
    if last.get("news_status") == "COVERAGE_GAP":
        warn("ROTOWIRE_WEB_NEWS_COVERAGE_GAP", INFORMATIONAL)
    ir = last.get("identity_reconciliation") if isinstance(last.get("identity_reconciliation"), dict) else {}
    if ir.get("action_required"):                 # curated identity maintenance due (never a blocker by itself)
        flags = sorted({f for x in ir.get("actions") or [] for f in x.get("flags") or []})
        warn(f"CURATED_IDENTITY_ACTION_REQUIRED: {ir['action_required']} ({', '.join(flags)})", INFORMATIONAL)
    blockers = errors + [c["warning"] for c in classes if c["class"] == ACTIVE_BLOCKER]
    model_version = lf.get("model_version") or wf.get("ACTIVE_MODEL_VERSION")
    no_games = fo["STATE"] == "NOT_REQUIRED"
    operational = {                                 # DAY_OPERATIONAL = every condition true (independent of the chain)
        "ACTIVE_MODEL": bool(model_version) and ms.get("PLAYER_MODEL_SOURCE") not in ("DEGRADED", "UNVERIFIED"),
        "FORECAST": fo["STATE"] in (PASS_STATE, RECOVERED) or no_games,
        "PMFS": no_games or int(lf.get("pmfs_persisted") or 0) > 0,
        "EXPORTS": (no_games or (st("boards") == "WRITTEN" and st("distributions") == "WRITTEN"))
                   and st("grades") == "WRITTEN",
        "PERFORMANCE": st("performance") == "WRITTEN" if "performance" in ex else True,   # evidence only, never quality
        "TRAINING_FRESHNESS": tfs != "FAIL",       # NOT_EVALUATED only without a model store (no ACTIVE to judge)
        "NO_ACTIVE_BLOCKER": not blockers}
    av = availability_state(h)
    rt = h.get("retention") or {}
    fw = mo.get("FEATURE_WARMUP") or {}
    lin = mo.get("WARMUP_LINEAGE") or {}
    normal_path = (fw.get("STATUS") == "PASS" and lin.get("WARMUP_STATE_MATCHES_FIT") is True
                   and wf.get("DAILY_MODEL_PROMOTION") == "PROMOTED" and wf.get("attempt") == "MORNING_0700"
                   and mo.get("INITIAL_ON_SAME_DAY_MODEL") is True and not mo.get("REFIT_RETRY_USED"))
    gstate = game_state(h, lf, no_games)
    contract = {                                   # the concise daily health contract (player + game layers)
        "PREP_COMPLETE": mo.get("MORNING_PREP_STATUS") == "PASS",
        "D_MINUS_1_COMPLETE": tf.get("PREVIOUS_DAY_STATUS"),
        "TRAINING_FRESHNESS": tfs,
        "PLAYER_MODEL_ACTIVE": model_version,
        "PLAYER_MODEL_SOURCE": ms.get("PLAYER_MODEL_SOURCE"),
        "TEAM_RATINGS_FRESH": gstate["TEAM_RATINGS_FRESH"],
        "PLAYER_FORECAST_COMPLETE": fo["STATE"] in (PASS_STATE, RECOVERED) or no_games,
        "GAME_FORECAST_COMPLETE": gstate["GAME_FORECAST_COMPLETE"],
        "PLAYER_MARKETS_STATE": market,
        "GAME_MARKETS_STATE": gstate["GAME_MARKETS_STATE"],
        "EXPORTS_COMPLETE": operational["EXPORTS"],
        "GRADES_COMPLETE": st("grades") == "WRITTEN",
        "PERFORMANCE_COMPLETE": st("performance") == "WRITTEN",
        "AVAILABILITY_STATE": av["AVAILABILITY_STATE"],
        "RETENTION_STATE": rt.get("RETENTION_STATE"),
        "NORMAL_MORNING_PATH": normal_path,
        "DAY_OPERATIONAL": all(operational.values()),
        "ACTIVE_BLOCKER": (tf.get("ACTIVE_BLOCKER") or "STALE_TRAINING_MODEL") if tfs == "FAIL"
                          else (blockers[0].split(":")[0] if blockers else None)}
    return {"DATE": h.get("et_date"), "RELEASE": h.get("code_sha"), "HEALTH_CONTRACT": contract,
            "FEATURE_WARMUP_STATUS": fw.get("STATUS"), "WARMUP_STATE_VERSION": lin.get("WARMUP_STATE_VERSION"),
            "FIT_STATE_VERSION": lin.get("FIT_STATE_VERSION"), "WARMUP_STATE_MATCHES_FIT": lin.get("WARMUP_STATE_MATCHES_FIT"),
            "INITIAL_ON_SAME_DAY_MODEL": mo.get("INITIAL_ON_SAME_DAY_MODEL"),
            "INITIAL_HELD_AWAITING_FRESH_MODEL": mo.get("INITIAL_HELD_AWAITING_FRESH_MODEL"),
            "REFIT_RETRY_USED": mo.get("REFIT_RETRY_USED"), "NORMAL_MORNING_PATH": normal_path,
            "AVAILABILITY_WINDOWS": av["WINDOWS"], "RETENTION": rt,
            "MODEL_VERSION": model_version,
            "MORNING_REFIT_STATUS": wf.get("DAILY_REFIT_STATUS") or mo.get("MORNING_REFIT_STATUS"),
            "MODEL_PROMOTION": wf.get("DAILY_MODEL_PROMOTION") or mo.get("MODEL_PROMOTION"),
            "FORECAST_STATUS": fc.get("status") or ("FORECAST" if lf else None),
            "FORECAST_WINDOW": lf.get("window"), "FORECAST_GAME_COUNT": lf.get("games_forecast"),
            "FORECAST_PLAYER_COUNT": lf.get("players_forecast"), "PMF_COUNT": lf.get("pmfs_persisted"),
            "ROTOWIRE_MODE": h.get("rotowire_mode"), "ROTOWIRE_AUTH": last.get("auth"),
            "ROTOWIRE_LAST_SUCCESS": (ok[-1].get("at") or ok[-1].get("acquisition_id")) if ok else None,
            "ROTOWIRE_NEWS_OVERLAP": last.get("news_continuity"),
            "QUOTE_REFRESH_STATUS": qr.get("status"),
            "REAL_QUOTES": real, "BOARD_STATUS": board, "BOARD_EXPORT_STATUS": st("boards"),
            "BOARD_ROWS": bx.get("rows"), "BOARD_ROWS_WITH_VALID_MARKET": valid_rows,
            "BOARD_MARKET_STATUS": market,
            "MODEL_FALLBACK_USED": bool(wf) and wf.get("DAILY_MODEL_PROMOTION") != "PROMOTED"
                                   and wf.get("DAILY_REFIT_STATUS") not in ("PASS", "NO_NEW_DATA"),
            "FALLBACK_REASON": (wf.get("note") or wf.get("reason") or wf.get("DAILY_REFIT_STATUS"))
                               if wf and wf.get("DAILY_REFIT_STATUS") not in ("PASS", "NO_NEW_DATA") else None,
            "DISTRIBUTIONS_STATUS": st("distributions"), "GRADES_STATUS": st("grades"),
            "PERFORMANCE_EXPORT_STATUS": st("performance"),
            "PERFORMANCE_STATUS": (ex.get("performance") or {}).get("PERFORMANCE_STATUS")
                                  if isinstance(ex.get("performance"), dict) else None,
            "PERFORMANCE_EVIDENCE": ((ex.get("performance") or {}).get("verification") or {}).get("PERFORMANCE_EVIDENCE")
                                    if isinstance(ex.get("performance"), dict) else None,
            "IDENTITY_BLOCKED_GAMES": sum(1 for r in ((lf.get("games_not_scored") if lf else None)
                                                      or fc.get("games_not_scored") or {}).values()
                                          if r and "AVAILABILITY_IDENTITY_UNRESOLVED" in r),
            "WRITER_COUNT": 1 if os.environ.get("CBB_SCHEDULER_ROLE") == "PRIMARY_WRITER" else 0,
            "HEAVY_LOCK_STATUS": wf.get("lock_result"),
            **{k: mo.get(k) for k in ("MORNING_PREP_STATUS", "MORNING_WALK_FORWARD_STATUS", "MORNING_ACTIVE_MODEL",
                                      "MORNING_INITIAL_FORECAST_STATUS", "MORNING_EXPORTS_STATUS", "MORNING_HEALTH_STATUS",
                                      "MORNING_COMPLETE", "FIRST_INCOMPLETE_STAGE", "RECOVERY_REQUIRED",
                                      "RECOVERY_REQUIRED_REASON", "RECOVERY_LAST_ACTION")},
            "RECOVERY_REASON": mo.get("RECOVERY_REQUIRED_REASON"),
            "MORNING_STAGE_MEMORY": mo.get("STAGE_MEMORY"),
            "INITIAL_FORECAST": mo.get("INITIAL_FORECAST", mo.get("MORNING_INITIAL_FORECAST_STATUS")),
            "FORECAST_OPERATIONAL_STATE": fo["STATE"], "FORECAST_OPERATIONAL_SNAPSHOT_ID": fo["SNAPSHOT_ID"],
            "FORECAST_OPERATIONAL_WINDOW": fo["WINDOW"], "FORECAST_OPERATIONAL_MODEL_VERSION": fo["MODEL_VERSION"],
            "FORECAST_OPERATIONAL_AT": fo["AT"],
            "STAGE_TERMINAL_STATES": mo.get("STAGE_TERMINAL_STATES"),
            "MORNING_CHAIN_COMPLETE": mo.get("MORNING_CHAIN_COMPLETE", mo.get("MORNING_COMPLETE")),
            "FIRST_HISTORICAL_FAILURE": mo.get("FIRST_HISTORICAL_FAILURE"),
            "TRAINING_FRESHNESS": tfs, "ACTIVE_MODEL_TRAINING_THROUGH": tf.get("ACTIVE_MODEL_TRAINING_THROUGH"),
            "EXPECTED_TRAINING_THROUGH": tf.get("EXPECTED_TRAINING_THROUGH"),
            "TRAINING_THROUGH_BASIS": tf.get("TRAINING_THROUGH_BASIS"),
            "PREVIOUS_DAY_STATUS": tf.get("PREVIOUS_DAY_STATUS"),
            "PREVIOUS_DAY_FINAL_GAMES": tf.get("PREVIOUS_DAY_FINAL_GAMES"),
            "PREVIOUS_DAY_INCLUDED_GAMES": tf.get("PREVIOUS_DAY_INCLUDED_GAMES"),
            "PREVIOUS_DAY_EXCLUDED_GAMES": tf.get("PREVIOUS_DAY_EXCLUDED_GAMES"),
            "ACTIVE_BLOCKER": (tf.get("ACTIVE_BLOCKER") or "STALE_TRAINING_MODEL") if tfs == "FAIL"
                              else (blockers[0].split(":")[0] if blockers else None),
            "DAY_OPERATIONAL": all(operational.values()), "DAY_OPERATIONAL_CONDITIONS": operational,
            "ACTIVE_BLOCKERS": blockers, "WARNING_CLASSES": classes,
            "ERRORS": errors, "WARNINGS": warnings, "FINAL_STATUS": "FAIL" if errors else ("DEGRADED" if warnings else "OK"),
            "MORNING_OUTCOME": morning_outcome(mo, wf, fo["STATE"], tfs, blockers, all(operational.values()))}


def refit_outcome(status: str | None) -> str:
    """The day's scheduled refit, in one word: COMPLETED | DEFERRED | FAILED | NOT_RECORDED."""
    if status in ("PASS", "NO_NEW_DATA"):
        return "COMPLETED"
    if status == "FAIL":
        return "FAILED"
    if str(status or "").startswith("DEFERRED"):
        return "DEFERRED"
    return "NOT_RECORDED"


def morning_outcome(mo: dict, wf: dict, forecast_state: str | None, tfs: str | None, blockers: list,
                    day_operational: bool) -> dict:
    """What the morning actually achieved, kept apart from whether its stages ran. MORNING_CHAIN_COMPLETE only says every
    stage reached a final state (a non-retryable refit deferral is final); it never says the model is fresh.
    VERDICT HEALTHY needs the chain complete, a fresh training model and no active blocker; otherwise
    COMPLETE_WITH_BLOCKERS (chain done, something is wrong today) or INCOMPLETE."""
    chain = bool(mo.get("MORNING_CHAIN_COMPLETE", mo.get("MORNING_COMPLETE")))
    refit_status = wf.get("DAILY_REFIT_STATUS") or mo.get("MORNING_REFIT_STATUS")
    training = {"PASS": "FRESH", "FAIL": "STALE"}.get(tfs, tfs or "NOT_EVALUATED")
    healthy = chain and training == "FRESH" and not blockers and day_operational
    return {"LIFECYCLE_EXECUTION": "COMPLETE" if chain else "INCOMPLETE",
            "FORECAST": forecast_state,
            "SCHEDULED_REFIT": refit_outcome(refit_status), "SCHEDULED_REFIT_STATUS": refit_status,
            "MODEL_PROMOTION": wf.get("DAILY_MODEL_PROMOTION") or mo.get("MODEL_PROMOTION"),
            "TRAINING_MODEL": training, "ACTIVE_BLOCKERS": list(blockers),
            "VERDICT": "HEALTHY" if healthy else ("COMPLETE_WITH_BLOCKERS" if chain else "INCOMPLETE")}


ACTIVE_BLOCKER, RECOVERED_HISTORICAL, INFORMATIONAL = "ACTIVE_BLOCKER", "RECOVERED_HISTORICAL", "INFORMATIONAL"
PASS_STATE, RECOVERED = "PASS", "RECOVERED"


def forecast_operational(h: dict) -> dict:
    """Is there a usable forecast for the ET date, independent of how the INITIAL morning attempt ended?
    PASS = the INITIAL forecast itself; RECOVERED = the INITIAL attempt failed and a later forecast window of the same
    date (availability refresh / retry) persisted a snapshot on a model; FAIL = the INITIAL attempt failed and nothing
    replaced it; None = no forecast attempted yet. INITIAL_FORECAST keeps its own (historical) status."""
    mo = h.get("morning") or {}
    fc = h.get("forecast") or {}
    lf = h.get("latest_forecast") or {}
    init = mo.get("MORNING_INITIAL_FORECAST_STATUS")
    snap = {"SNAPSHOT_ID": None, "WINDOW": None, "MODEL_VERSION": None, "AT": None}
    if init == "PASS" or (init is None and fc.get("status") == "FORECAST"):
        return {"STATE": PASS_STATE, "SNAPSHOT_ID": mo.get("MORNING_INITIAL_SNAPSHOT_ID") or fc.get("snapshot_id"),
                "WINDOW": fc.get("window") or INITIAL, "MODEL_VERSION": fc.get("model_version"), "AT": fc.get("executed_at")}
    failed = init == "FAIL" or bool(fc and fc.get("status") not in (None, "FORECAST", "NO_GAMES"))
    if lf.get("snapshot_id") and lf.get("model_version"):
        return {"STATE": RECOVERED if failed else PASS_STATE, "SNAPSHOT_ID": lf["snapshot_id"], "WINDOW": lf.get("window"),
                "MODEL_VERSION": lf["model_version"], "AT": lf.get("executed_at")}
    if failed:
        return {"STATE": "FAIL", **snap}
    if fc.get("status") == "NO_GAMES":
        return {"STATE": "NOT_REQUIRED", **snap}
    return {"STATE": None, **snap}


def _rotowire_mode() -> str:
    src = PC.rotowire_source()
    if src is not None:
        return f"SOURCE_{src}"
    return "HARD_DISABLED_NO_KEY" if not os.environ.get(ROTOWIRE_KEY_ENV) else "KEY_PRESENT"


WEB_ACQUIRE_LOCK_NAME = ".acquire.lock"     # under PC.ROTOWIRE_WEB_ROOT: serializes every RotoWire web acquisition
WEB_ACQUIRE_LOCK_WAIT_SEC = 300.0


def web_acquire_lock_path() -> Path:
    return Path(PC.ROTOWIRE_WEB_ROOT) / WEB_ACQUIRE_LOCK_NAME


def web_acquire(life: Life, lock_wait_s: float = WEB_ACQUIRE_LOCK_WAIT_SEC) -> dict:
    """ROTOWIRE_SOURCE=WEB: one authenticated web acquisition (snapshot + injury news) into the existing event store,
    right before the refresh forecast. Provider failures are recorded with reason codes, never raised: the existing
    freshness gate then fails the affected games closed.
    Narrow lock (never the CBB writer lock): the RotoWire web-acquisition lock (<ROTOWIRE_WEB_ROOT>/.acquire.lock,
    LOCK_EX) covers everything only an acquisition writes -- raw evidence + meta, acquisitions / news-window /
    news-item logs, the web identity maps + discrepancy / review logs, the session cookie file -- so an availability
    Phase A and the 08:30 light poll can never interleave. The event store (EventStore .lock) and the request ledger
    (<ledger>.lock) keep their own locks because the forecast / official tick read them."""
    from cbb_platform.prod import rotowire_feed as RW, rotowire_web_acquire as RWW
    client = life.rotowire_web_client or RWW.WebClient()
    try:
        if life.history_db is None:
            life.history_db = HX.resolve()
        ctx = RW.load_identity_context(life.state_root, life.history_db)
    except Exception as e:                               # noqa: BLE001 -- no roster: nothing can be resolved
        return {"status": "BLOCKED", "reason": f"NO_IDENTITY_CONTEXT ({type(e).__name__})"}
    lk = web_acquire_lock_path()
    lk.parent.mkdir(parents=True, exist_ok=True)
    fd = acquire_heavy_lock(str(lk), lock_wait_s, sleep=lambda s: time.sleep(min(s, 1.0)))   # generic bounded flock
    if fd is None:
        return {"status": "BLOCKED", "reason": f"WEB_ACQUIRE_LOCK_BUSY (> {lock_wait_s:.0f} s)", "at": life.now().isoformat()}
    try:
        # the same event store / request ledger forecast() and prod.run.daily read (PC paths follow CBB_PROD_ROOT)
        rep = RWW.acquire(client, ctx, store=RW.EventStore(PC.ROTOWIRE_ROOT), root=PC.ROTOWIRE_WEB_ROOT,
                          ledger_path=PC.ROTOWIRE_REQUEST_LEDGER, map_root=PC.ROTOWIRE_MAP_ROOT)
        recon = identity_reconciliation(life, ctx)        # read-only monitoring; written under this same lock
    finally:
        os.close(fd)
    out = {k: rep.get(k) for k in ("acquisition_id", "auth", "news_status", "snapshot_status", "news_rows",
                                   "snapshot_rows", "news_new_items", "news_events_new", "snapshot_events_new",
                                   "news_continuity", "news_window_overlap", "reasons", "warnings",
                                   "stale_identity_maps")}
    out["identity_reconciliation"] = recon
    out["at"] = life.now().isoformat()
    return out


def identity_reconciliation_dir(ops_root: Path) -> Path:
    return Path(ops_root) / "identity" / "curated_reconciliation"


def identity_reconciliation(life: Life, ctx) -> dict:
    """Curated player-state / roster-omission maintenance report after an acquisition (rotowire_player_states.reconcile):
    expiring / expired rows, team changes, rows contradicted by newer participation, unresolved records that became
    resolvable. READ-ONLY with respect to every curated table and the model: it never extends, edits or applies a row.
    Full report -> ops/identity/curated_reconciliation/latest.json (+ history.jsonl summary); returns the summary.
    Never raises (monitoring must not block an acquisition)."""
    import duckdb
    from cbb_platform.prod import roster_omissions as RO, rotowire_feed as RW, rotowire_player_states as PS
    try:
        T = life.now()
        ev = RW.EventStore(PC.ROTOWIRE_ROOT).frame()
        st = ST.current(life.state_root)
        con = duckdb.connect(str(st["increment_db"]), read_only=True)
        try:
            box = RW.box_lines(con)
        finally:
            con.close()
        rep = PS.reconcile(PS.load(), RO.load(), RW.player_state(ev, T), ctx.roster, box, T, names=PS.event_names(ev))
        d = identity_reconciliation_dir(life.ops_root)
        d.mkdir(parents=True, exist_ok=True)
        OS.write_json(d / "latest.json", rep)
        summ = {k: rep[k] for k in ("as_of", "curated_states", "unresolved_nonactive", "action_required", "counts")}
        summ["actions"] = rep["actions"][:40]
        OS.append_jsonl(d / "history.jsonl", [{k: v for k, v in summ.items() if k != "actions"}])
        return {"status": "OK", **summ}
    except Exception as e:                                # noqa: BLE001 -- monitoring never blocks an acquisition
        return {"status": "UNAVAILABLE", "reason": f"{type(e).__name__}: {str(e)[:160]}"}


POLL_HEALTH_WRITER_WAIT_SEC = 60.0      # the poll waits this long for the writer lock for its health merge ONLY


def poll_receipt_dir(ops_root: Path) -> Path:
    return Path(ops_root) / "availability_polls"


def latest_poll_receipts(ops_root: Path, day: date) -> dict:
    """{"availability_poll_HHMM": rec}: the newest (finished_at) immutable light-poll receipt of each window of ET `day`."""
    out: dict = {}
    d = poll_receipt_dir(ops_root)
    for p in sorted(d.glob(f"{day.isoformat()}-*.json")) if d.exists() else ():
        r = OS.read_json(p, None)
        if not isinstance(r, dict) or not r.get("window") or not r.get("finished_at"):
            continue
        k = f"availability_poll_{str(r['window']).replace(':', '')}"
        if k not in out or str(out[k]["finished_at"]) < str(r["finished_at"]):
            out[k] = r
    return out


def availability_poll(life: Life, window: str = ROTOWIRE_LIGHT_POLL_TIMES_ET[0], writer_lock: str | None = None,
                      health_wait_s: float = POLL_HEALTH_WRITER_WAIT_SEC) -> dict:
    """Light RotoWire availability poll: ONE web acquisition into the event store and nothing else -- never a
    forecast, fit, simulation, PMF or export (the next refresh / official tick consumes the events). Inert unless
    ROTOWIRE_SOURCE=WEB is ENABLED (session + PASS acceptance marker).

    writer_lock (the scheduled 08:30 unit, cbb-originator-run): the acquisition runs WITHOUT the CBB writer lock (narrow
    locks only: web_acquire's web-acquisition lock, the EventStore lock, the request-ledger lock -- exactly availability
    Phase A). 2026-11-26: the wrapper held the writer lock around the whole poll, so while the morning WALK_FORWARD stage
    held it (13:13-14:0xZ) the 08:30 poll waited 1500 s and exited 75 without requesting anything; the INITIAL forecast
    then read the previous night's events. The result is first persisted as an immutable receipt
    (<ops>/availability_polls/<ET date>-<HHMM>-*.json); the writer lock is then taken for at most health_wait_s ONLY to
    merge the health section (health() is a read-modify-write that relies on the writer lock). Busy -> the merge is
    deferred, never lost: every later health() write (always under the writer lock) folds in the newest receipt, and a
    receipt never replaces a newer section. writer_lock None (direct CLI / callers already holding it): health is
    written directly, as before."""
    if window not in ROTOWIRE_LIGHT_POLL_TIMES_ET:
        raise ValueError(f"light poll window {window!r} is not one of {ROTOWIRE_LIGHT_POLL_TIMES_ET}")
    day = et_date(life.now())
    st = rotowire_state(life)
    rec = {"lifecycle": "AVAILABILITY_POLL", "window": window, "rotowire_source": PC.rotowire_source(),
           "rotowire_refresh": st, "forecast": None, "started_at": life.now().isoformat(),
           "GLOBAL_WRITER_LOCK_HELD_DURING_WEB_ACQUIRE": "UNKNOWN_CALLER" if writer_lock is None else "NO"}
    if PC.rotowire_source() == "WEB" and st == "ENABLED":
        rec["rotowire_web_acquisition"] = web_acquire(life)
    else:
        rec["note"] = "no availability source enabled: nothing requested"
    rec["finished_at"] = life.now().isoformat()
    key = f"availability_poll_{window.replace(':', '')}"
    if writer_lock is None:
        health(life, day, **{key: rec})
        return rec
    stamp = life.now().strftime("%Y%m%dT%H%M%S%fZ")
    rp = poll_receipt_dir(life.ops_root) / f"{day.isoformat()}-{window.replace(':', '')}-{stamp}-{uuid.uuid4().hex[:6]}.json"
    if not OS.create_once(rp, rec):
        raise FileExistsError(f"poll receipt {rp} already exists (receipts are immutable)")
    rec["receipt"] = str(rp)
    Path(writer_lock).parent.mkdir(parents=True, exist_ok=True)
    fd = acquire_heavy_lock(str(writer_lock), health_wait_s, sleep=lambda s: time.sleep(min(s, 1.0)))   # bounded flock
    if fd is None:
        rec["health"] = "DEFERRED_WRITER_LOCK"           # folded in by the next health() write (latest_poll_receipts)
        return rec
    try:
        health(life, day)                                # folds in this receipt (and any newer one), under the lock
        rec["health"] = "MERGED"
    finally:
        os.close(fd)
    return rec


def refresh(life: Life, window: str) -> dict:
    acq = None
    if PC.rotowire_source() == "WEB" and rotowire_state(life) == "ENABLED":
        acq = web_acquire(life)
    rec = merge_passes(refresh_forecasts(life, window))
    out = {"lifecycle": "REFRESH", "window": window, "forecast": rec,
           "exports": _brief(exports_for(life, et_date(life.now()), historical="recovery"))}
    sec = {"rotowire_refresh": rec.get("rotowire_refresh"), "status": rec.get("status"), "note": rec.get("note"),
           "catchup": rec.get("catchup"),
           **({k: rec.get(k) for k in FORECAST_SUMMARY} if rec.get("status") == "FORECAST" else {})}
    if acq is not None:
        out["rotowire_web_acquisition"] = sec["rotowire_web_acquisition"] = acq
    health(life, et_date(life.now()), **{f"availability_{window.replace(':', '')}": sec}, exports=out["exports"])
    return out


# ============================================================================ availability refresh: Phase A / Phase B
# cbb_platform/availability_refresh.py orchestrates the scheduled 10:00 / 13:00 / 16:00 / 18:00 refresh as two processes:
#   Phase A  availability-acquire: the RotoWire acquisition ONLY, NEVER under the CBB writer lock (narrow locks:
#            web-acquisition lock, EventStore lock, request-ledger lock), budget CBB_AVAILABILITY_ACQUIRE_BUDGET_SEC,
#            one immutable receipt <ops_root>/availability_acquisitions/<refresh_id>.json. No forecast / RN.daily /
#            simulation / PMF / snapshot / export / ACTIVE change / fit.
#   Phase B  availability-publish: under the CBB writer lock -- forecast() (re-reads the promoted state, re-resolves
#            ACTIVE, re-reads the event store and prior snapshots; PMFs -> forecast_players -> snapshot.json -> index
#            LAST) -> exports -> health (with the receipt). Exactly the old refresh() minus its web_acquire() call.
ACQ_BUDGET_ENV = "CBB_AVAILABILITY_ACQUIRE_BUDGET_SEC"
ACQ_BUDGET_SEC = 300.0
ACQ_RECEIPT_MAX_AGE_SEC = 15 * 60
ACQ_COMPLETED, ACQ_BLOCKED, ACQ_NOT_ENABLED = "COMPLETED", "ACQUISITION_BLOCKED", "NOT_ENABLED"
ACQ_TIMEOUT, ACQ_FAILED = "ACQUISITION_TIMEOUT", "ACQUISITION_FAILED"
ACQ_PUBLISHABLE = (ACQ_COMPLETED, ACQ_BLOCKED, ACQ_NOT_ENABLED)   # what the old refresh() went on to forecast after
RECEIPT_FIELDS = ("REFRESH_ID", "WINDOW", "STARTED_AT", "FINISHED_AT", "STATUS", "ACQUISITION_ID", "AUTH",
                  "NEWS_STATUS", "SNAPSHOT_STATUS", "NEWS_ROWS", "SNAPSHOT_ROWS", "NEWS_NEW_ITEMS", "NEWS_EVENTS_NEW",
                  "SNAPSHOT_EVENTS_NEW", "NEWS_CONTINUITY", "NEWS_WINDOW_OVERLAP", "REASONS", "WARNINGS")


ACQ_REPORT_FIELDS = RECEIPT_FIELDS[5:]          # ACQUISITION_ID .. WARNINGS: copied from the web_acquire() report


class AcquireBudgetExceeded(BaseException):
    """The Phase A budget expired (SIGALRM). A BaseException so no provider `except Exception` can swallow it."""


def acquisition_receipt_path(ops_root: Path, refresh_id: str) -> Path:
    return Path(ops_root) / "availability_acquisitions" / f"{refresh_id}.json"


def availability_acquire(life: Life, window: str, refresh_id: str, budget_s: float | None = None) -> dict:
    """Phase A. Writes (atomically, write-once) and returns the receipt. Never raises for a provider problem, a
    timeout or an unexpected error: each is a STATUS the orchestrator reads (ACQUISITION_TIMEOUT / _FAILED -> no
    Phase B; the prior forecast and exports stand)."""
    if window not in ROTOWIRE_REFRESH_TIMES_ET:
        raise ValueError(f"refresh window {window!r} is not one of {ROTOWIRE_REFRESH_TIMES_ET}")
    path = acquisition_receipt_path(life.ops_root, refresh_id)
    if path.exists():
        raise FileExistsError(f"acquisition receipt {path} already exists (receipts are immutable)")
    budget = float(budget_s if budget_s is not None else os.environ.get(ACQ_BUDGET_ENV) or ACQ_BUDGET_SEC)
    rec = {k: None for k in RECEIPT_FIELDS}
    rec.update(REFRESH_ID=refresh_id, WINDOW=window, STARTED_AT=life.now().isoformat(), REASONS=[], WARNINGS=[],
               BUDGET_SEC=budget, GLOBAL_WRITER_LOCK_USED="NO", CODE_COMMIT=os.environ.get("CBB_CODE_COMMIT"),
               PID=os.getpid())
    armed = [True]

    def _expire():
        if armed[0]:
            raise AcquireBudgetExceeded()

    def _alarm(signum, frame):                           # never inside a complete-line append (OS.alarm_deferred)
        if armed[0] and not OS.defer_if_critical(_expire):
            _expire()

    prev = signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, budget)
    acq = None
    try:
        try:
            src, st = PC.rotowire_source(), rotowire_state(life)
            rec.update(ROTOWIRE_SOURCE=src, ROTOWIRE_REFRESH=st)
            if src == "WEB" and st == "ENABLED":
                acq = web_acquire(life, lock_wait_s=budget)
            armed[0] = False
        finally:
            armed[0] = False
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prev)
        if acq is None:
            rec["STATUS"] = ACQ_NOT_ENABLED
        elif acq.get("status") == "BLOCKED":
            rec.update(STATUS=ACQ_BLOCKED, REASONS=[acq.get("reason")])
        else:
            rec["STATUS"] = ACQ_COMPLETED
            for k in ACQ_REPORT_FIELDS:                      # provider fields only: never STATUS / ids / times
                if k.lower() in acq:
                    rec[k] = acq[k.lower()]
            rec["REASONS"], rec["WARNINGS"] = list(acq.get("reasons") or []), list(acq.get("warnings") or [])
        if acq is not None:
            from cbb_platform.prod import rotowire_feed as RW
            rec["EVENT_STORE_EVENTS_AFTER"] = len(RW.EventStore(PC.ROTOWIRE_ROOT).load())
    except AcquireBudgetExceeded:
        rec.update(STATUS=ACQ_TIMEOUT, REASONS=[f"ACQUISITION_TIMEOUT (> {budget:.0f} s budget)"])
    except Exception as e:                               # noqa: BLE001 -- recorded; the orchestrator skips Phase B
        rec.update(STATUS=ACQ_FAILED, REASONS=[f"ACQUISITION_FAILED ({type(e).__name__}: {str(e)[:200]})"])
    rec["ACQUISITION_REPORT"] = acq                      # verbatim web_acquire() result (the old refresh health section)
    rec["PUBLISHABLE"] = rec["STATUS"] in ACQ_PUBLISHABLE
    rec["FINISHED_AT"] = life.now().isoformat()
    if not OS.create_once(path, rec):
        raise FileExistsError(f"acquisition receipt {path} appeared concurrently (receipts are immutable)")
    return rec


class ReceiptRejected(RuntimeError):
    pass


def check_receipt(rcpt: dict, window: str, now: pd.Timestamp, max_age_s: float = ACQ_RECEIPT_MAX_AGE_SEC) -> float:
    """Raises ReceiptRejected unless the receipt is publishable, for this window and <= max_age_s old. Returns its age."""
    if rcpt.get("WINDOW") != window:
        raise ReceiptRejected(f"RECEIPT_WINDOW_MISMATCH ({rcpt.get('WINDOW')} != {window})")
    if rcpt.get("STATUS") not in ACQ_PUBLISHABLE:
        raise ReceiptRejected(f"RECEIPT_NOT_PUBLISHABLE ({rcpt.get('STATUS')})")
    age = (SH._utc(now) - SH._utc(rcpt["FINISHED_AT"])).total_seconds()
    if age > max_age_s or age < -60:
        raise ReceiptRejected(f"RECEIPT_STALE (age {age:.0f} s > {max_age_s:.0f} s)")
    return age


def availability_publish(life: Life, window: str, receipt_path: Path, lock_meta: dict | None = None, mark=None) -> dict:
    """Phase B. The caller holds the CBB writer lock. Everything mutable is (re-)read here, after the lock: forecast()
    reads the current promoted state, resolves ACTIVE now, and evaluates availability from the event store (which holds
    the Phase A events) against the prior snapshots. Identical to the old refresh() after its acquisition."""
    mark = mark or (lambda m: None)
    rcpt = json.loads(Path(receipt_path).read_text())
    age = check_receipt(rcpt, window, life.now())
    if rcpt.get("EVENT_STORE_EVENTS_AFTER") is not None:
        from cbb_platform.prod import rotowire_feed as RW
        n = len(RW.EventStore(PC.ROTOWIRE_ROOT).load())
        if n < int(rcpt["EVENT_STORE_EVENTS_AFTER"]):
            raise ReceiptRejected(f"EVENT_STORE_BEHIND_RECEIPT ({n} < {rcpt['EVENT_STORE_EVENTS_AFTER']})")
    rec = merge_passes(refresh_forecasts(life, window))
    mark("FORECAST_COMPLETE")
    out = {"lifecycle": "REFRESH", "window": window, "forecast": rec,
           "exports": _brief(exports_for(life, et_date(life.now()), historical="recovery"))}
    mark("EXPORTS_COMPLETE")
    sec = {"rotowire_refresh": rec.get("rotowire_refresh"), "status": rec.get("status"), "note": rec.get("note"),
           "catchup": rec.get("catchup"),
           **({k: rec.get(k) for k in FORECAST_SUMMARY} if rec.get("status") == "FORECAST" else {})}
    if rcpt.get("ACQUISITION_REPORT") is not None:
        out["rotowire_web_acquisition"] = sec["rotowire_web_acquisition"] = rcpt["ACQUISITION_REPORT"]
    sec["availability_acquisition"] = out["availability_acquisition"] = {
        "refresh_id": rcpt.get("REFRESH_ID"), "receipt": str(receipt_path), "status": rcpt.get("STATUS"),
        "started_at": rcpt.get("STARTED_AT"), "finished_at": rcpt.get("FINISHED_AT"), "receipt_age_sec": round(age, 1),
        **(lock_meta or {})}
    health(life, et_date(life.now()), **{f"availability_{window.replace(':', '')}": sec}, exports=out["exports"])
    return out


def exports_now(life: Life) -> dict:
    """Post-tick export (quote refresh): reprices nothing and fits nothing; rebuilds today's workbooks from the
    persisted evidence so a new official tick's priced offers appear on the provisional Board and freeze at cutoff."""
    out = {"lifecycle": "EXPORTS", "exports": _brief(exports_for(life, et_date(life.now())))}
    health(life, et_date(life.now()), exports=out["exports"])
    return out


def quotes(life: Life, dry_run: bool = False) -> dict:
    """10-minute quote scheduler wake (prod.quote_refresh): request only due games (tiered by time to cutoff), reprice
    the latest persisted PMF, rebuild today's Boards (provisional; frozen at the cutoff). Never fits or simulates."""
    from cbb_platform.prod import quote_refresh as QR
    ctx = SH.Ctx(ops_root=Path(life.ops_root), prod_root=Path(life.prod_root), history_db=life.history_db or HX.resolve(),
                 clock=life.clock)
    life.history_db = ctx.history_db
    rep = QR.run(ctx, dry_run=dry_run)
    out = {"lifecycle": "QUOTES", "quote_refresh": rep}
    day = et_date(life.now())
    gq = game_quotes_capture(life, day) if not dry_run else None
    waiter = None if dry_run else writer_priority_waiter(life)
    if waiter is not None:
        # An availability refresh is waiting for the writer lock to publish (Phase B = forecast + exports of the same
        # day under this same lock, minutes from now). Rebuilding the exports here would be redone by that Phase B and
        # only delays it (2026-11-20..26: every refresh waited 110-270 s behind a quote wake started the same second,
        # ~96% of an idle wake is this rebuild). The quote requests / repricing / game-line capture above still ran;
        # only the redundant rebuild is skipped; the prior workbooks stay valid (atomically replaced, never partial).
        out["exports_deferred"] = {"status": EXPORTS_DEFERRED, "refresh_id": waiter.get("refresh_id"),
                                   "window": waiter.get("window"), "at": life.now().isoformat()}
    elif not dry_run:
        out["exports"] = _brief(exports_for(life, day, historical="recovery"))   # cumulative reports: morning only
    h = OS.read_json(health_path(life, day), {}) or {}
    tot = h.get("quote_refresh_totals") or {"wakes": 0, "requests": 0, "credits": 0, "receipts": 0}
    tot = {"wakes": tot["wakes"] + 1, "requests": tot["requests"] + int(rep.get("requests", 0)),
           "credits": tot["credits"] + int(rep.get("credits", 0)), "receipts": tot["receipts"] + int(rep.get("receipts", 0) or 0),
           "exports_deferred": int(tot.get("exports_deferred", 0)) + ("exports_deferred" in out)}
    health(life, day, quote_refresh={k: rep.get(k) for k in ("refresh_id", "now", "status", "reason", "due_games",
                                                             "requests", "credits", "receipts", "refits_triggered")},
           quote_refresh_totals=tot, **({"exports": out["exports"]} if "exports" in out else {}),
           **({"exports_deferred": out["exports_deferred"]} if "exports_deferred" in out else {}),
           **({"game_quotes": gq} if gq else {}))
    return out


WRITER_PRIORITY = "cbb-originator.writer.priority"          # written by availability_refresh only while Phase B waits
WRITER_PRIORITY_MAX_AGE_SEC = 50 * 60                       # == cbb-originator-run CBB_PRIORITY_MAX_AGE_MIN (unit budget)
EXPORTS_DEFERRED = "DEFERRED_TO_AVAILABILITY_REFRESH"


def writer_priority_path(life: Life) -> Path:
    return _priority_path(Path(life.prod_root))


def _priority_path(prod_root: Path) -> Path:
    d = os.environ.get("CBB_LOCK_DIR")
    return (Path(d) if d else Path(prod_root).parent / "locks") / WRITER_PRIORITY


def writer_priority_waiter(life: Life) -> dict | None:
    """The waiting availability refresh ({pid, refresh_id, window, at}) when its priority marker is fresh and its
    process is alive (the same rule as the wrapper's tick yield); else None. Read-only; never touches the marker."""
    return priority_waiter_at(Path(life.prod_root))


def priority_waiter_at(prod_root: Path) -> dict | None:
    p = _priority_path(prod_root)
    try:
        txt, age = p.read_text(), time.time() - p.stat().st_mtime
    except OSError:
        return None
    kv = dict(ln.split("=", 1) for ln in txt.splitlines() if "=" in ln)
    if age > WRITER_PRIORITY_MAX_AGE_SEC or not kv.get("pid", "").isdigit():
        return None
    try:
        os.kill(int(kv["pid"]), 0)
    except ProcessLookupError:
        return None                                            # dead waiter: stale marker
    except PermissionError:
        pass                                                   # alive (another uid)
    return kv


GAME_QUOTES_FAR_MIN = 30          # bulk game-line capture cadence (3 credits, every listed game)
GAME_QUOTES_NEAR_MIN = 10         # within GAME_QUOTES_NEAR_WINDOW_MIN of any slate tip (close evidence)
GAME_QUOTES_NEAR_WINDOW_MIN = 60


def game_quotes_due(life: Life, day: date, now: pd.Timestamp) -> tuple[bool, bool]:
    """(due, extras): bulk capture every 30 min, every 10 min inside 60 min of a pending tip; team totals +
    alternates (per-event calls) at most hourly and on every near-tip capture."""
    p = game_quotes_plan(life, day, now)
    return p["due"], p["extras"]


def game_quotes_plan(life: Life, day: date, now: pd.Timestamp) -> dict:
    """{due, extras, near}: near = a pending slate tip within GAME_QUOTES_NEAR_WINDOW_MIN (close evidence needed)."""
    root = Path(life.ops_root) / "game_quotes" / day.isoformat()
    recs = sorted(root.glob("GQ*.json")) if root.exists() else []
    last = [json.loads(p.read_text()) for p in recs[-6:]]
    last_ok = [r for r in last if r.get("status") == "COMPLETE"]
    st = ST.current(life.state_root)
    sl = quote_slate(st, day, now) if st else pd.DataFrame()
    if not len(sl):
        return {"due": False, "extras": False, "near": False}
    near = bool(((sl["scheduled_tip_utc"] - now) <= pd.Timedelta(minutes=GAME_QUOTES_NEAR_WINDOW_MIN)).any())
    gap = pd.Timedelta(minutes=GAME_QUOTES_NEAR_MIN if near else GAME_QUOTES_FAR_MIN)
    t_last = pd.Timestamp(last_ok[-1]["at"]) if last_ok else None
    due = t_last is None or now - t_last >= gap - pd.Timedelta(seconds=30)
    ex_last = [pd.Timestamp(r["at"]) for r in last_ok if r.get("event_calls")]
    extras = near or not ex_last or now - ex_last[-1] >= pd.Timedelta(minutes=60)
    return {"due": due, "extras": extras, "near": near}


# The game-line capture writes ONLY its own append-only namespace (ops/game_quotes/<D>/<capture_id>.{parquet,json},
# atomically renamed; unique capture ids), the append-only odds request ledger (one line per write) and the raw cache
# (exclusive-create unique files). It never writes health, state, evaluations or exports. Its own narrow lock
# serialises captures (the normal quote wake under the writer lock and the close-only path below), so a capture can run
# while ANOTHER long CBB writer (availability Phase B, the morning chain, exports) holds the global writer lock.
GAME_QUOTES_LOCK = "cbb-originator.game-quotes.lock"
GAME_QUOTES_LOCK_WAIT_SEC = 120


def game_quotes_lock_path(life: Life) -> Path:
    d = os.environ.get("CBB_LOCK_DIR")
    return (Path(d) if d else Path(life.prod_root).parent / "locks") / GAME_QUOTES_LOCK


def _acquire(path: Path, wait_sec: float):
    """An open, exclusively flock'ed file handle, or None after wait_sec."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a")
    deadline = time.monotonic() + max(0.0, wait_sec)
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(0.5)


def game_close_capture(life: Life, wait_sec: float = GAME_QUOTES_LOCK_WAIT_SEC) -> dict:
    """Close-window game-line capture for a quote wake that found the CBB writer lock BUSY (cbb-originator-run tick).
    Captures only when the normal cadence says DUE and a pending tip is inside GAME_QUOTES_NEAR_WINDOW_MIN, so it
    never adds provider calls beyond the schedule: the wake's normal capture (after the writer lock) then finds it
    NOT_DUE. Under the narrow game-quotes lock only; never the writer lock. Never raises."""
    out = game_quotes_capture(life, et_date(life.now()), close_only=True, lock_wait_sec=wait_sec)
    return {"lifecycle": "GAME_CLOSE_CAPTURE", "game_quotes": out}


def game_quotes_capture(life: Life, day: date, close_only: bool = False,
                        lock_wait_sec: float = GAME_QUOTES_LOCK_WAIT_SEC) -> dict | None:
    """Release B (SHADOW) game-line capture: inside the quote wake (writer lock held) or, close_only, while another
    writer holds it (game_close_capture). Always under the narrow game-quotes lock. Never raises."""
    from cbb_platform.game import forecast as GF
    if GF.mode() != "SHADOW":
        return None
    now = life.now()
    try:
        lk = _acquire(game_quotes_lock_path(life), lock_wait_sec)
    except OSError as e:
        return {"status": "FAILED", "at": now.isoformat(), "error": f"GAME_QUOTES_LOCK: {type(e).__name__}: {e}"[:300]}
    if lk is None:
        return {"status": "SKIPPED_GAME_QUOTES_LOCK_BUSY", "at": now.isoformat(), "close_only": close_only}
    try:
        return _game_quotes_capture_locked(life, day, close_only)
    finally:
        lk.close()


def _game_quotes_capture_locked(life: Life, day: date, close_only: bool) -> dict:
    from cbb_platform.prod import game_quotes as GQ, matching as MT, odds_feed as OF
    now = life.now()
    try:
        plan = game_quotes_plan(life, day, now)
        due, extras = plan["due"], plan["extras"]
        if close_only and not plan["near"]:
            return {"status": "NOT_CLOSE_WINDOW", "at": now.isoformat(), "close_only": True}
        if not due:
            return {"status": "NOT_DUE", "at": now.isoformat(), **({"close_only": True} if close_only else {})}
        st = ST.current(life.state_root)
        sl = quote_slate(st, day, now).rename(columns={"scheduled_tip_utc": "start_time"})
        from cbb_platform.game import forecast as GFc
        sl["neutral_site"] = sl["canonical_game_id"].map(GFc.neutral_of(st["increment_db"], sl["canonical_game_id"]))
        sl["neutral_site"] = sl["neutral_site"].astype("boolean").fillna(False).astype(bool)
        ctx = SH.Ctx(ops_root=Path(life.ops_root), prod_root=Path(life.prod_root),
                     history_db=life.history_db or HX.resolve(), clock=life.clock)
        tidx = MT.team_index(SH.team_names(ctx, st), MT.odds_team_map())
        sess = GQ.GameSession("game_quotes", cache_root=Path(life.prod_root) / "cache" / "raw",
                              ledger_path=Path(life.prod_root) / "cache" / "odds_production_requests.jsonl",
                              clock=lambda: life.now().to_pydatetime())
        rec = GQ.capture(sess, now, sl, tidx, Path(life.ops_root) / "game_quotes", extras=extras,
                         mode="CLOSE_ONLY_WRITER_BUSY" if close_only else "QUOTE_WAKE")
        return {k: rec.get(k) for k in ("capture_id", "at", "status", "error", "events_matched", "event_calls", "rows",
                                        "games_with_quotes", "by_market", "unmatched", "mode")} | {
            "credits": (rec.get("session") or {}).get("credits_charged")}
    except Exception as e:                                   # noqa: BLE001 - shadow layer never breaks the wake
        return {"status": "FAILED", "at": now.isoformat(), "error": f"{type(e).__name__}: {str(e)[:300]}"}


def _brief(rep: dict) -> dict:
    return {k: {kk: v.get(kk) for kk in ("status", "path", "rows", "missing", "rewritten", "rows_with_valid_market",
                                         "rows_with_no_valid_market", "unique_player_stat_keys", "duplicate_keys",
                                         "GRADE_STATUS", "PERFORMANCE_STATUS", "verification", "graded_slate_date",
                                         "written", "games_frozen_now", "games", "games_with_market",
                                         "rows_with_market", "model_only_games", "quote_rows", "lineage", "results",
                                         "evaluations", "days", "reused", "recomputed_at", "reason", "last_status",
                                         "recovery_attempts") if kk in v}
            if isinstance(v, dict) else v
            for k, v in rep.items() if k in ("date", "boards", "distributions", "grades", "performance", "predicted_games",
                                             "raw_quote_rows", "evaluations", "prior_day_evaluations", "game_lines",
                                             "game_grades", "game_performance", "historical")}


def new_refresh_id(now) -> str:
    return "R" + SH._utc(now).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]


def _mark(name: str) -> None:
    import sys
    print(f"AVAILABILITY_MARK {name} {datetime.now().astimezone().isoformat(timespec='seconds')}", file=sys.stderr, flush=True)


def _stack_dumps(stack_file: Path | None, watchdog_sec: float | None) -> None:
    """faulthandler evidence: every thread's Python stack on SIGUSR1 (non-fatal, the orchestrator's early dump), on
    SIGABRT / a fatal signal (the orchestrator's watchdog abort), and -- a backstop if the orchestrator itself is gone --
    after watchdog_sec + 15 s (then exit). faulthandler's watchdog is a C thread: it fires even when the Python main
    thread is stuck inside a C call."""
    if stack_file is None:
        return
    import faulthandler
    import resource
    try:                                                     # the watchdog SIGABRT must never write a multi-GB core
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError):
        pass
    stack_file.parent.mkdir(parents=True, exist_ok=True)
    fh = open(stack_file, "a", buffering=1)
    _stack_dumps.fh = fh                                     # keep the file object alive for the process lifetime
    faulthandler.enable(file=fh, all_threads=True)
    faulthandler.register(signal.SIGUSR1, file=fh, all_threads=True, chain=False)
    if watchdog_sec:
        faulthandler.dump_traceback_later(float(watchdog_sec) + 15.0, exit=True, file=fh)


def _publish_cli(life: Life, a) -> dict:
    _stack_dumps(a.stack_file, a.watchdog_sec)
    rp = Path(a.receipt)
    if not rp.suffix == ".json":
        rp = acquisition_receipt_path(life.ops_root, a.receipt)
    if a.lock_fd is not None:
        try:                                                 # same open file description as the holder: succeeds
            fcntl.flock(a.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # only if the orchestrator really holds the lock
        except OSError:
            raise SystemExit("availability-publish: --lock-fd does not hold the CBB writer lock; refused")
        meta = json.loads(a.lock_meta) if a.lock_meta else {}
    else:
        wl = a.writer_lock or os.environ.get("CBB_WRITER_LOCK")
        if not wl:
            raise SystemExit("availability-publish needs --lock-fd or --writer-lock / CBB_WRITER_LOCK")
        t0 = time.monotonic()
        fd = acquire_heavy_lock(wl, 300.0, sleep=lambda x: time.sleep(min(x, 1.0)))
        if fd is None:
            print(json.dumps({"status": "DEFERRED_WRITER_LOCK", "window": a.window}))
            raise SystemExit(75)
        meta = {"phase_b_lock_acquired_at": datetime.now().astimezone().isoformat(),
                "phase_b_lock_wait_sec": round(time.monotonic() - t0, 1)}
    try:
        out = availability_publish(life, a.window, rp, lock_meta=meta, mark=_mark)
    except ReceiptRejected as e:
        out = {"status": "RECEIPT_REJECTED", "reason": str(e)}
        if a.result_file:
            OS.create_once(a.result_file, out)
        print(json.dumps(out))
        raise SystemExit(1)
    f = out.get("forecast") or {}
    res = {"status": "PUBLISHED", "window": a.window, "forecast_status": f.get("status"), "snapshot_id": f.get("snapshot_id"),
           "games": f.get("games"), "games_forecast": f.get("games_forecast"), "model_version": f.get("model_version"),
           "pmfs_persisted": f.get("pmfs_persisted"), "exports": out.get("exports")}
    if a.result_file:
        OS.create_once(a.result_file, res)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="cbb_platform.prod.lifecycle")
    ap.add_argument("--ops-root", type=Path, default=PC.OPS_ROOT)
    ap.add_argument("--prod-root", type=Path, default=PC.PROD_ROOT)
    ap.add_argument("--model-root", type=Path, default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    from cbb_platform.prod import morning_stages as MS
    ms = sub.add_parser("morning-stage")                   # one stage of the 07:00 chain (its own systemd unit)
    ms.add_argument("--stage", required=True, choices=sorted(MS.CLI_STAGES))
    ms.add_argument("--date", default=None)
    mf = sub.add_parser("morning-finalize")                # the stage unit's ExecStopPost (SERVICE_RESULT, cgroup peak)
    mf.add_argument("--stage", required=True, choices=sorted(MS.CLI_STAGES))
    mf.add_argument("--date", default=None)
    mr = sub.add_parser("morning-recover")                 # 08:00 ET: full state-machine recovery
    mr.add_argument("--date", default=None)
    mc = sub.add_parser("morning-reconcile")               # one-off: a pre-split morning killed after promotion
    mc.add_argument("--date", required=True)
    mc.add_argument("--missed-reason", required=True, choices=("MORNING_OOM_AFTER_PROMOTION",))
    mc.add_argument("--prep-evidence", required=True)
    r = sub.add_parser("refresh")
    r.add_argument("--window", required=True, choices=ROTOWIRE_REFRESH_TIMES_ET)
    ap_ = sub.add_parser("availability-poll")
    ap_.add_argument("--window", required=True, choices=ROTOWIRE_LIGHT_POLL_TIMES_ET)
    ap_.add_argument("--writer-lock", default=None, help="acquire WITHOUT this lock; take it (bounded) for the health merge only")
    f = sub.add_parser("forecast")
    f.add_argument("--window", default=INITIAL, choices=(INITIAL,) + ROTOWIRE_REFRESH_TIMES_ET)
    sub.add_parser("schedule")
    sub.add_parser("exports")
    qp = sub.add_parser("quotes")
    qp.add_argument("--dry-run", action="store_true")
    sub.add_parser("game-close-capture")                   # quote wake with the writer lock busy: close evidence only
    fw = sub.add_parser("features-warmup")
    fw.add_argument("--budget-min", type=float, default=None)
    aa = sub.add_parser("availability-acquire")             # Phase A (never the CBB writer lock)
    aa.add_argument("--window", required=True, choices=ROTOWIRE_REFRESH_TIMES_ET)
    aa.add_argument("--refresh-id", default=None)
    aa.add_argument("--budget-sec", type=float, default=None)
    aa.add_argument("--stack-file", type=Path, default=None)
    apb = sub.add_parser("availability-publish")            # Phase B (under the CBB writer lock)
    apb.add_argument("--window", required=True, choices=ROTOWIRE_REFRESH_TIMES_ET)
    apb.add_argument("--receipt", required=True, help="receipt path or refresh id")
    apb.add_argument("--lock-fd", type=int, default=None, help="inherited fd holding the CBB writer lock (orchestrator)")
    apb.add_argument("--writer-lock", default=None, help="standalone: take this writer lock (wait <= 300 s)")
    apb.add_argument("--stack-file", type=Path, default=None)
    apb.add_argument("--watchdog-sec", type=float, default=None)
    apb.add_argument("--result-file", type=Path, default=None)
    apb.add_argument("--lock-meta", default=None, help="JSON lock timing recorded in the health section")
    a = ap.parse_args(argv)
    from cbb_platform import duckdb_limits as DLM
    DLM.install()                                  # DuckDB memory cap + spill dir when configured (no-op otherwise)
    life = Life(ops_root=a.ops_root, prod_root=a.prod_root, model_root=a.model_root)
    day = date.fromisoformat(a.date) if getattr(a, "date", None) else et_date(life.now())
    if a.cmd == "morning-stage":
        code, out = MS.run_stage(life, day, MS.CLI_STAGES[a.stage])
        print(json.dumps(out, indent=1, default=str))
        raise SystemExit(code)
    if a.cmd == "morning-finalize":
        out = MS.finalize(life, day, MS.CLI_STAGES[a.stage])
    elif a.cmd == "morning-recover":
        out = MS.recover(life, day)
    elif a.cmd == "morning-reconcile":
        out = MS.reconcile_missed_morning(life, day, a.missed_reason, a.prep_evidence)
    elif a.cmd == "refresh":
        out = refresh(life, a.window)
    elif a.cmd == "availability-poll":
        out = availability_poll(life, a.window, writer_lock=a.writer_lock)
    elif a.cmd == "forecast":
        out = forecast(life, a.window)
    elif a.cmd == "exports":
        out = exports_now(life)
    elif a.cmd == "quotes":
        out = quotes(life, dry_run=a.dry_run)
    elif a.cmd == "game-close-capture":
        out = game_close_capture(life)
    elif a.cmd == "features-warmup":
        out = features_warmup(life, a.budget_min)
    elif a.cmd == "availability-acquire":
        _stack_dumps(a.stack_file, None)
        rid = a.refresh_id or new_refresh_id(life.now())
        out = availability_acquire(life, a.window, rid, a.budget_sec)
        print(json.dumps(out, indent=1, default=str))
        raise SystemExit(0 if out["PUBLISHABLE"] else 1)
    elif a.cmd == "availability-publish":
        out = _publish_cli(life, a)
    else:
        out = schedule_spec()
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
