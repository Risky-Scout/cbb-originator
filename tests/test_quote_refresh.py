"""Quote refresh cadence (prod/quote_refresh.py) + latest-observation Boards / frozen evaluations.

Discovery windows 08:30 10:00 11:00 12:00 13:30 15:30 17:30 19:30 ET for games with no supported market yet; once
PROP_DISCOVERED: every 30 min (> 120 min before the cutoff) / every 10 min (<= 120 min); nothing at or after
min(commence, cutoff). A quote change only REPRICES the latest persisted PMF (no refit, no walk-forward, no simulation).
Synthetic fixtures; no network, no credential."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import (config as PC, exports as EX, matching as MT, pmf_evidence as PE, pricing as PX,
                               quote_refresh as QR, run as RN, shadow_tick as SH, simulate as SM)

TIP = pd.Timestamp("2026-11-08T01:00:00Z")          # 20:00 ET on 2026-11-07
CUT = TIP - pd.Timedelta(hours=1)                    # official cutoff 00:00Z
DAY = "2026-11-07"

# Legacy test classification (11e736c -> this file):
#   test_tier_boundaries (60/30/10 min, T-6h start)  SUPERSEDED_CONTRACT -> new 30/10 min tiers + discovery windows
#   test_due_rate_limits_and_no_request_before_6h_or_after_cutoff  SUPERSEDED (6 h start) / VALID (nothing at or after
#       the cutoff, rate limit) -> test_due_rate_limits_discovered_game_and_nothing_after_cutoff
#   test_official_tick_snapshot_is_counted_in_advance  VALID_INVARIANT_TO_PRESERVE -> test_near_cadence_never_requests_
#       in_the_official_snapshot_slot
#   test_latest_observation_rule_keeps_single_official_tick_unchanged  VALID_INVARIANT_TO_PRESERVE (Board = the latest
#       pre-cutoff observation) -> test_boards_latest_observation_then_frozen_evaluation_never_replaced +
#       test_prod_best_offer.py::test_14
#   test_boards_provisional_then_frozen_latest_observation_never_replaced  VALID -> test_boards_latest_observation_then_
#       frozen_evaluation_never_replaced
#   test_reprice_uses_persisted_pmf_exactly_and_never_refits  VALID -> same name (QR.receipts_for_day)
#   test_zero_market_causes_are_distinct_never_generic / test_ingestion_receipt_*  VALID -> same names (status renamed
#       NO_SUPPORTED_PROP_MARKETS_POSTED; receipt extended with event discovery / credits / quota fields)



def T(minutes_before_cutoff: float) -> pd.Timestamp:
    return CUT - pd.Timedelta(minutes=minutes_before_cutoff)


# ---------------------------------------------------------------- cadence boundaries (exact, inclusive / exclusive)
@pytest.mark.parametrize("mins,name,iv", [
    (600, "REFRESH_FAR", 30), (121, "REFRESH_FAR", 30), (120, "REFRESH_NEAR", 10), (0.5, "REFRESH_NEAR", 10),
    (0, "AFTER_CUTOFF", None), (-10, "AFTER_CUTOFF", None)])
def test_tier_boundaries(mins, name, iv):
    assert QR.tier(CUT, T(mins)) == (name, iv)


def test_stop_is_min_of_commence_and_cutoff():
    early_tip = CUT - pd.Timedelta(minutes=20)                          # a tip moved before the legal cutoff
    assert QR.tier(CUT, T(30), commence=early_tip) == ("REFRESH_NEAR", 10)
    assert QR.tier(CUT, T(20), commence=early_tip) == ("AFTER_CUTOFF", None)
    assert QR.due(CUT, T(10), None, official_pending=False, commence=early_tip)[0] is False


def test_due_rate_limits_discovered_game_and_nothing_after_cutoff():
    assert QR.due(CUT, T(0), None)[0] is False and QR.due(CUT, T(-5), None)[0] is False
    assert QR.due(CUT, T(400), None)[0] is True
    assert QR.due(CUT, T(380), T(400))[0] is False                       # 20 min < 30 (far)
    assert QR.due(CUT, T(370), T(400) + pd.Timedelta(seconds=40))[0] is True   # slot grid: 30 min
    assert QR.due(CUT, T(115), T(120))[0] is False and QR.due(CUT, T(110), T(120))[0] is True   # near: 10 min
    assert QR.due(CUT, T(20), T(30), official_pending=False)[0] is True


@pytest.mark.parametrize("et,window", [("08:29", None), ("08:30", "08:30"), ("09:59", "08:30"), ("13:31", "13:30"),
                                       ("19:30", "19:30"), ("23:00", "19:30")])
def test_discovery_window_instants(et, window):
    now = pd.Timestamp(f"{DAY} {et}", tz="America/New_York")
    w = QR.discovery_window(now)
    assert (None if w is None else w.tz_convert("America/New_York").strftime("%H:%M")) == window


def test_undiscovered_game_is_rediscovered_once_per_window_only():
    cut = pd.Timestamp(f"{DAY} 21:00", tz="America/New_York").tz_convert("UTC")
    w = pd.Timestamp(f"{DAY} 10:00", tz="America/New_York").tz_convert("UTC")
    assert QR.due(cut, w - pd.Timedelta(minutes=5), None, discovered=False)[0] is True       # 08:30 window
    assert QR.due(cut, w + pd.Timedelta(minutes=5), None, discovered=False) == (True, QR.DISCOVERY, "DUE")
    ok, tier, why = QR.due(cut, w + pd.Timedelta(minutes=50), w + pd.Timedelta(minutes=1), discovered=False)
    assert ok is False and tier == QR.DISCOVERY and why.startswith("ALREADY_DISCOVERED_IN_WINDOW")
    early = pd.Timestamp(f"{DAY} 08:00", tz="America/New_York")
    assert QR.due(cut, early, None, discovered=False)[2] == "BEFORE_FIRST_DISCOVERY_WINDOW"


def test_quota_safety_threshold_stops_optional_polling_only():
    assert QR.due(CUT, T(400), None, quota_low=True) == (False, "REFRESH_FAR", QR.QUOTA_LOW)
    assert QR.due(CUT, T(400), None, discovered=False, quota_low=True)[2] == QR.QUOTA_LOW
    assert QR.due(CUT, T(20), T(40), official_pending=False, quota_low=True)[0] is True      # near-cutoff refresh runs
    assert isinstance(PC.ODDS_QUOTA_SAFETY_THRESHOLD, int) and PC.ODDS_QUOTA_SAFETY_THRESHOLD > 0


def test_near_cadence_never_requests_in_the_official_snapshot_slot():
    # official scoring slot = ceil(cutoff - 50 min) = T(50); the 10-min cadence requests at most once per slot
    assert QR.due(CUT, T(50) + pd.Timedelta(seconds=30), T(50) + pd.Timedelta(seconds=5), official_pending=False)[0] is False


# ---------------------------------------------------------------- one full day of scheduler wakes
class _Session:
    def __init__(self):
        self.entries = []
        self.event_commence = None
        self.quota_remaining = 4_000_000                                  # known: no listing call needed

    def get(self, *a, **k):
        raise AssertionError("no events listing needed: the event is already matched")


def _sim_day(tmp_path, monkeypatch, official=True, discovery="SUPPORTED_PLAYER_PROP_MARKETS_ADVERTISED", session_cls=None):
    ops = tmp_path / "ops"
    ctx = SH.Ctx(ops_root=ops, prod_root=tmp_path / "prod", history_db=tmp_path / "h.duckdb")
    sch = pd.DataFrame([{"canonical_game_id": "G-1", "scheduled_tip_utc": TIP, "cutoff": CUT, "game_universe": "DI_VS_DI",
                         "not_played": False, "home_points": np.nan, "game_date_et": DAY}])
    calls = []
    decided = {}
    monkeypatch.setattr(QR.ST, "current", lambda root: {"increment_db": "x", "manifest": {"source_cutoff": "x"}})
    monkeypatch.setattr(QR.SH, "_validation_state", lambda c, n: {"passed": True})
    monkeypatch.setattr(QR.SH, "schedule", lambda st: sch)
    monkeypatch.setattr(QR.SH, "decided", lambda c: decided)
    monkeypatch.setattr(QR.SL, "build", lambda *a, **k: pd.DataFrame({"canonical_game_id": ["G-1"], "start_time": [TIP]}))
    monkeypatch.setattr(QR.SH, "team_names", lambda c, st: pd.DataFrame())
    monkeypatch.setattr(QR.MT, "odds_team_map", lambda: None)
    monkeypatch.setattr(QR.MT, "team_index", lambda t, m: {})
    monkeypatch.setattr(QR.OF, "listing", lambda now, root: {"events": None, "received_at": now})
    monkeypatch.setattr(QR.OF, "match_events", lambda e, s, t: pd.DataFrame({"canonical_game_id": ["G-1"],
                                                                            "provider_event_id": ["E1"]}))
    monkeypatch.setattr(QR.OF, "event_commence_resolver", lambda *a: None)
    monkeypatch.setattr(QR, "latest_pmf_source", lambda *a: {"kind": "FORECAST_SNAPSHOT", "id": "F1"})
    made = []

    def factory(c, stage, max_credits=None):
        made.append((session_cls or _Session)())                          # one session per wake (as production)
        return made[-1]
    monkeypatch.setattr(QR.SH, "_session", factory)

    def collect(session, eids, out):
        t = clock["now"]
        calls.append(t)
        e = {"endpoint": "event_odds", "params": {"eventId": eids[0]}, "status": "FETCHED",
             "received_at": t.isoformat(), "cost": 7, "response_sha256": "s"}
        session.entries.append(e)
        p = tmp_path / "coll" / f"E1_{t.strftime('%H%M')}.json"          # a collection file as odds_feed.collect writes
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"collector_received_at": t.isoformat(), "events": [{"id": eids[0], "bookmakers": []}],
                                 "market_discovery": {"status": discovery},
                                 "requests": {"event_markets": {**e, "endpoint": "event_markets", "cost": 1},
                                              "event_odds": e}}))
        return [p]
    monkeypatch.setattr(QR.OF, "collect", collect)
    monkeypatch.setattr(QR, "reprice", lambda *a, **k: {"receipts": 0, "status": "NO_MATCHED_VALID_QUOTE"})
    clock = {"now": None}
    ctx.clock = lambda: clock["now"]
    t = T(420)
    while t <= CUT + pd.Timedelta(minutes=60):
        clock["now"] = t + pd.Timedelta(seconds=7)                    # timer jitter inside the slot
        if official and not decided and t >= (CUT - pd.Timedelta(minutes=PC.SCORE_LEAD_MINUTES)).ceil("10min"):
            (ops / "registry").mkdir(parents=True, exist_ok=True)     # the official tick buys ONE snapshot
            with (ops / "registry" / "quote_snapshots.jsonl").open("a") as f:
                f.write(json.dumps({"game_id": "G-1", "event_id": "E1", "status": "LIVE",
                                    "received_at": clock["now"].isoformat()}) + "\n")
            calls.append(("OFFICIAL", clock["now"]))
            decided["G-1"] = {"status": "PREDICTED"}
        QR.run(ctx)
        t += pd.Timedelta(minutes=10)
    return calls, ops


def test_full_day_request_spacing_by_tier_and_zero_after_cutoff(tmp_path, monkeypatch):
    calls, ops = _sim_day(tmp_path, monkeypatch)
    times = [(c[1], "OFFICIAL") if isinstance(c, tuple) else (c, "REFRESH") for c in calls]
    assert all(t < CUT for t, _ in times)                                 # nothing at / after the cutoff
    refresh = [t for t, k in times if k == "REFRESH"]
    first = refresh[0]
    assert QR.discovery_window(first) is not None and first - QR.discovery_window(first) < pd.Timedelta(minutes=10)
    for (a, _), (b, _) in zip(times[1:], times[2:]):                      # after discovery: spacing >= cadence of b
        iv = QR.tier(CUT, b)[1]
        assert QR.slot(b) - QR.slot(a) >= pd.Timedelta(minutes=iv), (a, b)
    tiers = pd.Series([QR.tier(CUT, t)[0] for t in refresh[1:]]).value_counts().to_dict()
    assert set(tiers) == {"REFRESH_FAR", "REFRESH_NEAR"}
    near = [t for t in refresh if QR.tier(CUT, t)[0] == "REFRESH_NEAR"]
    assert min(b - a for a, b in zip(near, near[1:])) >= pd.Timedelta(minutes=10)
    far = [t for t in refresh[1:] if QR.tier(CUT, t)[0] == "REFRESH_FAR"]
    assert min(b - a for a, b in zip(far, far[1:])) >= pd.Timedelta(minutes=30)
    assert sum(1 for _, k in times if k == "OFFICIAL") == 1
    req = [json.loads(l) for l in (ops / "quotes" / "refresh_requests.jsonl").read_text().splitlines()]
    assert len(req) == len(refresh) and req[0]["tier"] == QR.DISCOVERY
    last = json.loads((ops / "quotes" / "last_request.json").read_text())
    assert last["G-1"]["last_success_at"] == req[-1]["received_at"]
    em = [json.loads(l) for l in (ops / "quotes" / QR.EVENT_MAP_FILE).read_text().splitlines()]
    assert em == [{"game_id": "G-1", "event_id": "E1", "first_matched_at": em[0]["first_matched_at"],
                   "matched_on": "HOME_AWAY_COMMENCE"}]                   # persisted once


def test_unknown_quota_triggers_the_free_events_listing_before_any_paid_call(tmp_path, monkeypatch):
    """QA 2026-11-18: a wake whose cached listing was fresh made no events call, the session never learned the quota
    headers and every paid call was refused ("quota None unknown"). The free listing now runs first in that case."""
    seen = []

    class Fresh(_Session):
        def __init__(self):
            super().__init__()
            self.quota_remaining = None

        def get(self, endpoint, *a, **k):
            seen.append(endpoint)
            self.quota_remaining = 4_000_000
            return {}
    calls, _ = _sim_day(tmp_path, monkeypatch, session_cls=Fresh)
    refresh = [c for c in calls if not isinstance(c, tuple)]
    assert refresh and len(seen) == len(refresh) and set(seen) == {"events"}     # one free listing per paying wake


def test_failed_attempt_does_not_consume_the_discovery_window(tmp_path):
    """QA 2026-11-18: a locally refused attempt (quota unknown) was recorded FAILED and blocked the 17:30 ET window."""
    ops = tmp_path / "ops"
    (ops / "quotes").mkdir(parents=True)
    rows = [{"game_id": "G", "requested_at": "2026-11-17T22:31:00+00:00", "status": "FAILED"},
            {"game_id": "H", "requested_at": "2026-11-17T22:31:00+00:00", "status": "BUDGET_EXHAUSTED"},
            {"game_id": "K", "requested_at": "2026-11-17T22:31:00+00:00", "received_at": "2026-11-17T22:31:01+00:00",
             "status": "NO_PROP_QUOTES", "discovery_status": "NO_SUPPORTED_PROP_MARKETS_POSTED"}]
    (ops / "quotes" / "refresh_requests.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    last = QR.last_requests(ops)
    assert set(last) == {"K"}
    now = pd.Timestamp("2026-11-17T22:40:00Z")
    cut = pd.Timestamp("2026-11-18T01:00:00Z")
    assert QR.due(cut, now, last.get("G"), discovered=False)[0] is True
    assert QR.due(cut, now, last.get("K"), discovered=False)[0] is False


def test_zero_prop_game_is_requested_only_at_discovery_windows(tmp_path, monkeypatch):
    calls, ops = _sim_day(tmp_path, monkeypatch, official=False, discovery="NO_SUPPORTED_PROP_MARKETS_POSTED")
    et = [pd.Timestamp(c).tz_convert("America/New_York").strftime("%H:%M") for c in calls if not isinstance(c, tuple)]
    assert et == ["12:00", "13:30", "15:30", "17:30"]                       # windows before the 19:00 ET cutoff
    assert all(pd.Timestamp(c) < CUT for c in calls if not isinstance(c, tuple))


# ---------------------------------------------------------------- reprice: persisted PMF x real quote, no model work
def _pmf(lam, k=60):
    from math import exp, lgamma, log
    p = np.array([exp(-lam + i * log(lam) - lgamma(i + 1)) for i in range(k)])
    p[-1] = max(0.0, 1.0 - p[:-1].sum())
    return p


def _snapshot(ops: Path, sid: str, aso: pd.Timestamp, lam: float) -> Path:
    d = ops / "forecasts" / DAY / sid
    pmf = _pmf(lam)
    df = pd.DataFrame({"prediction_receipt_id": f"rx-{sid}", "game_id": "G-1", "player_id": "P-1", "team_id": "T-H",
                       "stat": "PTS", "prediction_as_of": aso.isoformat(), "model_version": "MV-TEST",
                       "outcome": np.arange(len(pmf)), "probability": pmf, "mean": float((np.arange(len(pmf)) * pmf).sum()),
                       "run_id": f"R-{sid}", "method": "JM1_FINAL", "game_label": "Away U @ Home U 2026-11-07",
                       "player_label": "John Smith"})
    PE.write(d / PE.FILE, df)
    pd.DataFrame([{"game_id": "G-1", "team_id": "T-H", "player_id": "P-1", "min_mu": 31.0, "min_sigma": 4.0, "p_play": 0.98,
                   "role_diagnostic": "TOP5", "cold_start_class": "WARM"}]).to_parquet(d / "forecast_players.parquet")
    with (ops / "forecasts" / "index.jsonl").open("a") as f:
        f.write(json.dumps({"snapshot_id": sid, "slate_date": DAY, "status": "FORECAST", "games": ["G-1"],
                            "prediction_as_of": aso.isoformat(), "cutoffs": {"G-1": CUT.isoformat()}}) + "\n")
    return d / PE.FILE


def _collection(root: Path, now: pd.Timestamp, line: float, over: int, under: int, book="fanduel",
                received: pd.Timestamp | None = None) -> Path:
    upd = (now - pd.Timedelta(minutes=3)).isoformat()
    ev = {"id": "E1", "home_team": "Home U", "away_team": "Away U", "commence_time": TIP.isoformat(),
          "collector_received_at": (received if received is not None else now - pd.Timedelta(minutes=1)).isoformat(),
          "bookmakers": [{"key": book, "title": book, "last_update": upd, "markets": [
              {"key": "player_points", "last_update": upd, "outcomes": [
                  {"name": "Over", "description": "John Smith", "price": over, "point": line},
                  {"name": "Under", "description": "John Smith", "price": under, "point": line}]}]}]}
    p = root / f"E1_{now.strftime('%H%M%S')}.json"
    root.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"label": "LIVE", "provider": "the-odds-api", "collector_received_at": ev["collector_received_at"],
                             "events": [ev]}))
    return p


GAME = {"canonical_game_id": "G-1", "scheduled_tip_utc": TIP, "cutoff": CUT, "game_date_et": DAY}
SLATE = pd.DataFrame([{"canonical_game_id": "G-1", "start_time": TIP, "home_team_id": "T-H", "away_team_id": "T-A",
                       "neutral_site": False}])
TIDX = MT.team_index(pd.DataFrame([{"canonical_team_id": "T-H", "school": "Home U", "display_name": "Home U", "mascot": None},
                                   {"canonical_team_id": "T-A", "school": "Away U", "display_name": "Away U", "mascot": None}]),
                     None)


def _no_model_work(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a quote refresh may never refit / walk-forward / simulate")
    from cbb_platform.walkforward import daily as WD, fit as WF
    for mod, name in ((SM, "simulate_game"), (RN, "daily"), (WD, "morning"), (WF, "history")):
        monkeypatch.setattr(mod, name, boom)


def test_reprice_uses_persisted_pmf_exactly_and_never_refits(tmp_path, monkeypatch):
    _no_model_work(monkeypatch)
    ops = tmp_path / "ops"
    f = _snapshot(ops, "F1", T(400), 15.0)
    before = PE.sha256(f)
    now = T(200)
    src = QR.latest_pmf_source(ops, "G-1", CUT, now)
    assert src["id"] == "F1"
    col = _collection(tmp_path / "col", now, 14.5, -115, -105)
    out = QR.reprice(ops, GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T6H_T2H", "event_id": "E1",
                                                                   "response_sha256": "abc"})
    assert out["status"] == "REPRICED" and out["receipts"] == 2
    rr = QR.receipts_for_day(ops, DAY)
    pr = PX.price_line(_pmf(15.0), 14.5)
    o = rr[rr["side"] == "OVER"].iloc[0]
    assert o["p_over"] == pr["p_over"] and o["p_side_nonpush"] == pr["p_over"] / pr["p_nonpush"]
    assert o["model_edge"] == PX.expected_value(pr["p_over"], pr["p_under"], 1 + 100 / 115)
    assert (o["pmf_source_id"], o["pmf_prediction_receipt_id"], o["quote_response_sha256"]) == ("F1", "rx-F1", "abc")
    assert o["cutoff_utc"] == CUT.isoformat() and o["sportsbook"] == "fanduel" and o["line"] == 14.5
    assert PE.sha256(f) == before                                          # the PMF is never rewritten
    assert EX.REFRESH_RECEIPTS == QR.REFRESH_FILE


def test_quote_received_during_the_run_is_priced_at_receipt_not_suppressed(tmp_path, monkeypatch):
    """Regression (2026-11-12 certification FAIL, production QUOTE_INTEGRATION_UNVALIDATED since): the run's clock is
    read BEFORE the request, so every real quote arrives a few seconds AFTER `now`. Freshness measured at `now` marked
    all of them POST_CUTOFF_QUOTE and nothing was ever priced. The pricing instant is the receipt instant."""
    _no_model_work(monkeypatch)
    ops = tmp_path / "ops"
    _snapshot(ops, "F1", T(400), 15.0)
    now = T(200)
    src = QR.latest_pmf_source(ops, "G-1", CUT, now)
    rx = now + pd.Timedelta(seconds=4)                                     # the provider answered 4 s into the run
    col = _collection(tmp_path / "col", now, 14.5, -115, -105, received=rx)
    out, bodies, q = QR.price_collection(GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T6H_T2H", "event_id": "E1"})
    assert out["status"] == "REPRICED" and out["receipts"] == 2 and out["post_cutoff_quotes"] == 0
    assert (q["quote_status"] == "VALID").all() and out["priced_at"] == rx.isoformat()
    assert {b["priced_at"] for b in bodies} == {rx.isoformat()}
    assert {b["prediction_as_of"] for b in bodies} <= {T(400).isoformat(), str(T(400))}    # PMF predates the quote
    assert out["player_quotes_matched"] == 2 and out["player_quotes_unmatched"] == 0


def test_quote_received_at_or_after_the_official_cutoff_is_never_priced(tmp_path, monkeypatch):
    _no_model_work(monkeypatch)
    ops = tmp_path / "ops"
    _snapshot(ops, "F1", T(400), 15.0)
    now = T(1)
    src = QR.latest_pmf_source(ops, "G-1", CUT, now)
    for rx in (CUT, CUT + pd.Timedelta(seconds=1)):                         # before tip, but at / after the cutoff
        col = _collection(tmp_path / f"col{rx.second}", now, 14.5, -115, -105, received=rx)
        out, bodies, q = QR.price_collection(GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T30M_CUTOFF", "event_id": "E1"})
        assert not bodies and out["status"] == "NO_MATCHED_VALID_QUOTE" and out["post_cutoff_quotes"] == 2
        assert set(q["suppression_reason"]) == {"POST_CUTOFF_QUOTE"}
        assert QR.zero_market_cause({"due": True, "result": out}, {"discovery_status": "SUPPORTED_PLAYER_PROP_MARKETS_ADVERTISED"}) \
            == "CUTOFF_PASSED"


@pytest.mark.parametrize("row,req,cause", [
    ({"due": False, "reason": "NO_MATCHED_ODDS_EVENT"}, None, "EVENT_MAPPING_FAILURE"),
    ({"due": True, "result": "FAILED"}, {"status": "FAILED"}, "API_ERROR"),
    ({"due": True, "result": "BUDGET_EXHAUSTED"}, {"status": "BUDGET_EXHAUSTED"}, "API_ERROR"),
    ({"due": True, "result": {"receipts": 0, "prop_quote_rows": 0}}, {"discovery_status": "NO_SUPPORTED_PROP_MARKETS_POSTED"},
     "NO_SUPPORTED_PROP_MARKETS_POSTED"),
    ({"due": True, "result": {"receipts": 0, "prop_quote_rows": 6, "quote_parse_errors": 6}}, {}, "QUOTE_PARSE_ERROR"),
    ({"due": True, "result": {"receipts": 0, "prop_quote_rows": 6, "player_quotes_matched": 0}}, {}, "PLAYER_MAPPING_FAILURE"),
    ({"due": True, "result": {"receipts": 0, "prop_quote_rows": 6, "player_quotes_matched": 6, "post_cutoff_quotes": 6}}, {},
     "CUTOFF_PASSED"),
    ({"due": True, "result": {"receipts": 4, "prop_quote_rows": 6}}, {}, "MARKETS_PRICED"),
])
def test_zero_market_causes_are_distinct_never_generic(row, req, cause):
    assert QR.zero_market_cause(row, req) == cause
    assert set(QR.ZERO_MARKET_CAUSES) == {"NO_SUPPORTED_PROP_MARKETS_POSTED", "EVENT_MAPPING_FAILURE", "PLAYER_MAPPING_FAILURE",
                                          "API_ERROR", "QUOTE_PARSE_ERROR", "CUTOFF_PASSED"}


def test_ingestion_receipt_reports_every_diagnostic_and_accumulates_daily_credits(tmp_path):
    ops = tmp_path / "ops"

    class S:
        quota_used, quota_remaining = 120, 4_999_880
    rep = {"refresh_id": "Q1", "games": [
        {"game_id": "G-1", "due": True, "result": {"receipts": 2, "prop_quote_rows": 4, "player_quotes_matched": 3,
                                                   "player_quotes_unmatched": 1, "unmatched_players": ["Jon Doe"]}},
        {"game_id": "G-2", "due": True, "result": {"receipts": 0, "prop_quote_rows": 0}},
        {"game_id": "G-3", "due": False, "reason": "NO_MATCHED_ODDS_EVENT"}]}
    reqs = [{"game_id": "G-1", "markets_status": "FETCHED", "odds_status": "FETCHED", "credits": 4, "quota_last": 3,
             "discovery_status": "SUPPORTED_PLAYER_PROP_MARKETS_ADVERTISED", "books_observed": ["draftkings", "fanduel"],
             "markets_observed": ["player_points"]},
            {"game_id": "G-2", "markets_status": "FETCHED", "odds_status": None, "credits": 1,
             "discovery_status": "NO_SUPPORTED_PROP_MARKETS_POSTED", "books_observed": [], "markets_observed": []}]
    now = T(200)
    r = QR.ingestion_receipt(ops, rep, reqs, 40, {"G-1": "E1", "G-2": "E2"}, S(), now)
    want = {"events_discovered": 40, "canonical_games_matched": 2, "unmatched_games": ["G-3"], "market_discovery_calls": 2,
            "games_with_supported_props": 1, "games_with_zero_supported_props": 1, "event_odds_calls": 1,
            "quote_rows_returned": 4, "player_quotes_matched": 3, "player_quotes_unmatched": 1,
            "unmatched_players": ["Jon Doe"], "books_observed": ["draftkings", "fanduel"], "markets_observed": ["player_points"],
            "quota_used": 120, "quota_remaining": 4_999_880, "quota_last": 3, "credits_this_run": 5, "credits_today": 5,
            "game_causes": {"G-1": "MARKETS_PRICED", "G-2": "NO_SUPPORTED_PROP_MARKETS_POSTED", "G-3": "EVENT_MAPPING_FAILURE"},
            "BOARD_MARKET_CAUSE": "MARKETS_PRICED", "bookmakers_requested": list(PC.ODDS_BOOKMAKERS)}
    assert {k: r[k] for k in want} == want
    r2 = QR.ingestion_receipt(ops, {**rep, "games": rep["games"][1:]}, reqs[1:], 40, {"G-2": "E2"}, S(), now)
    assert r2["credits_today"] == 6 and r2["BOARD_MARKET_CAUSE"] == ["EVENT_MAPPING_FAILURE", "NO_SUPPORTED_PROP_MARKETS_POSTED"]
    lines = (ops / "quotes" / DAY / QR.INGESTION_FILE).read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["record_type"] == "QUOTE_INGESTION_RECEIPT"


def test_latest_pmf_is_used_and_post_cutoff_snapshot_ignored(tmp_path):
    ops = tmp_path / "ops"
    _snapshot(ops, "F1", T(400), 15.0)
    _snapshot(ops, "F2", T(250), 16.0)
    _snapshot(ops, "F3", CUT + pd.Timedelta(minutes=5), 18.0)
    assert QR.latest_pmf_source(ops, "G-1", CUT, T(300))["id"] == "F1"
    assert QR.latest_pmf_source(ops, "G-1", CUT, T(100))["id"] == "F2"
    assert QR.latest_pmf_source(ops, "G-1", CUT, CUT + pd.Timedelta(hours=1))["id"] == "F2"


def _boards(ops, out, now):
    return EX.daily(DAY, ops_root=ops, runs_root=out / "runs", out_root=out / "x", history_db=None, state_root=None,
                    now=now)


def _board_line(rep):
    """(best market line, market status, consensus line) of the single Full Board row, read right after this export."""
    from cbb_platform.prod import market_exports as MX
    rows = EX.read_xlsx(Path(rep["boards"]["path"]))["Full Board"]["rows"][1:]
    assert len(rows) == 1
    col = {c: i for i, c in enumerate(MX.BOARD_COLS)}
    return rows[0][col["Best Market Line"]], rows[0][col["Market Status"]], rows[0][col["Consensus Line"]]


def test_boards_latest_observation_then_frozen_evaluation_never_replaced(tmp_path, monkeypatch):
    from cbb_platform.prod import market_exports as MX
    _no_model_work(monkeypatch)
    ops = tmp_path / "ops"
    _snapshot(ops, "F1", T(400), 15.0)
    src = QR.latest_pmf_source(ops, "G-1", CUT, T(300))
    QR.reprice(ops, GAME, src, _collection(tmp_path / "c", T(300), 12.5, 150, -190), SLATE, TIDX, T(300), "Q1",
               {"tier": "REFRESH_FAR", "event_id": "E1"})
    r1 = _boards(ops, tmp_path, T(299))
    lines = [_board_line(r1)]
    assert r1["boards"]["status"] == "WRITTEN" and r1["evaluations"]["written"] == 0      # before the cutoff: not frozen
    QR.reprice(ops, GAME, src, _collection(tmp_path / "c", T(20), 16.5, -110, -110), SLATE, TIDX, T(20), "Q2",
               {"tier": "REFRESH_NEAR", "event_id": "E1"})
    r2 = _boards(ops, tmp_path, T(19))
    lines.append(_board_line(r2))
    assert not MX.eval_path(ops, DAY).exists()
    # at the cutoff: frozen from the latest PRE-cutoff observation; a later (post-cutoff) one can never replace it
    r3 = _boards(ops, tmp_path, CUT)
    assert r3["evaluations"]["written"] == 1 and r3["evaluations"]["games_frozen_now"] == 1
    QR.reprice(ops, GAME, src, _collection(tmp_path / "c", CUT + pd.Timedelta(minutes=10), 10.5, 400, -900), SLATE, TIDX,
               CUT + pd.Timedelta(minutes=10), "Q3", {"tier": "AFTER", "event_id": "E1"})
    r4 = _boards(ops, tmp_path, CUT + pd.Timedelta(minutes=11))
    lines.append(_board_line(r4))
    ev, games = MX.load_evaluations(MX.eval_path(ops, DAY))
    assert len(ev) == 1 and list(games) == ["G-1"] and r4["evaluations"]["written"] == 0
    e = next(iter(ev.values()))
    obs = [json.loads(l) for l in (ops / "quotes" / DAY / "observations.jsonl").read_text().splitlines()]
    assert [o["source"] for o in obs] == ["QUOTE_REFRESH"] * 3 and all(o["rows"] > 0 for o in obs)
    # the decision = the first observation after the PMF (T-300, 12.5); the Board meanwhile shows the latest pre-cutoff
    assert e["line"] == 12.5 and e["entry_received_at"] == obs[0]["received_at"]
    assert [x[:2] for x in lines] == [(12.5, "VALID_MARKET"), (16.5, "VALID_MARKET"), (16.5, "VALID_MARKET")]
    # the close (<= min(commence, cutoff), <= 60 min stale) is the T-20 observation, never the post-cutoff one
    row = MX.graded_row(e, {}, MX.Observations(ops, DAY), CUT + pd.Timedelta(hours=3))
    assert row["close_ts"] == obs[1]["received_at"] and row["close_line"] == 16.5 and row["raw_line_movement"] == 4.0
    assert row["clv_status"] == "LINE_MOVED" and row["probability_clv"] is None
    assert row["result"] == "PENDING"
    assert r4["boards"]["rewritten"] is False and r4["distributions"]["rewritten"] is False




def _renamed(col: Path, name: str) -> Path:
    col.write_text(col.read_text().replace('"John Smith"', json.dumps(name)))
    return col


def test_scheduled_reprice_matches_every_exact_alias_of_the_forecast_player(tmp_path, monkeypatch):
    """2026-12-21: the refresh path matched quotes only against the ONE stored player_label, so a player the books quote
    under another exact name (LSU 'Mo Dioubate', stored 'Mouhamed Dioubate') was UNMATCHED all day. Aliases of players
    already in the persisted forecast now count; nothing else changes."""
    _no_model_work(monkeypatch)
    ops = tmp_path / "ops"
    _snapshot(ops, "F1", T(400), 15.0)
    now = T(200)
    src = QR.latest_pmf_source(ops, "G-1", CUT, now)
    al = {"P-1": {"John Smith", "Johnny Smith"}, "P-OTHER": {"Johnny Smith"}}   # P-OTHER not in this forecast: ignored
    for quoted in ("Johnny Smith", "John Smith"):
        col = _renamed(_collection(tmp_path / quoted.replace(" ", ""), now, 14.5, -115, -105), quoted)
        out, bodies, q = QR.price_collection(GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T6H_T2H", "event_id": "E1"}, al)
        assert out["player_quotes_matched"] == 2 and out["player_quotes_unmatched"] == 0, quoted
        assert set(q["canonical_player_id"]) == {"P-1"} and out["receipts"] == 2
    col = _renamed(_collection(tmp_path / "noalias", now, 14.5, -115, -105), "Johnny Smith")
    out, _, q = QR.price_collection(GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T6H_T2H", "event_id": "E1"})
    assert out["player_quotes_unmatched"] == 2                                   # the defect without aliases
    col = _renamed(_collection(tmp_path / "fuzzy", now, 14.5, -115, -105), "Jon Smith")
    out, _, _ = QR.price_collection(GAME, src, col, SLATE, TIDX, now, "Q1", {"tier": "T6H_T2H", "event_id": "E1"}, al)
    assert out["player_quotes_unmatched"] == 2                                   # never fuzzy


def test_expand_candidates_keeps_ambiguity_strict():
    c = pd.DataFrame([{"game_id": "G1", "team_id": "T1", "player_id": "P-a", "display_name": "Mouhamed Dioubate"},
                      {"game_id": "G1", "team_id": "T2", "player_id": "P-b", "display_name": "Mo Diop"}])
    al = {"P-a": {"Mouhamed Dioubate", "Mo Dioubate"}, "P-b": {"Mo Diop", "Mo Dioubate"}}   # alias collision in-game
    x = RN.expand_candidates(c, al)
    assert sorted(x.loc[x.player_id == "P-a", "display_name"]) == ["Mo Dioubate", "Mouhamed Dioubate"]
    q = pd.DataFrame({"quote_status": "VALID", "canonical_game_id": "G1", "suppression_reason": None,
                      "provider_player_name": ["Mo Dioubate", "Mouhamed Dioubate", "Mo Diop"]})
    m = MT.match_players(q, x, None)
    assert list(m["suppression_reason"].fillna("")) == ["AMBIGUOUS_PLAYER", "", ""]
    assert list(m["canonical_player_id"][1:]) == ["P-a", "P-b"]
    assert RN.expand_candidates(c, None) is c and RN.expand_candidates(c, {}) is c
