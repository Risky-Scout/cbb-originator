"""P0 2026-12-11: affiliate-first featured-offer selector (prod.offer_select). Synthetic fixture quotes only."""
from __future__ import annotations

import copy
import json

import pandas as pd
import pytest

from cbb_platform.prod import offer_select as OS

NOW = pd.Timestamp("2026-12-11T20:00Z")
CUT = pd.Timestamp("2026-12-11T23:00Z")
BET = ("G-1", "P-1", "PTS", OS.PERIOD_FULL_GAME, "OVER", 14.5)
P_WIN, P_LOSE = 0.55, 0.45                                     # half line: no push


def _o(book, american, line=14.5, side="OVER", age_min=5, p_win=P_WIN, p_lose=P_LOSE, push=0.0, fair=0.5):
    dec = 1 + (american / 100 if american > 0 else 100 / -american)
    bet = BET[:4] + (side, line)
    return {"bet": bet, "book": book, "side": side, "line": line, "decimal": dec, "american": american, "p_win": p_win,
            "p_lose": p_lose, "p_push": push, "model_p": p_win / (1 - push), "fair_p": fair,
            "edge": p_win / (1 - push) - fair, "ev": OS.ev(p_win, p_lose, dec),
            "received_at": (NOW - pd.Timedelta(minutes=age_min)).isoformat()}


def _reg(verified=False):
    r = copy.deepcopy(OS.registry())
    if verified:
        r["redirect"].update(status=OS.VERIFIED, base_url="https://example.test")
        for a in r["affiliates"]:
            a["link_status"] = OS.VERIFIED
    return r


def _sel(offers, bet=BET, now=NOW, reg=None, max_age=3600):
    return OS.select(offers, bet, now=now, cutoff=CUT, max_age_sec=max_age, reg=reg or _reg())


def test_registry_priority_and_identity():
    r = OS.registry()
    assert [(a["provider_key"], a["priority"]) for a in sorted(r["affiliates"], key=lambda a: a["priority"])] == [
        ("bovada", 1), ("betonlineag", 2), ("betanysports", 3), ("betus", 4)]
    assert OS.book(r, "betonlineag") == {"key": "betonlineag", "name": "BetOnline", "affiliate": True, "priority": 2}
    assert OS.book(r, "draftkings")["affiliate"] is False and OS.book(r, "unknownbook")["name"] == "unknownbook"
    assert r["redirect"]["path"] == "/click/" and r["redirect"]["base_url"] == "https://wizardofodds.com"   # site route only
    assert [a["redirect_book"] for a in sorted(r["affiliates"], key=lambda a: a["priority"])] == [
        "bovada-sports", "betonline-ag", "betanysports", "betus"]                    # the site's /click/ routes
    assert "record." not in json.dumps(r) and "?" not in json.dumps(r["redirect"])   # no network destination or tracking id


def test_1_affiliate_available_is_featured_over_better_priced_non_affiliate():
    s = _sel([_o("draftkings", -105), _o("bovada", -115)])
    assert s["status"] == OS.AFFILIATE and s["featured"]["book"] == "Bovada" and s["featured"]["affiliate"] is True
    assert s["featured"]["odds"] == -115


def test_2_multiple_affiliates_best_price_wins_and_exact_ties_use_priority():
    s = _sel([_o("bovada", -115), _o("betonlineag", -110), _o("fanduel", -120)])
    assert s["featured"]["book"] == "BetOnline"                                    # higher price beats priority
    s = _sel([_o("betonlineag", -110), _o("bovada", -110), _o("betus", -110)])
    assert s["featured"]["book"] == "Bovada"                                       # exact tie: priority 1
    s = _sel([_o("betus", +100), _o("betanysports", +100)])
    assert s["featured"]["book"] == "BetAnySports"                                  # priority 3 before 4


def test_3_no_affiliate_falls_back_to_best_non_affiliate():
    s = _sel([_o("draftkings", -112), _o("fanduel", -108), _o("williamhill_us", -108)])
    assert s["status"] == OS.NON_AFFILIATE and s["featured"]["affiliate"] is False
    assert s["featured"]["book"] == "FanDuel"                                      # tie: provider key ascending
    assert s["featured_is_market_best"] is True


def test_4_no_matching_quote_shows_no_book():
    s = _sel([])
    assert s == {**s, "status": OS.NONE, "featured": None, "market_best_price": None}


