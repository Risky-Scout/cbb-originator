"""Affiliate-first featured-offer selector (P0 2026-12-11): ONE implementation shared by the game and player pages.

PRESENTATION ONLY. It never changes a model probability, the Board's market-best evaluation, a frozen evaluation, a
grade or a selection receipt: it reads the per-book candidates the Board already priced (prod.market_eval /
game.markets: every eligible book x line x side, each with its OWN model probability at its own line, its own
same-book de-vig and its own EV) and chooses which one of them to feature commercially.

Selection, for one precisely identified bet  (event, participant, market, period, side, line):
    1. identical bet only: a candidate is considered only if all six identity fields are equal (a different line or side
       is a different bet; its probability is never combined with another book's odds);
    2. eligible only: a finite decimal price > 1, received strictly before the bet's legal cutoff, `now` strictly before
       that cutoff, and younger than the bet's maximum quote age at `now`;
    3. the best-priced eligible AFFILIATE candidate (highest decimal odds); the configured brand priority breaks an
       EXACT price tie only (then the provider key, for determinism);
    4. no affiliate offers the identical bet -> the best-priced eligible NON-affiliate candidate (ties: provider key);
    5. nothing eligible -> no featured offer (no book, no odds, no link).
The featured offer's model probability, push probability, de-vigged market probability, edge and EV are THAT book's
values at THAT book's price (EV recomputed from its p_win / p_lose / decimal and checked against the priced candidate).
The best eligible price for the same bet is reported next to it (`market_best_price`), so an affiliate price is never
labelled market-best unless it is.

Links: built only through the site's own redirect (prod/sportsbooks.json), and only when the redirect, its base URL and
the book's key are all VERIFIED. Otherwise the row keeps its data and the link is null with the reason.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

REGISTRY = Path(__file__).with_name("sportsbooks.json")
PERIOD_FULL_GAME = "FULL_GAME"                 # every CBB market the feed supplies settles on the full game (OT incl.)
VERIFIED = "VERIFIED"
AFFILIATE, NON_AFFILIATE, NONE = "AFFILIATE", "NON_AFFILIATE", "NONE"
EV_TOL = 1e-9
SAFE_KEY = re.compile(r"[a-z0-9_]+")           # redirect parameter / book keys: no encoding needed, nothing injectable


class SelectorIntegrityError(RuntimeError):
    """A featured offer's EV disagrees with the EV of its own priced candidate (never published)."""


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def registry(path: Path | str = REGISTRY) -> dict:
    return _load(str(path))


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _utc(t):
    if t is None or (isinstance(t, float) and math.isnan(t)):
        return None
    try:
        x = pd.Timestamp(t)
    except (TypeError, ValueError):
        return None
    if pd.isna(x):
        return None
    return x.tz_localize("UTC") if x.tzinfo is None else x.tz_convert("UTC")


def book(reg: dict, key: str) -> dict:
    """Display identity of one provider key: name, affiliate flag, tie priority (affiliates only)."""
    for a in reg["affiliates"]:
        if a["provider_key"] == key:
            return {"key": key, "name": a["name"], "affiliate": True, "priority": int(a["priority"])}
    return {"key": key, "name": reg.get("non_affiliate_names", {}).get(key, key), "affiliate": False, "priority": None}


def link(reg: dict, key: str) -> tuple[str | None, str]:
    """(destination, status). A destination exists only for a verified affiliate key behind a verified redirect."""
    a = next((x for x in reg["affiliates"] if x["provider_key"] == key), None)
    if a is None:
        return None, "NO_APPROVED_DESTINATION"
    r = reg["redirect"]
    if r.get("status") != VERIFIED:
        return None, "REDIRECT_UNVERIFIED"
    if not r.get("base_url"):
        return None, "REDIRECT_BASE_UNCONFIRMED"
    if a.get("link_status") != VERIFIED:
        return None, "BOOK_LINK_UNVERIFIED"
    if not (SAFE_KEY.fullmatch(str(r["parameter"])) and SAFE_KEY.fullmatch(str(a["redirect_book"]))) \
            or not str(r["base_url"]).startswith("https://"):
        return None, "DESTINATION_MALFORMED"
    return f"{str(r['base_url']).rstrip('/')}{r['path']}?{r['parameter']}={a['redirect_book']}", VERIFIED


