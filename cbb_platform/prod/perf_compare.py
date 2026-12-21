"""CBB performance comparison CBB-PERF-COMPARE-1 (reporting only; never enters origination, pricing, gates or publication).

One reproducible, incremental comparison of the frozen CBB decisions with realized outcomes and with a contemporaneous
same-book sportsbook benchmark, next to the legacy conventions of the existing private reports:

    Grades       (market_exports.metrics)    ROI = units / (W + L)        Calibration Gap = realized - model
                                              "Hit Rate" = W / (W + L + P) and "Win %" = W / (W + L)
    Replay       (selection_replay.metrics)  ROI = units / (W + L + P)    calibration_gap = model - realized
    Game report  (game_exports._pm)          ROI = units / (W + L + P)    no gap column (mean model p, realized rate)

The comparison convention (this module, labeled COMPARE):
    win_rate        = W / (W + L)
    calibration_gap = mean model probability (conditional on a decided contract) - win_rate
    roi             = flat one-unit net return / (W + L + P); a push refunds the stake (0 units); VOID and PENDING rows
                      carry no stake. Empty denominators are None (undefined), never 0.
    paired scores   = model minus market on exactly the same decided rows (negative favours the model); rows without a
                      two-sided same-book same-line market are counted as omitted, never scored on one side only.

Prices: the frozen decimal payout is the settlement price; the American price is kept as the source quote and the
difference between the two payouts is reported (american_decimal_max_abs_diff).

Everything here is pure (no production pricing helper is imported). The driver (`run`) reads one slate at a time from
the production ops root read-only: frozen evaluations, retained forecast PMFs, settled box actuals and final scores.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import zlib
from pathlib import Path

VERSION = "cbb-perf-compare-1.0.0"
EPS = 1e-6
Z95 = 1.959963984540054
PLAYER_STATS = ("PTS", "REB", "AST", "FG3M", "STL", "BLK", "TOV", "PRA", "PR", "PA", "RA", "STOCKS")
GAME_BASE = ("MONEYLINE", "SPREAD", "GAME_TOTAL", "HOME_TEAM_TOTAL", "AWAY_TEAM_TOTAL")
# fixed orientation of the selection-independent reference contract per game market
REF_SIDE = {"MONEYLINE": "HOME", "SPREAD": "HOME", "GAME_TOTAL": "OVER", "HOME_TEAM_TOTAL": "OVER",
            "AWAY_TEAM_TOTAL": "OVER"}
OPPOSITE = {"OVER": "UNDER", "UNDER": "OVER", "HOME": "AWAY", "AWAY": "HOME"}
PUBLIC_LAUNCH_UTC = "2026-12-17T02:05:57+00:00"          # FULL publisher activated (publish_activation.jsonl)


# ============================================================================ prices
def american_to_decimal(a) -> float | None:
    """Exact decimal payout of an integer American price."""
    if a is None or (isinstance(a, float) and math.isnan(a)) or a == 0:
        return None
    a = float(a)
    return 1.0 + (a / 100.0 if a > 0 else 100.0 / abs(a))


def no_vig(d_side: float | None, d_other: float | None) -> float | None:
    """Two-sided no-vig probability of `side`: normalized reciprocal decimal prices of the same book and line."""
    if not d_side or not d_other or d_side <= 1.0 or d_other <= 1.0:
        return None
    a, b = 1.0 / d_side, 1.0 / d_other
    return a / (a + b)


def cond_p(p_win, p_lose) -> float | None:
    """P(win | decided) = p_win / (p_win + p_lose); None for an empty denominator."""
    if p_win is None or p_lose is None:
        return None
    s = float(p_win) + float(p_lose)
    return float(p_win) / s if s > 0 else None


def ev(p_win, p_lose, decimal) -> float | None:
    """Push-aware EV per unit staked: p_win (decimal - 1) - p_lose (a push refunds)."""
    if p_win is None or p_lose is None or not decimal:
        return None
    return float(p_win) * (float(decimal) - 1.0) - float(p_lose)


def check_probs(p_win, p_lose, p_push, tol=1e-6) -> bool:
    """p_win + p_lose + p_push = 1 for a nonvoid contract."""
    try:
        return abs(float(p_win) + float(p_lose) + float(p_push or 0.0) - 1.0) <= tol
    except (TypeError, ValueError):
        return False


# ============================================================================ settlement
def settle_ou(side: str, line: float, actual) -> str | None:
    if actual is None or (isinstance(actual, float) and math.isnan(actual)):
        return None
    a, ln = float(actual), float(line)
    if a == ln:
        return "PUSH"
    return "WIN" if (a > ln) == (side == "OVER") else "LOSS"


def player_result(stat: str, side: str, line: float, act: dict | None) -> tuple[str, float | None]:
    """(result, actual). PENDING without a settled box row; VOID_NO_GAME / VOID_DNP when the player did not play
    (a DNP is never scored as a played zero)."""
    if act is None:
        return "PENDING", None
    part, mins = act.get("participation"), act.get("minutes")
    if part == "GAME_NOT_PLAYED":
        return "VOID_NO_GAME", None
    if part != "PLAYED" or not mins or (isinstance(mins, float) and math.isnan(mins)):
        return "VOID_DNP", None
    y = act.get(f"act_{stat}")
    if y is None or (isinstance(y, float) and math.isnan(y)):
        return "PENDING", None
    return settle_ou(side, line, y), float(y)


def game_result(base: str, side: str, point, hp, ap) -> str:
    """OT-inclusive final score settlement of a full-game contract (spread point is the side's handicap)."""
    if hp is None or ap is None:
        return "PENDING"
    m = float(hp) - float(ap)
    if base == "MONEYLINE":
        if m == 0:
            return "PUSH"
        return "WIN" if (m > 0) == (side == "HOME") else "LOSS"
    if base == "SPREAD":
        v = (m if side == "HOME" else -m) + float(point)
    else:
        sc = {"GAME_TOTAL": hp + ap, "HOME_TEAM_TOTAL": hp, "AWAY_TEAM_TOTAL": ap}[base]
        v = (float(sc) - float(point)) * (1 if side == "OVER" else -1)
    return "WIN" if v > 0 else "PUSH" if v == 0 else "LOSS"


def unit_return(result: str | None, decimal) -> float | None:
    if result == "WIN":
        return float(decimal) - 1.0
    if result == "LOSS":
        return -1.0
    if result == "PUSH":
        return 0.0
    return None


# ============================================================================ summaries
def _mean(v):
    v = [x for x in v if x is not None]
    return sum(v) / len(v) if v else None


def _ll(p, y):
    p = min(max(float(p), EPS), 1 - EPS)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def cluster_ci(v: list[float], clusters: list) -> dict:
    """Mean of v with a CR1 cluster-robust 95% interval (None with < 2 clusters)."""
    n = len(v)
    if not n:
        return {"mean": None, "se": None, "lo": None, "hi": None, "clusters": 0, "n": 0}
    m = sum(v) / n
    tot: dict = {}
    for x, c in zip(v, clusters):
        tot[c] = tot.get(c, 0.0) + (x - m)
    k = len(tot)
    if k < 2:
        return {"mean": m, "se": None, "lo": None, "hi": None, "clusters": k, "n": n}
    se = math.sqrt(k / (k - 1) * sum(s * s for s in tot.values())) / n
    return {"mean": m, "se": se, "lo": m - Z95 * se, "hi": m + Z95 * se, "clusters": k, "n": n}


def summarize(rows: list[dict]) -> dict:
    """rows: result, p (model P(win | decided)), q (market no-vig, same book and line, optional), decimal, units,
    ev_pred (optional), game_id, slate_date. COMPARE convention plus the legacy conventions side by side."""
    res = collections.Counter(r["result"] for r in rows)
    w, l, pu = res.get("WIN", 0), res.get("LOSS", 0), res.get("PUSH", 0)
    staked = [r for r in rows if r["result"] in ("WIN", "LOSS", "PUSH")]
    dec = [r for r in rows if r["result"] in ("WIN", "LOSS")]
    units = sum(float(r["units"]) for r in staked)
    win_rate = w / (w + l) if w + l else None
    mp = _mean([r.get("p") for r in dec])
    y = [1.0 if r["result"] == "WIN" else 0.0 for r in dec]
    out = {"rows": len(rows), "WIN": w, "LOSS": l, "PUSH": pu,
           "VOID_DNP": res.get("VOID_DNP", 0), "VOID_NO_GAME": res.get("VOID_NO_GAME", 0),
           "PENDING": res.get("PENDING", 0), "stakes": len(staked), "units": units if staked else None,
           "games": len({r.get("game_id") for r in rows}), "slates": len({r.get("slate_date") for r in rows}),
           "date_min": min((r.get("slate_date") for r in rows), default=None),
           "date_max": max((r.get("slate_date") for r in rows), default=None),
           "win_rate": win_rate, "mean_model_p": mp,
           "calibration_gap": None if mp is None or win_rate is None else mp - win_rate,
           "roi": units / len(staked) if staked else None,
           "mean_pred_ev": _mean([r.get("ev_pred") for r in staked]),
           "legacy_grades_roi_WL": units / (w + l) if w + l else None,
           "legacy_grades_calibration_gap_realized_minus_model": None if mp is None or win_rate is None else win_rate - mp,
           "legacy_grades_hit_rate_WLP": w / len(staked) if staked else None,
           "legacy_replay_roi_WLP": units / len(staked) if staked else None,
           "legacy_replay_calibration_gap_model_minus_realized": None if mp is None or win_rate is None else mp - win_rate}
    ok = [(r, yy) for r, yy in zip(dec, y) if r.get("p") is not None]
    if ok:
        out["model_brier"] = _mean([(r["p"] - yy) ** 2 for r, yy in ok])
        out["model_log_loss"] = _mean([_ll(r["p"], yy) for r, yy in ok])
    pr = [(r, yy) for r, yy in ok if r.get("q") is not None]
    out["paired_rows"], out["unpaired_omitted"] = len(pr), len(ok) - len(pr)
    if pr:
        db = [(r["p"] - yy) ** 2 - (r["q"] - yy) ** 2 for r, yy in pr]
        dl = [_ll(r["p"], yy) - _ll(r["q"], yy) for r, yy in pr]
        g = [r.get("game_id") for r, _ in pr]
        s = [r.get("slate_date") for r, _ in pr]
        out.update(paired_model_brier=_mean([(r["p"] - yy) ** 2 for r, yy in pr]),
                   paired_market_brier=_mean([(r["q"] - yy) ** 2 for r, yy in pr]),
                   paired_model_log_loss=_mean([_ll(r["p"], yy) for r, yy in pr]),
                   paired_market_log_loss=_mean([_ll(r["q"], yy) for r, yy in pr]),
                   mean_market_p=_mean([r["q"] for r, _ in pr]),
                   brier_diff=cluster_ci(db, g), log_loss_diff=cluster_ci(dl, g),
                   brier_diff_slate_block=cluster_ci(db, s), log_loss_diff_slate_block=cluster_ci(dl, s))
    if staked:
        out["roi_ci_game"] = cluster_ci([float(r["units"]) for r in staked], [r.get("game_id") for r in staked])
    return out


def verdict(m: dict, min_paired: int = 200, min_games: int = 50) -> str:
    """Descriptive label of a paired model-minus-market comparison (never a gate)."""
    b = (m or {}).get("log_loss_diff") or {}
    if (m or {}).get("paired_rows", 0) < min_paired or (b.get("clusters") or 0) < min_games or b.get("hi") is None:
        return "INADEQUATE_SAMPLE"
    if b["hi"] < 0:
        return "MODEL_BETTER"
    if b["lo"] > 0:
        return "MARKET_BETTER"
    return "INCONCLUSIVE"


# ============================================================================ distributions
def pmf_scores(probs, smin: int, y: float) -> dict:
    """Discrete CRPS (sum over k of (F(k) - 1[y <= k])^2), log score, mean, 80% central interval coverage and zero mass of
    one count PMF on support smin..smin+len-1 (normalized here)."""
    tot = float(sum(probs))
    if tot <= 0:
        return {}
    cdf, c, crps, mean, lo, hi = [], 0.0, 0.0, 0.0, None, None
    for i, p in enumerate(probs):
        k = smin + i
        c += float(p) / tot
        cdf.append(c)
        mean += k * float(p) / tot
        crps += (c - (1.0 if y <= k else 0.0)) ** 2
        if lo is None and c >= 0.10:
            lo = k
        if hi is None and c >= 0.90:
            hi = k
    smax = smin + len(probs) - 1
    if y > smax:                           # tail beyond the support: F = 1, indicator 0 on k in (smax, y)
        crps += max(0.0, math.ceil(y) - 1 - smax)
    if y < smin:                           # F = 0, indicator 1 on k in [y, smin)
        crps += max(0.0, smin - math.ceil(y))
    yi = int(round(y)) - smin
    py = float(probs[yi]) / tot if 0 <= yi < len(probs) else 0.0
    return {"crps": crps, "log_score": -math.log(max(py, 1e-12)), "mean": mean, "zero_mass": float(probs[0]) / tot
            if smin == 0 else 0.0, "cov80": bool(lo is not None and hi is not None and lo <= y <= hi)}


def decode_joint(blob: bytes, rows: int, cols: int):
    import numpy as np
    j = np.frombuffer(zlib.decompress(blob), dtype=np.float32).reshape((rows, cols)).astype(float)
    return j / j.sum()


def game_dist(joint, h_min: int, a_min: int, hp: int, ap: int) -> dict:
    """Margin / total / team-score scores of the full-game joint (OT-inclusive): CRPS, 80% coverage, model means."""
    import numpy as np
    r, c = joint.shape
    h = np.arange(h_min, h_min + r)[:, None]
    a = np.arange(a_min, a_min + c)[None, :]
    out = {}
    for name, val, obs in (("margin", h - a, hp - ap), ("total", h + a, hp + ap)):
        v, p = val.ravel(), joint.ravel()
        o = np.argsort(v, kind="stable")
        v, p = v[o], p[o]
        uv, idx = np.unique(v, return_index=True)
        pm = np.add.reduceat(p, idx)
        cdf = np.cumsum(pm)
        out[f"{name}_mean"] = float((uv * pm).sum())
        out[f"{name}_crps"] = float(((cdf - (obs <= uv)) ** 2).sum())
        lo, hi = uv[np.searchsorted(cdf, 0.10)], uv[min(np.searchsorted(cdf, 0.90), len(uv) - 1)]
        out[f"{name}_cov80"] = bool(lo <= obs <= hi)
    out["home_mean"] = float((joint.sum(axis=1) * np.arange(h_min, h_min + r)).sum())
    out["away_mean"] = float((joint.sum(axis=0) * np.arange(a_min, a_min + c)).sum())
    out["p_home_win"] = float(joint[(h - a) > 0].sum() / max(1e-12, joint[(h - a) != 0].sum()))
    return out


# ============================================================================ reference contracts
def modal_line(offers: list[dict]) -> float | None:
    """Most frequently quoted two-sided line (books quoting both sides); ties -> lower line."""
    n = collections.Counter()
    for o in offers:
        if o.get("paired"):
            n[o["line"]] += 1
    if not n:
        return None
    return min(n, key=lambda ln: (-n[ln], ln))


def reference_offer(offers: list[dict], side: str) -> dict | None:
    """The fixed-orientation contract at the modal paired line; book = alphabetical first quoting both sides."""
    ln = modal_line(offers)
    if ln is None:
        return None
    c = [o for o in offers if o["line"] == ln and o["side"] == side and o.get("paired")]
    return min(c, key=lambda o: o["book"]) if c else None


def pair_of(offers: list[dict], o: dict) -> dict | None:
    for x in offers:
        if x["book"] == o["book"] and x["line"] == opp_line(o) and x["side"] == OPPOSITE[o["side"]] \
                and x.get("market") == o.get("market"):
            return x
    return None


def opp_line(o: dict):
    """Opposite side's line: spreads flip sign, totals keep the number."""
    return -o["line"] if o.get("market") == "SPREAD" and o["line"] is not None else o["line"]


def consensus_q(offers: list[dict], o: dict) -> tuple[float | None, int]:
    """Mean same-line same-side no-vig probability across the OTHER books (diagnostic; selected book withheld)."""
    qs = []
    for x in offers:
        if x["book"] == o["book"] or x["side"] != o["side"] or x["line"] != o["line"] or x.get("market") != o.get("market"):
            continue
        pr = pair_of(offers, x)
        q = no_vig(x["decimal"], pr["decimal"]) if pr else None
        if q is not None:
            qs.append(q)
    return (_mean(qs), len(qs))


# ============================================================================ the driver (one slate at a time)
PLAYER_OFFER_COLS = ("book", "line", "side", "american", "decimal", "p_win", "p_lose", "p_push", "model_p", "fair_p",
                     "edge", "ev_gross", "ev_net", "paired", "market_last_update", "collector_received_at", "quote_id",
                     "status")
GAME_OFFER_COLS = ("book", "market_type", "side", "point", "american", "decimal", "p_win", "p_lose", "p_push", "model_p",
                   "fair_p", "edge", "ev_gross", "ev_net", "paired", "market_last_update", "collector_received_at",
                   "quote_id", "status")


def _jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f:
        return [json.loads(x) for x in f if x.strip()]


def sha256_file(p: Path) -> str | None:
    if not p.exists():
        return None
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def player_offers(rec: dict) -> list[dict]:
    out = []
    for row in rec.get("candidate_offer_set") or []:
        o = dict(zip(PLAYER_OFFER_COLS, row))
        if o["status"] == "ELIGIBLE":
            o["market"] = rec["stat"]
            out.append(o)
    return out


def base_market(mt: str) -> str:
    return str(mt)[4:] if str(mt).startswith("ALT_") else str(mt)


def game_offers(rec: dict, alternates: bool = False) -> list[dict]:
    out = []
    for row in rec.get("offers") or []:
        o = dict(zip(GAME_OFFER_COLS, row))
        if o["status"] != "ELIGIBLE" or (str(o["market_type"]).startswith("ALT_") and not alternates):
            continue
        o["market"], o["line"] = o["market_type"], (0.0 if o["market_type"] == "MONEYLINE" else o["point"])
        out.append(o)
    return out


def _contract(o: dict, offers: list[dict], result: str, extra: dict) -> dict:
    pr = pair_of(offers, o)
    q = no_vig(o["decimal"], pr["decimal"]) if pr else None
    dec_am = american_to_decimal(o.get("american"))
    cq, cn = consensus_q(offers, o)
    p = cond_p(o["p_win"], o["p_lose"])
    return {**extra, "book": o["book"], "line": o["line"], "side": o["side"], "american": o.get("american"),
            "decimal": o["decimal"], "decimal_from_american": dec_am,
            "p_win": o["p_win"], "p_lose": o["p_lose"], "p_push": o["p_push"], "probs_ok": check_probs(
                o["p_win"], o["p_lose"], o["p_push"]), "p": p, "q": q, "q_stored": o.get("fair_p"),
            "consensus_q": cq, "consensus_books": cn, "ev_pred": ev(o["p_win"], o["p_lose"], o["decimal"]),
            "ev_stored": o.get("ev_net"), "edge": None if p is None or q is None else p - q,
            "result": result, "units": unit_return(result, o["decimal"]),
            "units_american": unit_return(result, dec_am) if dec_am else None,
            "received_at": o.get("collector_received_at"), "market_last_update": o.get("market_last_update")}


def player_day(ops: Path, day: str, act: dict) -> dict:
    """Player contracts of one slate: SELECTED (the frozen MAX_EV record), REFERENCE (OVER at the modal paired line),
    ALL_PRICED (every two-sided book x line, OVER orientation only: no double counting)."""
    recs = [r for r in _jl(ops / "evaluations" / day / "market_evaluations.jsonl") if r.get("record_type") ==
            "MARKET_EVALUATION"]
    sel, ref, allp, counts = [], [], [], collections.Counter()
    seen = set()
    for r in sorted(recs, key=lambda r: (r["game_id"], r["player_id"], r["stat"])):
        key = (r["game_id"], r["player_id"], r["stat"])
        if key in seen:
            counts["DUPLICATE_RECORD"] += 1
            continue
        seen.add(key)
        offers = player_offers(r)
        a = act.get((r["game_id"], r["player_id"]))
        base = {"slate_date": day, "game_id": r["game_id"], "player_id": r["player_id"], "stat": r["stat"],
                "player_role": r.get("player_role"), "expected_minutes": r.get("expected_minutes"),
                "tier": r.get("tier"), "engine_id": r.get("engine_id"), "model_version": r.get("model_version"),
                "frozen_at": r.get("frozen_at"), "cutoff_utc": r.get("cutoff_utc"), "tip_utc": r.get("tip_utc"),
                "prediction_as_of": r.get("prediction_as_of"), "quote_received_at": r.get("quote_received_at"),
                "actionable": bool(r.get("actionable")), "source_kind": r.get("source_kind"),
                "projection": r.get("projection"), "offers": len(offers)}
        res_sel, y = player_result(r["stat"], r["side"], r["line"], a)
        base["actual"], base["minutes"] = y, (a or {}).get("minutes")
        so = next((o for o in offers if o["book"] == r["book"] and o["line"] == r["line"] and o["side"] == r["side"]),
                  None)
        if so is None:                       # pre-offer-set records: rebuild the selected contract from the record
            so = {"book": r["book"], "line": r["line"], "side": r["side"], "american": r.get("american_odds"),
                  "decimal": r.get("decimal_odds"), "p_win": r["model_probability"] * (1 - (r.get("push_probability") or 0)),
                  "p_lose": (1 - r["model_probability"]) * (1 - (r.get("push_probability") or 0)),
                  "p_push": r.get("push_probability") or 0.0, "fair_p": r.get("fair_probability"),
                  "ev_net": r.get("ev"), "paired": r.get("fair_probability") is not None, "market": r["stat"]}
            counts["SELECTED_WITHOUT_OFFER_SET"] += 1
            sc = _contract(so, [so], res_sel, base)
            sc["q"] = r.get("fair_probability")             # stored same-book no-vig (pair not retained)
            sc["edge"] = None if sc["p"] is None or sc["q"] is None else sc["p"] - sc["q"]
        else:
            sc = _contract(so, offers, res_sel, base)
        sc["pos_ev"] = bool((sc["ev_pred"] or 0) > 0)
        sel.append(sc)
        ro = reference_offer(offers, "OVER")
        if ro is not None:
            rr, _ = player_result(r["stat"], "OVER", ro["line"], a)
            ref.append(_contract(ro, offers, rr, base))
        for o in offers:
            if o["side"] == "OVER" and o.get("paired"):
                rr, _ = player_result(r["stat"], "OVER", o["line"], a)
                allp.append(_contract(o, offers, rr, {**base, "offers": None}))
        counts["RECORDS"] += 1
    return {"selected": sel, "reference": ref, "all_priced": allp, "counts": dict(counts)}


def game_day(ops: Path, day: str, finals: dict) -> dict:
    recs = _jl(ops / "evaluations" / day / "game_market_evaluations.jsonl")
    cand = {r["game_id"]: r for r in recs if r.get("kind") == "GAME_CANDIDATE_OFFERS"}
    sel, ref, allp, counts = [], [], [], collections.Counter()
    seen = set()
    for r in sorted((x for x in recs if x.get("kind") == "GAME_MARKET_EVALUATION"),
                    key=lambda r: (r["game_id"], r["market_type"], r["side"])):
        k = (r["game_id"], r["market_type"])
        if k in seen:
            counts["DUPLICATE_RECORD"] += 1
            continue
        seen.add(k)
        hp, ap = finals.get(r["game_id"], (None, None))
        offers = game_offers(cand.get(r["game_id"], {}), alternates=True)
        o = {"book": r["book"], "market": r["market_type"], "market_type": r["market_type"], "side": r["side"],
             "line": 0.0 if r["market_type"] == "MONEYLINE" else r.get("point"), "point": r.get("point"),
             "american": r.get("american"), "decimal": r["decimal"], "p_win": r["p_win"], "p_lose": r["p_lose"],
             "p_push": r["p_push"], "fair_p": r.get("fair_p"), "ev_net": r.get("ev"), "paired": r.get("paired"),
             "collector_received_at": r.get("collector_received_at"), "market_last_update": r.get("market_last_update")}
        base = _gbase(r, day)
        res = game_result(base_market(r["market_type"]), r["side"], r.get("point"), hp, ap)
        c = _contract(o, offers or [o], res, base)
        c["q_source"] = "INDEPENDENT_SAME_BOOK_PAIR" if c["q"] is not None else None
        if c["q"] is None and r.get("fair_p") is not None:
            c["q"], c["q_source"] = r["fair_p"], "STORED_FAIR_P_PAIR_NOT_RETAINED"
        c["base_market"] = base_market(r["market_type"])
        c["pos_ev"] = bool((c["ev_pred"] or 0) > 0)
        c["stored_pick_side"] = r.get("PICK_SIDE")
        sel.append(c)
    for gid, cr in sorted(cand.items()):
        offers = game_offers(cr)
        hp, ap = finals.get(gid, (None, None))
        for mt in GAME_BASE:
            mo = [o for o in offers if o["market_type"] == mt]
            if mt == "SPREAD":                # orient both sides to the HOME handicap so a line is one number
                ro = reference_offer([{**o, "line": o["point"] if o["side"] == "HOME" else -o["point"]} for o in mo],
                                     "HOME")
                if ro is not None:
                    ro = {**ro, "line": ro["point"]}
            else:
                ro = reference_offer(mo, REF_SIDE[mt])
            if ro is None:
                counts[f"NO_REFERENCE_{mt}"] += 1
                continue
            res = game_result(mt, ro["side"], ro.get("point"), hp, ap)
            ref.append(_contract(ro, mo, res, {**_gbase(cr, day), "market_type": mt}))
            for o in mo:
                if o["side"] == REF_SIDE[mt] and o.get("paired"):
                    allp.append(_contract(o, mo, game_result(mt, o["side"], o.get("point"), hp, ap),
                                          {**_gbase(cr, day), "market_type": mt}))
    return {"selected": sel, "reference": ref, "all_priced": allp, "counts": dict(counts)}


def _gbase(r: dict, day: str) -> dict:
    return {"slate_date": day, "game_id": r["game_id"], "market_type": r.get("market_type"),
            "forecast_id": r.get("forecast_id"), "game_model_version": r.get("game_model_version"),
            "cutoff_utc": r.get("cutoff_utc"), "tip_utc": r.get("scheduled_tip_utc"), "frozen_at": r.get("frozen_at")}


def _bool(v):
    try:
        return None if v is None or v != v else bool(v)
    except (TypeError, ValueError):
        return None


def decision_snapshots(ops: Path, day: str) -> dict:
    """game_id -> the forecast snapshot dir of the latest snapshot whose prediction_as_of <= the game's cutoff."""
    import pandas as pd
    best: dict = {}
    for sd in sorted((ops / "forecasts" / day).glob("F*")):
        p = sd / "game_pmfs.parquet"
        if not p.exists():
            continue
        g = pd.read_parquet(p, columns=["game_id", "prediction_as_of", "cutoff_utc"])
        for gid, pa, cu in zip(g.game_id, pd.to_datetime(g.prediction_as_of, utc=True), pd.to_datetime(g.cutoff_utc, utc=True)):
            if pa <= cu and (gid not in best or pa > best[gid][0]):
                best[gid] = (pa, sd)
    return {g: v[1] for g, v in best.items()}


def forecast_day(ops: Path, day: str, finals: dict, act: dict) -> dict:
    """Selection-independent forecast scores of every player-stat and game of the slate's decision snapshots."""
    import pandas as pd
    snaps = decision_snapshots(ops, day)
    by = collections.defaultdict(list)
    for g, sd in snaps.items():
        by[sd].append(g)
    prow, grow = [], []
    for sd, gids in sorted(by.items()):
        gp = pd.read_parquet(sd / "game_pmfs.parquet")
        gp = gp[gp.game_id.isin(gids)]
        for x in gp.itertuples():
            hp, ap = finals.get(x.game_id, (None, None))
            r = {"slate_date": day, "game_id": x.game_id, "snapshot_id": x.snapshot_id, "model_version": x.model_version,
                 "neutral_site": _bool(x.neutral_site),
                 "model_margin": float(x.model_margin), "model_total": float(x.model_total),
                 "final": hp is not None, "home_pts": hp, "away_pts": ap}
            if hp is not None:
                r.update(game_dist(decode_joint(x.pmf_zlib, int(x.rows), int(x.cols)), int(x.h_min), int(x.a_min), hp, ap))
            grow.append(r)
        fp = pd.read_parquet(sd / "forecast_players.parquet", columns=["game_id", "player_id", "min_mu", "p_play",
                                                                        "availability_status", "cold_start_class"])
        fp = fp[fp.game_id.isin(gids)].drop_duplicates(["game_id", "player_id"]).set_index(["game_id", "player_id"])
        pm = pd.read_parquet(sd / "pmfs.parquet", columns=["game_id", "player_id", "stat", "mean", "support_min",
                                                            "probabilities", "engine_id"])
        pm = pm[pm.game_id.isin(gids)]
        for x in pm.itertuples():
            a = act.get((x.game_id, x.player_id))
            k = (x.game_id, x.player_id)
            f = fp.loc[k] if k in fp.index else None
            part = None if a is None else a.get("participation")
            r = {"slate_date": day, "game_id": x.game_id, "player_id": x.player_id, "stat": x.stat,
                 "engine_id": x.engine_id, "mean": float(x.mean), "min_mu": None if f is None else float(f.min_mu),
                 "p_play": None if f is None else float(f.p_play),
                 "availability_status": None if f is None else f.availability_status,
                 "cold_start_class": None if f is None else f.cold_start_class, "participation": part,
                 "minutes": None if a is None else a.get("minutes")}
            if part == "PLAYED" and a.get("minutes"):
                y = a.get(f"act_{x.stat}")
                if y is not None and not (isinstance(y, float) and math.isnan(y)):
                    r["actual"] = float(y)
                    r.update(pmf_scores(list(x.probabilities), int(x.support_min), float(y)))
            prow.append(r)
    return {"players": prow, "games": grow, "snapshots": {g: Path(s).name for g, s in snaps.items()}}


def _write_jsonl(p: Path, rows: list[dict]) -> str:
    """Deterministic (sorted keys, stable order) atomic write; returns the content sha256."""
    body = "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows).encode()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_bytes(body)
    os.replace(tmp, p)
    return hashlib.sha256(body).hexdigest()


def run(ops: Path, state_root: Path, out: Path, days: list[str], forecasts: bool = True) -> dict:
    """Score each slate once, one slate in memory at a time; rerunning on the same inputs rewrites identical files."""
    import duckdb
    from cbb_platform.prod import market_exports as MX, state as ST       # settled data readers only (no pricing)
    out.mkdir(parents=True, exist_ok=True)
    st = ST.current(state_root)                                            # one promoted state for the whole run
    con = duckdb.connect(str(st["increment_db"]), read_only=True)

    def finals_of(ids):
        df = con.execute("select canonical_game_id, home_points, away_points from flagship.games where "
                         "canonical_game_id in (select unnest(?)) and home_points is not null", [sorted(ids)]).df()
        return {g: (int(h), int(a)) for g, h, a in zip(df.canonical_game_id, df.home_points, df.away_points)}
    manifest = {"version": VERSION, "state_version": st["pointer"]["state_version"],
                "increment_sha256": st["manifest"]["increment_sha256"], "days": {}}
    for day in days:
        d = out / day
        d.mkdir(exist_ok=True)
        pe = _jl(ops / "evaluations" / day / "market_evaluations.jsonl")
        ge = _jl(ops / "evaluations" / day / "game_market_evaluations.jsonl")
        gids = {r["game_id"] for r in pe} | {r["game_id"] for r in ge}
        if forecasts:
            for sd in (ops / "forecasts" / day).glob("F*"):
                p = sd / "game_pmfs.parquet"
                if p.exists():
                    import pandas as pd
                    gids |= set(pd.read_parquet(p, columns=["game_id"]).game_id)
        finals = finals_of(gids)
        act = MX.actuals(ops, gids)
        pl, gm = player_day(ops, day, act), game_day(ops, day, finals)
        rec = {"inputs": {"market_evaluations": sha256_file(ops / "evaluations" / day / "market_evaluations.jsonl"),
                          "game_market_evaluations": sha256_file(ops / "evaluations" / day / "game_market_evaluations.jsonl")},
               "finals": len(finals), "games": len(gids), "player_counts": pl["counts"], "game_counts": gm["counts"],
               "outputs": {}}
        for name, rows in (("player_selected", pl["selected"]), ("player_reference", pl["reference"]),
                           ("player_all_priced", pl["all_priced"]), ("game_selected", gm["selected"]),
                           ("game_reference", gm["reference"]), ("game_all_priced", gm["all_priced"])):
            rec["outputs"][name] = {"rows": len(rows), "sha256": _write_jsonl(d / f"{name}.jsonl", rows)}
        if forecasts:
            fc = forecast_day(ops, day, finals, act)
            for name in ("players", "games"):
                rec["outputs"][f"forecast_{name}"] = {"rows": len(fc[name]),
                                                      "sha256": _write_jsonl(d / f"forecast_{name}.jsonl", fc[name])}
        manifest["days"][day] = rec
        print(json.dumps({"day": day, **{k: v["rows"] for k, v in rec["outputs"].items()}}), flush=True)
    con.close()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(prog="perf_compare")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--ops-root", required=True)
    r.add_argument("--state-root", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--days", nargs="+", required=True)
    r.add_argument("--no-forecasts", action="store_true")
    a = ap.parse_args(argv)
    run(Path(a.ops_root), Path(a.state_root), Path(a.out), a.days, forecasts=not a.no_forecasts)


if __name__ == "__main__":
    main()