def test_5_different_lines_and_sides_are_different_bets():
    offers = [_o("bovada", +120, line=15.5, p_win=0.48, p_lose=0.52), _o("betonlineag", -105, side="UNDER"),
              _o("draftkings", -110)]
    s = _sel(offers)
    assert s["identical_bet_quotes"] == 1 and s["featured"]["book"] == "DraftKings"
    assert s["featured"]["line"] == 14.5 and s["featured"]["model_probability"] == P_WIN
    # the 15.5 offer's probability is never combined with the 14.5 price (and vice versa)
    s2 = _sel(offers, bet=BET[:5] + (15.5,))
    assert s2["featured"]["book"] == "Bovada" and s2["featured"]["model_probability"] == 0.48
    assert s2["featured"]["ev"] == pytest.approx(0.48 * 1.2 - 0.52)


def test_6_affiliate_worse_than_market_best_shows_both_and_recomputes_ev():
    s = _sel([_o("fanduel", +105), _o("bovada", -130)])
    f, b = s["featured"], s["market_best_price"]
    assert f["book"] == "Bovada" and s["featured_is_market_best"] is False
    assert f["ev"] == pytest.approx(P_WIN * (100 / 130) - P_LOSE) and f["ev"] < 0
    assert b["book"] == "FanDuel" and b["odds"] == 105 and b["ev"] == pytest.approx(P_WIN * 1.05 - P_LOSE) and b["ev"] > 0
    assert f["model_probability"] == P_WIN                                          # same bet: same model probability


def test_6b_push_aware_ev_on_integer_line():
    o = _o("bovada", -110, line=14.0, p_win=0.50, p_lose=0.42, push=0.08)
    s = _sel([o], bet=BET[:5] + (14.0,))
    assert s["featured"]["ev"] == pytest.approx(0.50 * (1 + 100 / 110 - 1) - 0.42)
    assert s["featured"]["push_probability"] == 0.08 and s["featured"]["model_probability"] == pytest.approx(0.5 / 0.92)


def test_6c_ev_that_disagrees_with_its_own_candidate_is_refused():
    o = _o("bovada", -110)
    o["ev"] += 0.01                                                                  # another book's / line's EV
    with pytest.raises(OS.SelectorIntegrityError):
        _sel([o])


def test_7_expired_post_cutoff_and_past_cutoff_quotes_are_not_featured():
    s = _sel([_o("bovada", -105, age_min=90), _o("draftkings", -110)])
    assert s["featured"]["book"] == "DraftKings" and s["excluded"] == {"bovada": "QUOTE_EXPIRED"}
    s = _sel([_o("bovada", -105)], now=CUT)
    assert s["featured"] is None and s["excluded"] == {"bovada": "PAST_CUTOFF"}
    f = _sel([_o("bovada", -105, age_min=50)])["featured"]                          # valid_until = min(cutoff, quote + max age)
    assert pd.Timestamp(f["valid_until"]) == NOW - pd.Timedelta(minutes=50) + pd.Timedelta(hours=1)
    assert OS.select([_o("bovada", -105)], BET, now=NOW, cutoff=None, max_age_sec=3600, reg=_reg())["featured"] is None
    edge = _sel([_o("bovada", -105, age_min=60), _o("draftkings", -110, age_min=59)])        # exactly max age: expired
    assert edge["excluded"] == {"bovada": "QUOTE_EXPIRED"} and pd.Timestamp(edge["featured"]["valid_until"]) > NOW


def test_8_unverified_destination_gives_no_link_verified_gives_redirect_only():
    f = _sel([_o("bovada", -110)])["featured"]
    assert f["link"] is None and f["link_status"] == "REDIRECT_UNVERIFIED"
    r = _reg()
    r["redirect"].update(status=OS.VERIFIED, base_url=None)
    assert OS.link(r, "bovada") == (None, "REDIRECT_BASE_UNCONFIRMED")
    r["redirect"]["base_url"] = "https://example.test"
    assert OS.link(r, "bovada") == (None, "BOOK_LINK_UNVERIFIED")
    rv = _reg(verified=True)
    url, st = OS.link(rv, "betonlineag")
    assert st == OS.VERIFIED and url == "https://example.test/click/betonline-ag"
    assert OS.link(rv, "draftkings") == (None, "NO_APPROVED_DESTINATION")          # non-affiliates never get a link
    assert _sel([_o("draftkings", -110)], reg=rv)["featured"]["link"] is None
    bad = _reg(verified=True)
    bad["affiliates"][0]["redirect_book"] = "bovada&x=<script>"
    assert OS.link(bad, "bovada") == (None, "DESTINATION_MALFORMED")
    bad = _reg(verified=True)
    bad["redirect"]["path"] = "/tools/go.php?book="
    assert OS.link(bad, "bovada") == (None, "DESTINATION_MALFORMED")
    bad = _reg(verified=True)
    bad["redirect"]["base_url"] = "http://example.test"
    assert OS.link(bad, "bovada") == (None, "DESTINATION_MALFORMED")