def ev(p_win: float, p_lose: float, decimal: float) -> float:
    """Push-aware EV per unit staked at this price: P(win)(decimal - 1) - P(lose) (a push refunds the stake)."""
    return p_win * (decimal - 1.0) - p_lose


def american(decimal: float) -> int | None:
    if decimal is None or not decimal > 1:
        return None
    return int(round((decimal - 1) * 100)) if decimal >= 2 else int(round(-100 / (decimal - 1)))


def eligibility(o: dict, now, cutoff, max_age_sec: float) -> str:
    """'' when the offer may be featured at `now`, else the reason."""
    d = _num(o.get("decimal"))
    if d is None or d <= 1:
        return "NO_PRICE"
    cut, rx, t = _utc(cutoff), _utc(o.get("received_at")), _utc(now)
    if cut is None:
        return "CUTOFF_UNKNOWN"
    if t >= cut:
        return "PAST_CUTOFF"
    if rx is None:
        return "QUOTE_TIME_UNKNOWN"
    if rx >= cut:
        return "POST_CUTOFF_QUOTE"
    if (t - rx).total_seconds() >= max_age_sec:                       # strict: valid_until is always after `now`
        return "QUOTE_EXPIRED"
    return ""


def _featured(o: dict, reg: dict, cutoff, max_age_sec: float) -> dict:
    b = book(reg, o["book"])
    d = float(o["decimal"])
    e = ev(float(o["p_win"]), float(o["p_lose"]), d)
    if o.get("ev") is not None and abs(e - float(o["ev"])) > EV_TOL:
        raise SelectorIntegrityError(f"EV mismatch {o['book']} {o.get('side')} {o.get('line')}: {e} != {o['ev']}")
    url, why = link(reg, o["book"])
    rx = _utc(o["received_at"])
    until = min(_utc(cutoff), rx + pd.Timedelta(seconds=max_age_sec))
    am = _num(o.get("american"))
    return {"book": b["name"], "affiliate": b["affiliate"], "side": o["side"], "line": o["line"],
            "odds": int(round(am)) if am is not None else american(d), "decimal": d,
            "model_probability": o["model_p"], "push_probability": o["p_push"], "devigged_probability": o.get("fair_p"),
            "edge": o.get("edge"), "ev": e, "quote_at": rx.isoformat(), "valid_until": until.isoformat(),
            "link": url, "link_status": why}


def select(offers: list[dict], bet: tuple, *, now, cutoff, max_age_sec: float, reg: dict | None = None) -> dict:
    """Featured offer + best eligible price for the identical bet `bet` = (event, participant, market, period, side,
    line). Each offer: {"bet": <same 6-tuple>, book, side, line, decimal, american, p_win, p_lose, p_push, model_p,
    fair_p, edge, ev, received_at}."""
    reg = reg or registry()
    same = [o for o in offers if tuple(o["bet"]) == tuple(bet)]
    why = {o["book"]: eligibility(o, now, cutoff, max_age_sec) for o in same}
    elig = [o for o in same if not why[o["book"]]]
    out = {"status": NONE, "featured": None, "market_best_price": None, "featured_is_market_best": None,
           "identical_bet_quotes": len(same), "eligible_quotes": len(elig),
           "excluded": {k: v for k, v in sorted(why.items()) if v}}
    if not elig:
        return out
    info = {o["book"]: book(reg, o["book"]) for o in elig}
    aff = [o for o in elig if info[o["book"]]["affiliate"]]
    if aff:
        pick = min(aff, key=lambda o: (-float(o["decimal"]), info[o["book"]]["priority"], o["book"]))
        out["status"] = AFFILIATE
    else:
        pick = min(elig, key=lambda o: (-float(o["decimal"]), o["book"]))
        out["status"] = NON_AFFILIATE
    best = min(elig, key=lambda o: (-float(o["decimal"]), o["book"]))
    out["featured"] = _featured(pick, reg, cutoff, max_age_sec)
    bd = float(best["decimal"])
    out["market_best_price"] = {"book": book(reg, best["book"])["name"],
                                "odds": american(bd) if _num(best.get("american")) is None else int(round(float(best["american"]))),
                                "decimal": bd, "ev": ev(float(best["p_win"]), float(best["p_lose"]), bd)}
    out["featured_is_market_best"] = float(pick["decimal"]) == bd
    return out
