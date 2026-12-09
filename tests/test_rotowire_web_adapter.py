"""RotoWire WEB availability adapter (prod/rotowire_web_acquire.py). CI-safe: network-free SYNTHETIC fixtures in the
page structure observed 2026-11-08 (news-update blocks; injury-report table rows); no real session, no model change."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import (config as PC, inputs as IN, lifecycle as L, rotowire_feed as RW,
                               rotowire_web_acquire as W)

T0 = datetime(2026, 11, 10, 15, 0, tzinfo=timezone.utc)
TIP = pd.Timestamp("2026-11-11T00:30:00Z")
CUT = TIP - pd.Timedelta(hours=1)
COOKIE_SECRET = "rw-session-SENTINEL-9f8e7d6c5b4a"
GAMES = pd.DataFrame({"canonical_game_id": ["G1"], "home_team_id": ["T1"], "away_team_id": ["T2"],
                      "feature_cutoff": [CUT], "start_time": [TIP]})


# ============================================================================ synthetic pages
def item(pid, name, team, pos, inj, headline, summary, date="November 9, 2026", locked=True, ts_attr=None, slug=None):
    slug = slug or name.lower().replace(" ", "-")
    ana = ('<b>ANALYSIS</b><br><a href="/subscribe/">Subscribe now</a> to instantly reveal our take on this news.'
           if locked else "<b>ANALYSIS</b><br>Synthetic subscriber analysis.")
    ts = f' data-datetime="{ts_attr}"' if ts_attr else ""
    link = f'/cbasketball/player/{slug}-{pid}' if pid else f'/cbasketball/player/{slug}'
    return f'''<div class="news-update is-injured">
  <div class="news-update__top"><img class="news-update__logo" src="x.png" alt="{team}">
    <div class="news-update__playerhead"><a class="news-update__player-link" href="{link}">{name}</a>
      <div class="news-update__headline">{headline}</div></div></div>
  <div class="news-update__meta"><div><b class="news-update__pos">{pos}</b>{team}</div><div class="news-update__inj">{inj}</div></div>
  <div class="news-update__main"><div class="news-update__timestamp"{ts}>{date}</div>
    <div class="news-update__news">{summary}</div><div class="news-update__analysis">{ana}</div></div>
</div>'''


def page(body="", logged_in=True):
    flag = "true" if logged_in else "false"
    return f"<html><head><title>T</title><script>window.rwUserLoggedIn = {flag};</script></head><body>{body}</body></html>"


def news_page(*items, logged_in=True):
    return page('<div class="news-list">' + "".join(items) + "</div>", logged_in)


def row(pid, first, last, team, pos, inj, status, ret="Nov 20", url=True):
    r = {"ID": pid, "firstname": first, "lastname": last, "player": f"{first} {last}", "team": team, "position": pos,
         "injury": inj, "status": status, "rDate": ret}
    if url:
        r["playerURL"] = f"/cbasketball/player/{first.lower()}-{last.lower()}-{pid}"
    return r


DEFAULT_NEWS_ITEMS = (
    item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out Tuesday", "Doe (knee) is out Tuesday against Away St."),
    item("201", "Kai Ito", "Away St", "C", "Ankle", "Game-time decision", "Ito (ankle) is a game-time decision."))
DEFAULT_NEWS = news_page(*DEFAULT_NEWS_ITEMS)
DEFAULT_ROWS = [row("101", "Jon", "Doe", "Home U", "G", "Knee", "Out"),
                row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]


class Resp:
    def __init__(self, content, status=200, url=None, history=()):
        self.content = content.encode() if isinstance(content, str) else content
        self.status_code, self.url, self.history, self.headers = status, url, list(history), {"Content-Type": "text/html"}


class Site:
    """url -> Resp. Pages can be replaced between acquisitions."""

    def __init__(self, news=DEFAULT_NEWS, rows=DEFAULT_ROWS, report=None):
        self.set(news=news, rows=rows, report=report or page())
        self.calls = []

    def set(self, news=None, rows=None, report=None):
        if news is not None:
            self.news = news if isinstance(news, Resp) else Resp(news, url=W.NEWS_URL)
        if rows is not None:
            self.table = rows if isinstance(rows, Resp) else Resp(json.dumps(rows), url=W.SNAPSHOT_TABLE_URL)
        if report is not None:
            self.report = report if isinstance(report, Resp) else Resp(report, url=W.SNAPSHOT_PAGE_URL)

    def __call__(self, url):
        self.calls.append(url)
        return {W.NEWS_URL: self.news, W.SNAPSHOT_TABLE_URL: self.table, W.SNAPSHOT_PAGE_URL: self.report}[url]


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        self.t += timedelta(seconds=1)
        return self.t


@pytest.fixture
def ctx():
    teams = pd.DataFrame({"canonical_team_id": ["T1", "T2"], "school": ["Home U", "Away St"],
                          "display_name": ["Home U", "Away St"], "mascot": [None, None]})
    roster = pd.DataFrame([("P1", "T1", "Jon", "Doe", "Jon Doe", "Guard"), ("P2", "T1", "Ann", "Lee", "Ann Lee", "Forward"),
                           ("P5", "T2", "Kai", "Ito", "Kai Ito", "Center"), ("P6", "T2", "Max", "Ray", "Max Ray", "Guard")],
                          columns=["canonical_player_id", "canonical_team_id", "first_name", "last_name", "player_name",
                                   "position"])
    return RW.IdentityContext(teams, roster)


@pytest.fixture
def env(tmp_path, ctx):
    d = {"root": tmp_path / "web", "ledger": tmp_path / "rw_requests.jsonl", "maps": tmp_path / "maps",
         "store": RW.EventStore(tmp_path / "events"), "clock": Clock(), "ctx": ctx, "tmp": tmp_path}

    def run(site, ingest=True, automap=True):
        client = W.WebClient(get=site, clock=d["clock"])
        return W.acquire(client, d["ctx"], store=d["store"], root=d["root"], ledger_path=d["ledger"],
                         map_root=d["maps"], ingest=ingest, automap=automap)
    d["run"] = run
    return d


def processed(env, ep):
    return [e for e in W.OS.read_jsonl(env["ledger"]) if e.get("endpoint") == ep and e.get("status") == "PROCESSED"]


def state(env, as_of=None):
    return RW.player_state(env["store"].frame(), as_of or (env["clock"].t + timedelta(minutes=1)))


# ============================================================================ 1-4 field parsing
def test_01_player_id_extraction_from_url():
    assert W.player_id_from_url("/cbasketball/player/guillermo-del-pino-25918") == "25918"
    assert W.player_id_from_url("https://www.rotowire.com/cbasketball/player/joe-grahovac-25672/") == "25672"
    assert W.player_id_from_url("\\/cbasketball\\/player\\/cade-krueger-28336") == "28336"
    assert W.player_id_from_url("/cbasketball/player/o-neal-jr-7?x=1") == "7"
    for bad in (None, "", "/cbasketball/player/no-id", "/basketball/player/nba-guy-123", "/cbasketball/team/x-5"):
        assert W.player_id_from_url(bad) is None


def test_02_03_04_team_position_injury_parsing():
    html = news_page(item("101", "Jon Doe", "St. Bonaventure", "G-F", "Lower Body", "Remains out", "Doe is still out."))
    items, stats = W.parse_news_html(html, T0.isoformat(), "sha")
    i = items[0]
    assert (i["team_name"], i["position"], i["injury"]) == ("St. Bonaventure", "G-F", "Lower Body")
    assert i["player_name"] == "Jon Doe" and i["provider_player_id"] == "101"
    assert stats == {"blocks": 1, "items": 1, "items_missing_elements": 0, "items_without_provider_id": 0,
                     "items_without_displayed_date": 0}
    rows = W.parse_snapshot_table(json.dumps([row("9", "A", "B", "USC", "F", "Groin", "Out")]).encode(), "t", "s")
    assert (rows[0]["team_name"], rows[0]["position"], rows[0]["injury"], rows[0]["provider_player_id"]) == \
        ("USC", "F", "Groin", "9")
    assert W.position_of(" c ") == "C" and W.position_of("F/C") == "F/C"


# ============================================================================ 5 / 21 / 22 status normalization
@pytest.mark.parametrize("label,norm", [
    ("Out", "OUT"), ("Out For Season", "LONG_TERM_OUT"), ("Out Indefinitely", "LONG_TERM_OUT"),
    ("Suspension", "SUSPENDED"), ("Inactive", "UNAVAILABLE"), ("Redshirt", "LONG_TERM_OUT"),
    ("Game Time Decision", "GTD"), ("Questionable", "QUESTIONABLE"), ("Doubtful", "DOUBTFUL"),
    ("Day-To-Day", "QUESTIONABLE"), ("Status Unknown", "QUESTIONABLE"), ("GTD", "GTD"), ("Q", "QUESTIONABLE"),
    ("Something New", "UNKNOWN"), (None, "UNKNOWN"), ("", "UNKNOWN")])
def test_05_snapshot_status_normalization(label, norm):
    assert W.normalize_web_status(label) == norm


@pytest.mark.parametrize("headline,summary,norm", [
    ("Ruled out Friday", "Smith (knee) is out Friday against State.", "OUT"),
    ("Won't play Saturday", "Smith won't play Saturday.", "OUT"),
    ("Will not appear", "Smith will not appear Tuesday.", "OUT"),
    ("Inactive Monday", "Smith is inactive Monday.", "UNAVAILABLE"),
    ("Remains out", "Smith (leg) is still out for the Bonnies.", "OUT"),
    ("Will miss several weeks", "Smith will miss several weeks with a fracture.", "LONG_TERM_OUT"),
    ("Out for season", "Smith will be out for the rest of the season.", "LONG_TERM_OUT"),
    ("Shut down", "Smith has been shut down for the season.", "LONG_TERM_OUT"),
    ("Shut down for 2026-27", "Smith (knee) is out for the 2026-27 season with a torn ACL.", "LONG_TERM_OUT"),
    ("Suspended indefinitely", "Smith is suspended for violating team rules.", "SUSPENDED"),
    ("Ineligible this season", "Smith is ineligible after his waiver was denied.", "UNAVAILABLE"),
    ("Being held out", "Smith is being held out as a precaution.", "OUT")])
def test_21_out_like_text_is_confirmed_unavailable(headline, summary, norm):
    c = W.classify_news(headline, summary)
    assert c["normalized_status"] == norm
    assert RW.interface_status(norm) in IN.UNAVAILABLE


@pytest.mark.parametrize("headline,summary,norm", [
    ("Game-time decision", "Smith is a game-time decision Friday.", "GTD"),
    ("Questionable Saturday", "Smith is questionable for Saturday.", "QUESTIONABLE"),
    ("Doubtful Friday", "Smith is doubtful against State.", "DOUBTFUL"),
    ("Could return Tuesday", "Smith could return Tuesday.", "RETURN_DESIGNATION"),
    ("May play", "Smith may play Saturday.", "QUESTIONABLE"),
    ("Status uncertain", "Smith's status is unknown for Friday.", "QUESTIONABLE"),
    ("Day-to-day", "Smith is considered day-to-day.", "QUESTIONABLE"),
    ("Still fighting for eligibility", "Smith (not injury related) is still fighting for eligibility.", "QUESTIONABLE"),
    ("Awaiting waiver", "Smith is awaiting an NCAA waiver.", "QUESTIONABLE")])
def test_22_uncertain_text_stays_unresolved(headline, summary, norm):
    c = W.classify_news(headline, summary)
    assert c["normalized_status"] == norm and norm in RW.UNRESOLVED


def test_classifier_ambiguity_and_scrubbing_fail_closed():
    assert W.classify_news("Out Friday", "Smith is out Friday but could return Sunday.")["normalized_status"] == "UNKNOWN"
    assert W.classify_news("Update", "Smith is out of his walking boot.")["normalized_status"] == "NO_STATUS"
    assert W.classify_news("Practices", "Smith worked out with the team.")["normalized_status"] == "NO_STATUS"
    assert W.classify_news("Cleared", "Smith has been cleared to play Saturday.")["normalized_status"] == "ACTIVE"
    assert W.classify_news("Won't be available", "Smith won't be available.")["normalized_status"] == "OUT"


# ============================================================================ 6 / 7 / 25 timestamps
def test_06_25_date_only_publication_never_becomes_a_time(env):
    r = env["run"](Site())
    assert r["news_status"] == "PROCESSED", r
    items = W.OS.read_jsonl(env["root"] / "news_items.jsonl")
    assert all(i["provider_displayed_date"] == "2026-11-09" and i["provider_timestamp"] is None
               and i["provider_timestamp_status"] == "DATE_ONLY" and i["effective_known_at"] == i["collected_at_utc"]
               for i in items)
    news = [e for e in env["store"].load() if e["event_kind"] == "NEWS_UPDATE"]
    assert news and all(e["source_datetime"] is None and e["knowable_at"] == e["collected_at_utc"] for e in news)
    blob = (env["root"] / "news_items.jsonl").read_text() + env["store"].path.read_text()
    for fake in ("2026-11-09T00:00:00", "2026-11-09T12:00:00", "2026-11-09T23:59:59", "2026-11-09 00:00"):
        assert fake not in blob


def test_07_exact_provider_timestamp_is_used_when_present(env):
    html = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Tuesday.",
                          ts_attr="2026-11-10T14:05:00-05:00"))
    items, _ = W.parse_news_html(html, T0.isoformat(), "s")
    assert items[0]["provider_timestamp"] == "2026-11-10T19:05:00+00:00"
    assert items[0]["provider_timestamp_status"] == "OK"
    naive = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out.", ts_attr="2026-11-10T14:05:00"))
    assert W.parse_news_html(naive, T0.isoformat(), "s")[0][0]["provider_timestamp"] is None   # no zone: not guessed
    env["run"](Site(news=html))
    e = [x for x in env["store"].load() if x["event_kind"] == "NEWS_UPDATE"][0]
    assert e["source_datetime"] == "2026-11-10T19:05:00+00:00"
    assert pd.Timestamp(e["knowable_at"]) == max(pd.Timestamp(e["collected_at_utc"]), pd.Timestamp(e["source_datetime"]))


# ============================================================================ 8 / 19 / 24 append-only news stream
def test_08_multiple_updates_for_one_player_are_separate_events(env):
    html = news_page(   # page order: newest first
        item("101", "Jon Doe", "Home U", "G", "Knee", "Questionable Tuesday", "Doe is questionable Tuesday.",
             date="November 10, 2026"),
        item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Saturday.", date="November 8, 2026"))
    env["run"](Site(news=html, rows=[row("101", "Jon", "Doe", "Home U", "G", "Knee", "Questionable")]))
    news = [e for e in env["store"].load() if e["event_kind"] == "NEWS_UPDATE"]
    assert [e["normalized_status"] for e in sorted(news, key=lambda e: e["seq"])] == ["OUT", "QUESTIONABLE"]
    s = state(env).set_index("rotowire_player_id").loc["101"]
    assert s["news_status"] == "QUESTIONABLE" and s["effective_status"] == "QUESTIONABLE"


def test_19_append_only_only_genuinely_new_records(env):
    env["run"](Site())
    before = env["store"].path.read_bytes()
    items_before = (env["root"] / "news_items.jsonl").read_bytes()
    n0 = len(env["store"].load())
    env["run"](Site())                                                   # identical pages: nothing new
    assert env["store"].path.read_bytes() == before and len(env["store"].load()) == n0
    newer = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Questionable now", "Doe is questionable Friday.",
                           date="November 10, 2026"),
                      item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out Tuesday", "Doe (knee) is out Tuesday against Away St."),
                      item("201", "Kai Ito", "Away St", "C", "Ankle", "Game-time decision", "Ito (ankle) is a game-time decision."))
    r = env["run"](Site(news=newer))
    assert r["news_new_items"] == 1 and r["news_events_new"] == 1
    assert env["store"].path.read_bytes().startswith(before)            # earlier lines never rewritten
    assert (env["root"] / "news_items.jsonl").read_bytes().startswith(items_before)


def test_24_disappearance_from_news_is_not_active(env):
    env["run"](Site())
    assert state(env).set_index("rotowire_player_id").loc["101", "effective_status"] == "OUT"
    env["run"](Site(news=news_page(item("201", "Kai Ito", "Away St", "C", "Ankle", "Game-time decision",
                                        "Ito (ankle) is a game-time decision."))))      # overlapping window, 101 gone
    s = state(env).set_index("rotowire_player_id")
    assert s.loc["101", "effective_status"] == "OUT" and s.loc["101", "news_status"] == "OUT"   # still the last news
    env["run"](Site(rows=[row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]))   # off the list too
    s = state(env).set_index("rotowire_player_id")
    assert s.loc["101", "snapshot_status"] == RW.NOT_LISTED
    assert s.loc["101", "effective_status"] != "ACTIVE" and s.loc["101", "gate"] == RW.GATE_CONFLICT


# ============================================================================ 9 / 10 reconciliation
def test_09_snapshot_and_news_agree(env):
    env["run"](Site())
    s = state(env).set_index("rotowire_player_id")
    assert s.loc["101", ["effective_status", "gate", "news_status", "snapshot_status"]].tolist() == ["OUT", "", "OUT", "OUT"]
    assert s.loc["201", "effective_status"] == "GTD" and s.loc["201", "gate"] == RW.GATE_UNCERTAIN


def test_10_snapshot_news_conflict_preserves_both_and_gates(env):
    env["run"](Site(rows=[row("101", "Jon", "Doe", "Home U", "G", "Knee", "Game Time Decision"),
                          row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]))
    s = state(env).set_index("rotowire_player_id").loc["101"]
    assert s["news_status"] == "OUT" and s["snapshot_status"] == "GTD"
    assert s["effective_status"] == "UNKNOWN" and s["gate"] == RW.GATE_CONFLICT
    kinds = {e["event_kind"] for e in env["store"].load() if e["rotowire_player_id"] == "101"}
    assert kinds == {"NEWS_UPDATE", "SNAPSHOT_OBSERVATION"}


# ============================================================================ 11 / 12 identity
def test_11_unknown_player_id_fails_closed(env):
    html = news_page(item("999", "Ghost Player", "Home U", "G", "Knee", "Ruled out", "Player is out Tuesday."))
    env["run"](Site(news=html, rows=[row("999", "Ghost", "Player", "Home U", "G", "Knee", "Out")]))
    s = state(env).set_index("rotowire_player_id").loc["999"]
    assert s["identity_resolution_status"] == "UNMATCHED" and s["canonical_player_id"] is None
    assert [e["identity_method"] for e in env["store"].load()][0] == "PROVIDER_ID_UNMAPPED"
    fr, reasons = RW.availability_frame(env["store"].frame(), GAMES, env["clock"].t + timedelta(minutes=1))
    assert reasons["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"] and fr.empty
    review = W.OS.read_jsonl(env["maps"] / "rotowire_web_map_review.jsonl")
    assert any(x["kind"] == "PLAYER" and x["rotowire_player_id"] == "999" for x in review)


def test_11b_no_name_fallback_without_the_persisted_map(env):
    env["run"](Site(), automap=False)                       # maps never extended -> nothing resolves by name
    assert {e["identity_resolution_status"] for e in env["store"].load()} == {"UNMATCHED"}
    env2 = W.WebIdentity(env["ctx"], env["maps"])
    assert env2.resolve({"team_name": "Home U", "rotowire_player_id": "101"})["identity_method"] == "TEAM_UNMAPPED"


def test_12_unknown_team_fails_closed_and_is_logged(env):
    html = news_page(item("101", "Jon Doe", "Mystery College", "G", "Knee", "Ruled out", "Doe is out Tuesday."))
    env["run"](Site(news=html, rows=[row("101", "Jon", "Doe", "Mystery College", "G", "Knee", "Out")]))
    e = env["store"].load()[0]
    assert e["team_resolution"] == "TEAM_UNMAPPED" and e["canonical_team_id"] is None
    _, reasons = RW.availability_frame(env["store"].frame(), GAMES, env["clock"].t + timedelta(minutes=1))
    assert reasons["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    review = W.OS.read_jsonl(env["maps"] / "rotowire_web_map_review.jsonl")
    assert any(x["kind"] == "TEAM" and x["rotowire_team_name"] == "Mystery College" for x in review)


def test_maps_are_persisted_append_only_and_never_overwritten(env):
    env["run"](Site())
    tm = pd.read_csv(env["maps"] / W.TEAM_MAP_FILE, dtype=str)
    pm = pd.read_csv(env["maps"] / W.PLAYER_MAP_FILE, dtype=str)
    assert set(tm["rotowire_team_name"]) == {"Home U", "Away St"} and set(tm["method"]) == {"EXACT_NORMALIZED_TEAM_NAME"}
    assert dict(zip(pm["rotowire_player_id"], pm["canonical_player_id"])) == {"101": "P1", "201": "P5"}
    before = ((env["maps"] / W.TEAM_MAP_FILE).read_bytes(), (env["maps"] / W.PLAYER_MAP_FILE).read_bytes())
    env["run"](Site())
    assert ((env["maps"] / W.TEAM_MAP_FILE).read_bytes(), (env["maps"] / W.PLAYER_MAP_FILE).read_bytes()) == before
    assert {e["identity_method"] for e in env["store"].load()} == {"EXPLICIT_WEB_PLAYER_MAP"}


# ============================================================================ 13-16 fail closed
def _no_processed(env):
    return not processed(env, "news_injuries") and not processed(env, "snapshot") and not env["store"].load()


def test_13_login_redirect_fails_closed(env):
    login = Resp(page(logged_in=False), url="https://www.rotowire.com/subscribe/login/")
    r = env["run"](Site(news=login, report=login, rows=Resp("<html></html>", url="https://www.rotowire.com/subscribe/login/")))
    assert r["reasons"] == [W.R_LOGIN_REDIRECT, W.R_LOGIN_REDIRECT] and r["auth"] == "FAIL"
    assert _no_processed(env)
    assert {e["reason"] for e in W.OS.read_jsonl(env["ledger"]) if e["status"] == "FAILED"} == {W.R_LOGIN_REDIRECT}


def test_14_subscription_wall_and_logged_out_session_fail_closed(env):
    teaser = [row(str(i), "A", f"B{i}", "Home U", "G", "Knee", "Out", ret="<i>Subscribers Only</i>") for i in range(5)]
    r = env["run"](Site(rows=teaser))
    assert W.R_SUBSCRIPTION_WALL in r["reasons"] and r["snapshot_status"] == "FAILED"
    assert not processed(env, "snapshot")
    r = env["run"](Site(news=news_page(logged_in=False), report=page(logged_in=False)))
    assert r["reasons"] == [W.R_SESSION_EXPIRED, W.R_SESSION_EXPIRED]


def test_15_empty_responses_never_mean_everyone_healthy(env):
    r = env["run"](Site(news=Resp("", url=W.NEWS_URL), rows=[]))
    assert r["reasons"] == [W.R_EMPTY, W.R_EMPTY] and _no_processed(env)
    with pytest.raises(W.WebAcquisitionFailure) as e:
        W.parse_snapshot_table(b"[]", "t", "s")
    assert e.value.reason == W.R_EMPTY


def test_16_dom_or_schema_change_fails_closed(env):
    r = env["run"](Site(news=page('<div class="totally-new-layout">x</div>'),
                        rows=[{"name": "x", "state": "Out"}]))
    assert r["reasons"] == [W.R_NEWS_MISSING, W.R_SCHEMA] and _no_processed(env)
    r = env["run"](Site(news="<html><body>" + item("1", "A B", "Home U", "G", "K", "Out", "A is out.") + "</body></html>"))
    assert r["reasons"][0] == W.R_AUTH_MARKER
    broken = news_page(*['<div class="news-update"><div class="news-update__headline">x</div></div>'] * 5,
                       item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out."))
    assert W.R_SCHEMA in env["run"](Site(news=broken))["reasons"]
    no_ids = news_page(*[item(None, f"P {chr(97 + i)}", "Home U", "G", "K", "Out", "P is out.") for i in range(5)])
    assert W.R_ID_MISSING in env["run"](Site(news=no_ids))["reasons"]
    challenge = Resp("<html><head><title>Just a moment...</title></head></html>", status=403, url=W.NEWS_URL)
    assert env["run"](Site(news=challenge))["reasons"][0] == W.R_HTTP


def test_row_count_collapse_fails_closed(env):
    big = [row(str(1000 + i), "N", f"X{i}", "Home U", "G", "Knee", "Out") for i in range(60)]
    for _ in range(3):
        assert env["run"](Site(rows=big))["snapshot_status"] == "PROCESSED"
    r = env["run"](Site(rows=big[:5]))
    assert W.R_COLLAPSE in r["reasons"] and r["snapshot_status"] == "FAILED"


# ============================================================================ 17 stale / 18 dedupe / 23 postgame
def test_17_stale_feed_fails_the_game_closed(env):
    env["run"](Site())
    ent = W.OS.read_jsonl(env["ledger"])
    near = TIP - pd.Timedelta(minutes=50)            # inside 1 h of tip: 20-minute bound
    assert RW.freshness(ent, GAMES, near)["game_reasons"]["G1"] == ["AVAILABILITY_STALE"]
    fresh_at = pd.Timestamp(env["clock"].t) + pd.Timedelta(minutes=5)
    g = GAMES.assign(start_time=[fresh_at + pd.Timedelta(hours=2)])
    assert RW.freshness(ent, g, fresh_at)["game_reasons"]["G1"] == []
    assert RW.freshness([], GAMES, near)["game_reasons"]["G1"] == ["AVAILABILITY_FEED_UNAVAILABLE"]


def test_18_duplicate_content_sha_is_stored_once_metadata_kept(env):
    env["run"](Site())
    env["run"](Site())
    day = env["root"] / "raw" / T0.date().isoformat()
    metas = sorted(day.glob("*.meta.json"))
    payloads = sorted(day.glob("*.gz"))
    assert len(metas) == 6 and len(payloads) == 3                    # 2 acquisitions x 3 pages; 3 distinct contents
    m = [json.loads(p.read_text()) for p in metas]
    assert sum(x["payload_created"] for x in m) == 3
    assert {x["http_status"] for x in m} == {200} and all(x["parser_version"] == W.PARSER_VERSION for x in m)
    assert W.read_payload(metas[0]).startswith(b"<html>") or W.read_payload(metas[0]).startswith(b"[")


def test_23_dnp_postgame_text_is_never_pregame_evidence(env):
    html = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Doesn't play Saturday",
                          "Doe (knee) didn't play Saturday against Away St."),
                     item("201", "Kai Ito", "Away St", "C", "Ankle", "Scores 20", "Ito scored 20 points in his return."))
    c = W.classify_news("Doesn't play Saturday", "Doe (knee) didn't play Saturday against Away St.")
    assert c["normalized_status"] == "POSTGAME_ONLY"
    env["run"](Site(news=html, rows=[row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]))
    ev = env["store"].frame()
    assert set(ev.loc[ev["event_kind"] == "NEWS_UPDATE", "normalized_status"]) == {"POSTGAME_ONLY"}
    u = RW.usable(ev, env["clock"].t + timedelta(minutes=1))
    assert not u["normalized_status"].isin(RW.POSTGAME).any()
    fr, _ = RW.availability_frame(ev, GAMES, env["clock"].t + timedelta(minutes=1))
    assert "101" not in set(fr["rotowire_player_id"]) and not fr["status"].isin(RW.POSTGAME).any()


# ============================================================================ 20 no invented P(play)
def test_20_no_invented_p_play(env):
    env["run"](Site())
    fr, _ = RW.availability_frame(env["store"].frame(), GAMES, env["clock"].t + timedelta(minutes=1))
    assert "p_play" not in fr.columns
    assert dict(zip(fr["player_id"], fr["status"])) == {"P1": "OUT", "P5": "GTD"}
    rows = pd.DataFrame({"game_id": ["G1"] * 4, "team_id": ["T1", "T1", "T2", "T2"], "player_id": ["P1", "P2", "P5", "P6"],
                         "p_play": [0.91, 0.8, 0.77, 0.6], "min_mu": [30.0, 10.0, 12.0, 8.0], "min_sigma": [5.0] * 4,
                         "role_diagnostic": ["TOP5_MINUTES", "BENCH", "BENCH", "BENCH"]})
    for s in IN.L.STATS:
        rows[f"{s}_mu"] = 1.0
    out, flags = IN.apply_availability(rows, fr)
    o = out.set_index("player_id")
    # S10 B1 (owner-ratified Gate 3): the provider supplies no P(play); GTD applies the fitted logit shift -0.86 to the
    # model's own P(play); every other row is exactly unchanged and the pre-availability value is kept in p_play_base.
    # owner 2026-11-29: GTD shift is SHADOW-only -> official P(play) exactly unchanged; shadow column carries -0.86
    gtd = 1 / (1 + np.exp(-(np.log(0.77 / 0.23) + IN.SHADOW_STATUS_LOGIT_DELTA["GTD"])))
    assert IN.STATUS_LOGIT_DELTA == {} and IN.SHADOW_STATUS_LOGIT_DELTA == {"GTD": -0.86}
    # S11 owner amendment §7: the confirmed-unavailable P1 is P(play) 0 (official and shadow); the model value stays in p_play_base
    assert np.allclose(o["p_play"].to_numpy(), [0.0, 0.8, 0.77, 0.6]) and np.allclose(o["p_play_base"].to_numpy(), [0.91, 0.8, 0.77, 0.6])
    assert np.allclose(o["p_play_shadow_s10"].to_numpy(), [0.0, 0.8, gtd, 0.6])
    assert o.loc["P1", "player_suppression"] == "CONFIRMED_UNAVAILABLE"
    assert o.loc["P5", "player_suppression"] == "" and o.loc["P5", "availability_gate"] == RW.GATE_UNCERTAIN
    assert "UNSUPPORTED_ROTATION_SHOCK" in flags["G1"]["reasons"]


# ============================================================================ 26 determinism + provenance + secrets
def test_26_repeat_parsing_is_deterministic():
    a = W.parse_news_html(DEFAULT_NEWS, T0.isoformat(), "s")
    b = W.parse_news_html(DEFAULT_NEWS, T0.isoformat(), "s")
    assert a == b and [i["item_key"] for i in a[0]] == [i["item_key"] for i in b[0]]
    t = json.dumps(DEFAULT_ROWS).encode()
    assert W.parse_snapshot_table(t, "c", "s") == W.parse_snapshot_table(t, "c", "s")


def test_events_carry_web_provenance_not_api_paths(env):
    env["run"](Site())
    for e in env["store"].load():
        assert e["acquisition_source"] == "ROTOWIRE_WEB" and e["source_endpoint"] in (W.NEWS_URL, W.SNAPSHOT_TABLE_URL)
        assert "api.rotowire.com" not in json.dumps(e)
    led = W.OS.read_jsonl(env["ledger"])
    assert {e["provider"] for e in led} == {"rotowire-web"} and {e["endpoint"] for e in led} == {"news_injuries", "snapshot"}


def test_acceptance_mode_writes_evidence_but_no_event_map_or_ledger(env):
    r = env["run"](Site(), ingest=False)
    s = W.acceptance_summary(r, env["ctx"], env["maps"])
    assert s["ROTOWIRE_WEB_LIVE_ACCEPTANCE"] == "PASS" and s["SNAPSHOT_ROWS"] == 2 and s["NEWS_ROWS"] == 2
    assert s["PLAYER_ID_EXTRACTION_RATE"] == 1.0 and s["TEAM_MAPPING_RATE"] == 1.0 and s["PLAYER_MAPPING_RATE"] == 1.0
    assert not env["store"].load() and not env["ledger"].exists() and not env["maps"].exists()
    assert list((env["root"] / "raw").rglob("*.meta.json"))


def test_cookie_session_file_rules_and_no_secret_leaks(env, tmp_path):
    ck = tmp_path / "rw.cookies"
    ck.write_text(f"Cookie: rw_session={COOKIE_SECRET}; other=1\n")
    os.chmod(ck, 0o644)
    with pytest.raises(W.WebAcquisitionFailure) as e:
        W.WebClient(cookie_file=ck).check()
    assert e.value.reason == W.R_SESSION_INSECURE and COOKIE_SECRET not in str(e.value)
    os.chmod(ck, 0o600)
    c = W.WebClient(cookie_file=ck)
    c.check()
    assert {x.name for x in c.session.cookies} == {"rw_session", "other"}
    ns = tmp_path / "ns.cookies"
    ns.write_text(f"# Netscape\n.rotowire.com\tTRUE\t/\tTRUE\t0\trw_session\t{COOKIE_SECRET}\n"
                  f".example.com\tTRUE\t/\tTRUE\t0\tforeign\tx\n")
    assert [x[0] for x in W._load_cookie_file(ns)] == ["rw_session"]
    with pytest.raises(W.WebAcquisitionFailure) as e:
        W.WebClient(cookie_file=tmp_path / "absent").check()
    assert e.value.reason == W.R_SESSION_MISSING
    r = W.acquire(W.WebClient(cookie_file=tmp_path / "absent", clock=Clock()), env["ctx"], store=env["store"],
                  root=env["root"], ledger_path=env["ledger"], map_root=env["maps"])
    assert r["reasons"] == [W.R_SESSION_MISSING] and _no_processed(env)
    env["run"](Site())
    for p in tmp_path.rglob("*"):
        if p.is_file() and p not in (ck, ns):
            data = p.read_bytes()
            assert COOKIE_SECRET.encode() not in data, p


def test_url_allowlist():
    with pytest.raises(W.WebAcquisitionFailure):
        W.WebClient(get=lambda u: None).fetch("https://www.rotowire.com/cbasketball/something-else.php")


# ============================================================================ source selection + lifecycle wiring
def test_rotowire_source_selection(monkeypatch, tmp_path):
    monkeypatch.delenv("ROTOWIRE_SOURCE", raising=False)
    assert PC.rotowire_source() is None
    for v, want in (("disabled", "DISABLED"), ("WEB", "WEB"), (" api ", "API")):
        monkeypatch.setenv("ROTOWIRE_SOURCE", v)
        assert PC.rotowire_source() == want
    monkeypatch.setenv("ROTOWIRE_SOURCE", "SCRAPE")
    with pytest.raises(ValueError):
        PC.rotowire_source()
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod")
    monkeypatch.setenv("ROTOWIRE_SOURCE", "DISABLED")
    monkeypatch.setenv("ROTOWIRE_API_KEY", "dummy-not-a-key")
    assert L.rotowire_state(life) == "DISABLED"
    monkeypatch.setenv("ROTOWIRE_SOURCE", "WEB")
    monkeypatch.delenv("ROTOWIRE_API_KEY")
    monkeypatch.delenv(PC.ROTOWIRE_WEB_COOKIE_ENV, raising=False)
    assert L.rotowire_state(life) == "BLOCKED_NO_WEB_SESSION"             # WEB never needs ROTOWIRE_API_KEY
    monkeypatch.setenv(PC.ROTOWIRE_WEB_COOKIE_ENV, str(tmp_path / "ck"))
    assert L.rotowire_state(life) == "DISABLED_WEB_ACCEPTANCE_NOT_PASSED"
    W.OS.write_json(tmp_path / "ops" / "markers" / W.ACCEPTANCE_MARKER, {"status": "FAIL"})
    assert L.rotowire_state(life) == "DISABLED_WEB_ACCEPTANCE_NOT_PASSED"
    W.OS.write_json(tmp_path / "ops" / "markers" / W.ACCEPTANCE_MARKER, {"status": "PASS"})
    assert L.rotowire_state(life) == "ENABLED"
    monkeypatch.delenv("ROTOWIRE_SOURCE")
    assert L.rotowire_state(life) == "BLOCKED_NO_KEY"                     # unset: the legacy rule, unchanged


def test_refresh_runs_web_acquisition_only_when_web_enabled(monkeypatch, tmp_path, ctx):
    calls = []
    monkeypatch.setattr(L, "forecast", lambda life, window, **kw: {"status": "NO_FORECAST_DUE", "rotowire_refresh": L.rotowire_state(life)})
    monkeypatch.setattr(L, "exports_for", lambda life, day, historical="always": {})
    monkeypatch.setattr(L, "web_acquire", lambda life: calls.append(1) or {"auth": "PASS"})
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: T0)
    for src in (None, "DISABLED", "API"):
        if src:
            monkeypatch.setenv("ROTOWIRE_SOURCE", src)
        else:
            monkeypatch.delenv("ROTOWIRE_SOURCE", raising=False)
        L.refresh(life, "10:00")
    monkeypatch.setenv("ROTOWIRE_SOURCE", "WEB")
    monkeypatch.setenv(PC.ROTOWIRE_WEB_COOKIE_ENV, str(tmp_path / "ck"))
    L.refresh(life, "13:00")                                               # acceptance not passed: no acquisition
    assert calls == []
    W.OS.write_json(tmp_path / "ops" / "markers" / W.ACCEPTANCE_MARKER, {"status": "PASS"})
    out = L.refresh(life, "16:00")
    assert calls == [1] and out["rotowire_web_acquisition"] == {"auth": "PASS"}
    h = json.loads((tmp_path / "prod" / "health" / f"{L.et_date(T0).isoformat()}.json").read_text())
    assert h["availability_1600"]["rotowire_web_acquisition"] == {"auth": "PASS"} and h["rotowire_mode"] == "SOURCE_WEB"


# ============================================================================ Droplet runner (bash; no network)
RUN = Path(__file__).resolve().parents[1] / "deploy" / "droplet" / "bin" / "cbb-originator-run"


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "app"
    r.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True, text=True)  # noqa: E731
    g("init", "-q")
    (r / "README").write_text("x\n")
    g("add", "README")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    state = tmp_path / "state"
    state.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CBB_APP_ROOT": str(r), "CBB_STATE_ROOT": str(state),
           "CBB_EXPECTED_COMMIT": g("rev-parse", "HEAD").stdout.strip(), "CBB_VENV_DIR": str(tmp_path / "venv"),
           **{k: "1" for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                               "NUMEXPR_NUM_THREADS")}}
    return {"env": env, "state": state}


def _pre(repo, **kv):
    env = {**repo["env"], **{k: v for k, v in kv.items() if v is not None}}
    return subprocess.run(["bash", str(RUN), "preflight"], env=env, capture_output=True, text=True, timeout=60)


def test_runner_source_rules(repo):
    ck = repo["state"] / "secrets" / "rotowire_web.cookies"
    ck.parent.mkdir()
    ck.write_text("Cookie: a=b\n")
    os.chmod(ck, 0o600)
    assert _pre(repo).returncode == 0
    assert _pre(repo, ROTOWIRE_SOURCE="DISABLED").returncode == 0
    assert _pre(repo, ROTOWIRE_ENABLED="true").returncode == 3                       # legacy: still refused
    assert _pre(repo, ROTOWIRE_SOURCE="DISABLED", ROTOWIRE_ENABLED="true").returncode == 3
    assert _pre(repo, ROTOWIRE_SOURCE="API", ROTOWIRE_ENABLED="true").returncode == 3  # no API key on this host
    assert _pre(repo, ROTOWIRE_SOURCE="SCRAPE").returncode == 3
    assert _pre(repo, ROTOWIRE_SOURCE="WEB", ROTOWIRE_ENABLED="false", ROTOWIRE_WEB_COOKIE_FILE=str(ck)).returncode == 3
    assert _pre(repo, ROTOWIRE_SOURCE="WEB", ROTOWIRE_ENABLED="true").returncode == 3  # no session file configured
    assert _pre(repo, ROTOWIRE_SOURCE="WEB", ROTOWIRE_ENABLED="true",
                ROTOWIRE_WEB_COOKIE_FILE="/tmp/elsewhere.cookies").returncode == 3
    ok = _pre(repo, ROTOWIRE_SOURCE="WEB", ROTOWIRE_ENABLED="true", ROTOWIRE_WEB_COOKIE_FILE=str(ck))
    assert ok.returncode == 0 and "rotowire source WEB" in ok.stderr and "a=b" not in ok.stderr + ok.stdout
    os.chmod(ck, 0o644)
    assert _pre(repo, ROTOWIRE_SOURCE="WEB", ROTOWIRE_ENABLED="true", ROTOWIRE_WEB_COOKIE_FILE=str(ck)).returncode == 3


def test_identity_context_tolerates_missing_mascots(tmp_path, monkeypatch):
    """Regression (Droplet 2026-11-08): core.teams.mascot NULL -> pd.NA broke matching.team_index in the loader."""
    import duckdb
    from cbb_platform.prod import state as ST
    hist, inc = tmp_path / "hist.duckdb", tmp_path / "inc.duckdb"
    con = duckdb.connect(str(hist))
    con.execute("CREATE SCHEMA core; CREATE TABLE core.teams AS SELECT * FROM (VALUES ('T1','Home U','Home U',NULL),"
                "('T2','Away St','Away St','Hawks')) t(canonical_team_id, school, display_name, mascot)")
    con.close()
    con = duckdb.connect(str(inc))
    con.execute("CREATE SCHEMA core; CREATE SCHEMA flagship; CREATE TABLE core.teams AS SELECT * FROM (VALUES "
                "('T3','New U','New U')) t(canonical_team_id, school, display_name);"
                "CREATE TABLE flagship.rosters AS SELECT * FROM (VALUES (2027,'P1','T1','Jon','Doe','Jon Doe','G')) "
                "r(season, canonical_player_id, canonical_team_id, first_name, last_name, player_name, position)")
    con.close()
    monkeypatch.setattr(ST, "current", lambda root: {"increment_db": inc})
    c = RW.load_identity_context(tmp_path, hist, tmp_path / "maps")
    assert c.resolve_team({"team_name": "Home U"})[0] == "T1" and c.resolve_team({"team_name": "New U"})[0] == "T3"


# ============================================================================ curated team aliases (2026-11-08 review)
OBSERVED_ALIAS_NAMES = ["Connecticut", "Louisiana State", "Mississippi", "St. Joseph's", "Texas-Arlington",
                        "Texas-San Antonio", "UNC-Charlotte", "Wisconsin-Green Bay"]
# later reviews: name -> (canonical_display_name, verified_on, evidence acquisition)
REVIEWED_LATER = {"College of Charleston": ("Charleston Cougars", "2026-11-26", "W20261126T150008Z-66c51b")}


def aliases(**m):
    return pd.DataFrame([{"rotowire_team_name": k, "canonical_team_id": v, "canonical_display_name": "x",
                          "verified_on": "2026-11-08", "evidence": "test"} for k, v in m.items()], columns=W.ALIAS_COLS)


def test_committed_alias_file_is_exactly_the_reviewed_set_and_valid(tmp_path):
    full = W.team_aliases()
    assert sorted(full["rotowire_team_name"]) == sorted(OBSERVED_ALIAS_NAMES + list(REVIEWED_LATER))
    assert full["canonical_team_id"].str.fullmatch(r"T-[0-9a-f]{16}").all() and full["canonical_team_id"].is_unique
    for name, (disp, on, ev) in REVIEWED_LATER.items():
        r = full[full["rotowire_team_name"] == name].iloc[0]
        assert r["canonical_display_name"] == disp and r["verified_on"] == on and ev in r["evidence"]
    m = full[full["rotowire_team_name"].isin(OBSERVED_ALIAS_NAMES)].reset_index(drop=True)
    assert list(m["rotowire_team_name"]) == OBSERVED_ALIAS_NAMES
    assert m["canonical_team_id"].str.fullmatch(r"T-[0-9a-f]{16}").all() and m["canonical_team_id"].is_unique
    assert (m["verified_on"] == "2026-11-08").all() and m["evidence"].str.contains("W20261108T150352Z-60c436").all()
    expected = {"Connecticut": "UConn Huskies", "Louisiana State": "LSU Tigers", "Mississippi": "Ole Miss Rebels",
                "St. Joseph's": "Saint Joseph's Hawks", "Texas-Arlington": "UT Arlington Mavericks",
                "Texas-San Antonio": "UTSA Roadrunners", "UNC-Charlotte": "Charlotte 49ers",
                "Wisconsin-Green Bay": "Green Bay Phoenix"}
    assert dict(zip(m["rotowire_team_name"], m["canonical_display_name"])) == expected
    bad = tmp_path / "a.csv"
    m2 = pd.concat([m, m.iloc[:1]])
    m2.to_csv(bad, index=False)
    with pytest.raises(ValueError, match="duplicate"):
        W.team_aliases(bad)
    m.assign(evidence="").to_csv(bad, index=False)
    with pytest.raises(ValueError, match="required"):
        W.team_aliases(bad)
    m.drop(columns="evidence").to_csv(bad, index=False)
    with pytest.raises(ValueError, match="columns"):
        W.team_aliases(bad)


def _f(pid, first, last, team, pos="G"):
    return {"rotowire_player_id": pid, "first_name": first, "last_name": last, "team_name": team, "position": pos}


def test_alias_maps_only_the_exact_spelling_and_is_audited(ctx, tmp_path):
    al = aliases(**{"Home University": "T1"})
    res = W.extend_maps(ctx, [_f("101", "Jon", "Doe", "Home University"), _f("102", "Ann", "Lee", "Home Univ."),
                              _f("103", "Ann", "Lee", "home university")], tmp_path, aliases=al)
    tm = pd.read_csv(tmp_path / W.TEAM_MAP_FILE, dtype=str)
    assert dict(zip(tm["rotowire_team_name"], tm["method"])) == {"Home University": W.M_TEAM_ALIAS}
    assert {x["rotowire_team_name"] for x in res["review"] if x["kind"] == "TEAM"} == {"Home Univ.", "home university"}
    pm = pd.read_csv(tmp_path / W.PLAYER_MAP_FILE, dtype=str)
    assert dict(zip(pm["rotowire_player_id"], pm["canonical_player_id"])) == {"101": "P1"}   # player rule after alias
    assert W.WebIdentity(ctx, tmp_path).resolve({"team_name": "Home University", "rotowire_player_id": "101"}
                                                 )["identity_resolution_status"] == "RESOLVED"


def test_alias_conflicts_and_off_roster_alias_never_map_or_overwrite(ctx, tmp_path):
    res = W.extend_maps(ctx, [_f("101", "Jon", "Doe", "Home U"), _f("9", "A", "B", "Ghost U")], tmp_path,
                        aliases=aliases(**{"Home U": "T2", "Ghost U": "T404"}))
    why = {x["rotowire_team_name"]: x["reason"] for x in res["review"] if x["kind"] == "TEAM"}
    assert why == {"Home U": "CURATED_ALIAS_CONFLICTS_WITH_EXACT_NAME", "Ghost U": "CURATED_ALIAS_TEAM_NOT_ON_CURRENT_ROSTER"}
    assert not (tmp_path / W.TEAM_MAP_FILE).exists()
    W.extend_maps(ctx, [_f("101", "Jon", "Doe", "Home U")], tmp_path, aliases=aliases())        # persisted: Home U -> T1
    before = (tmp_path / W.TEAM_MAP_FILE).read_bytes()
    res = W.extend_maps(ctx, [_f("101", "Jon", "Doe", "Home U")], tmp_path, aliases=aliases(**{"Home U": "T2"}))
    assert (tmp_path / W.TEAM_MAP_FILE).read_bytes() == before
    assert [x["reason"] for x in res["review"]] == ["CURATED_ALIAS_CONFLICTS_WITH_PERSISTED_MAP"]


# ============================================================================ player review rules
def test_position_discrepancy_alone_does_not_reject_a_unique_exact_match_but_is_audited(ctx, tmp_path):
    res = W.extend_maps(ctx, [_f("201", "Kai", "Ito", "Away St", pos="G")], tmp_path, aliases=aliases())  # roster: Center
    pm = pd.read_csv(tmp_path / W.PLAYER_MAP_FILE, dtype=str)
    assert pm[["rotowire_player_id", "canonical_player_id", "method"]].values.tolist() == [["201", "P5", W.M_PLAYER_POS]]
    d = W.OS.read_jsonl(tmp_path / W.DISCREPANCY_FILE)
    assert len(d) == 1 and d[0]["rotowire_position"] == "G" and d[0]["roster_position"] == "Center"
    assert d[0]["canonical_player_id"] == "P5" and res["discrepancies"] == d
    W.extend_maps(ctx, [_f("201", "Kai", "Ito", "Away St", pos="G")], tmp_path, aliases=aliases())
    assert len(W.OS.read_jsonl(tmp_path / W.DISCREPANCY_FILE)) == 1                         # recorded once


def test_two_same_name_roster_rows_or_a_shared_canonical_player_stay_unresolved(tmp_path):
    teams = pd.DataFrame({"canonical_team_id": ["T1"], "school": ["Home U"], "display_name": ["Home U"], "mascot": [None]})
    roster = pd.DataFrame([("P1", "T1", "Jon", "Doe", "Jon Doe", "Guard"), ("P9", "T1", "Jon", "Doe", "Jon Doe", "Center"),
                           ("P2", "T1", "Ann", "Lee", "Ann Lee", "Forward")],
                          columns=["canonical_player_id", "canonical_team_id", "first_name", "last_name", "player_name", "position"])
    c = RW.IdentityContext(teams, roster)
    res = W.extend_maps(c, [_f("101", "Jon", "Doe", "Home U"), _f("102", "Ann", "Lee", "Home U"),
                            _f("103", "Ann", "Lee", "Home U")], tmp_path, aliases=aliases())
    why = {x["rotowire_player_id"]: x["reason"] for x in res["review"]}
    assert why == {"101": "EXACT_NAME_MULTIPLE", "102": "CANONICAL_PLAYER_ALREADY_MAPPED",
                   "103": "CANONICAL_PLAYER_ALREADY_MAPPED"}
    assert not (tmp_path / W.PLAYER_MAP_FILE).exists()


def test_unresolved_players_carry_the_exact_reason_and_are_never_guessed(ctx, tmp_path):
    res = W.extend_maps(ctx, [_f("301", "Jonathan", "Doe", "Home U"),      # near name only (same last name)
                              _f("302", "Kai", "Ito", "Home U", pos="C"),  # exact name, but on the OTHER team's roster
                              _f("303", "Zed", "Quill", "Home U")], tmp_path, aliases=aliases())
    r = {x["rotowire_player_id"]: x for x in res["review"]}
    assert r["301"]["reason"] == "NO_EXACT_NAME_ON_TEAM_ROSTER_NEAR_NAME_NOT_MAPPED"
    assert [x["canonical_player_id"] for x in r["301"]["candidates"]] == ["P1"]
    assert r["302"]["reason"] == "EXACT_NAME_ONLY_ON_OTHER_TEAM_ROSTER"
    assert r["303"]["reason"] == "NOT_ON_CURRENT_TEAM_ROSTER" and r["303"]["candidates"] == []
    assert not (tmp_path / W.PLAYER_MAP_FILE).exists()
    assert len(W.OS.read_jsonl(tmp_path / W.REVIEW_FILE)) == 3


def test_acceptance_reports_unresolved_and_requires_every_team_resolved(env):
    html = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Tuesday."),
                     item("777", "Zed Quill", "Mystery College", "G", "Knee", "Ruled out", "Quill is out."))
    r = env["run"](Site(news=html), ingest=False)
    s = W.acceptance_summary(r, env["ctx"], env["maps"])
    assert s["UNRESOLVED_TEAMS"] == ["Mystery College"] and s["TEAM_MAPPING_RATE"] == 0.6667
    assert s["ROTOWIRE_WEB_LIVE_ACCEPTANCE"] == "FAIL" and s["TEAM_MAPPING_RATE_PERSISTED_MAP"] == 0.0
    assert [x["rotowire_player_id"] for x in s["UNRESOLVED_PLAYERS"]] == ["777"]
    assert s["UNRESOLVED_PLAYERS"][0]["reason"] == "TEAM_UNMATCHED"
    assert s["NEWS_COVERAGE_COMPLETE"] == "UNPROVEN_25_ITEM_WINDOW" and s["NEWS_WINDOW_SIZE"] == 2


# ============================================================================ news continuity guard
NEWER = news_page(*[item(str(500 + i), f"Pl {chr(97 + i)}", "Home U", "G", "Knee", "Ruled out", f"Player {i} is out.",
                         date="November 11, 2026") for i in range(3)])


def test_news_window_without_overlap_is_a_coverage_gap_that_fails_every_game_closed(env):
    r1 = env["run"](Site())
    assert r1["news_continuity"] == "BASELINE" and r1["news_status"] == "PROCESSED"
    n_news = sum(e["event_kind"] == "NEWS_UPDATE" for e in env["store"].load())
    r2 = env["run"](Site(news=NEWER))                                       # shares no item with the last window
    assert r2["news_continuity"] == "GAP" and r2["news_status"] == "COVERAGE_GAP"
    assert r2["reasons"] == [W.R_NEWS_GAP] == ["ROTOWIRE_WEB_NEWS_COVERAGE_GAP"]
    assert r2["snapshot_status"] == "PROCESSED"                             # the snapshot still reconciles
    assert sum(e["event_kind"] == "NEWS_UPDATE" for e in env["store"].load()) == n_news   # no news event from a gap
    led = W.OS.read_jsonl(env["ledger"])
    gap = [e for e in led if e.get("status") == RW.NEWS_GAP_STATUS]
    assert len(gap) == 1 and gap[0]["reason"] == W.R_NEWS_GAP and len(processed(env, "news_injuries")) == 1
    at = pd.Timestamp(env["clock"].t) + pd.Timedelta(minutes=1)
    g = GAMES.assign(start_time=[at + pd.Timedelta(hours=30)])              # earlier PROCESSED news is within its bound
    f = RW.freshness(led, g, at)
    assert f["game_reasons"]["G1"] == [RW.NEWS_COVERAGE_GAP] and f["news_coverage_gap_since"]
    w = W.OS.read_jsonl(env["root"] / W.NEWS_WINDOW_FILE)                   # every observed window + IDs persisted
    assert [x["continuity"] for x in w] == ["BASELINE", "GAP"] and w[1]["rotowire_player_ids"] == ["500", "501", "502"]
    assert {i["provider_player_id"] for i in W.OS.read_jsonl(env["root"] / "news_items.jsonl")} >= {"500", "501", "502"}
    # the next window overlaps the gap window -> continuous again, PROCESSED, the gate closes
    later = news_page(item("503", "Pl x", "Home U", "G", "Knee", "Ruled out", "Player x is out.", date="November 11, 2026"),
                      *[item(str(500 + i), f"Pl {chr(97 + i)}", "Home U", "G", "Knee", "Ruled out", f"Player {i} is out.",
                             date="November 11, 2026") for i in range(3)])
    r3 = env["run"](Site(news=later))
    assert r3["news_continuity"] == "CONTINUOUS" and r3["news_window_overlap"] == 3 and r3["news_status"] == "PROCESSED"
    at = pd.Timestamp(env["clock"].t) + pd.Timedelta(minutes=1)
    assert RW.freshness(W.OS.read_jsonl(env["ledger"]), GAMES.assign(start_time=[at + pd.Timedelta(hours=30)]),
                        at)["game_reasons"]["G1"] == []


def test_failed_polls_and_acceptance_runs_do_not_reset_continuity(env):
    env["run"](Site(), ingest=False)                                        # acceptance: recorded, never the baseline
    assert env["run"](Site(news=NEWER))["news_continuity"] == "BASELINE"
    env["run"](Site(news=Resp("", url=W.NEWS_URL)))                         # failed poll: no window recorded
    assert env["run"](Site(news=NEWER))["news_continuity"] == "CONTINUOUS"
    assert env["run"](Site())["news_continuity"] == "GAP"
    assert [x["mode"] for x in W.OS.read_jsonl(env["root"] / W.NEWS_WINDOW_FILE)] == ["ACCEPTANCE", "INGEST", "INGEST", "INGEST"]


def test_coverage_gap_code_is_known_blocking_and_unpublishable():
    from cbb_platform.prod import production_board as PB, readiness as RD
    c = RW.NEWS_COVERAGE_GAP
    assert c in RD.AVAILABILITY_GAME_REASONS and RD.evaluate((), (c,))["readiness_state"] == "BLOCKED"
    assert PB.CODE_CONDITION[c] == "MISSING_STATE" and PB.condition_of(c)[:3] == (False, False, False)


# ============================================================================ curated player aliases (2026-11-08 review)
def paliases(*rows):
    return pd.DataFrame([dict(zip(W.PLAYER_ALIAS_COLS, (*r, "DOCUMENTED_NICKNAME", "2026-11-08", "test"))) for r in rows],
                        columns=W.PLAYER_ALIAS_COLS)


def test_committed_player_alias_file_is_exactly_the_reviewed_rows_and_valid(tmp_path):
    m = W.player_aliases()
    assert m[["rotowire_player_id", "rotowire_player_name", "canonical_player_name", "alias_type"]].values.tolist() == [
        ["23638", "Matthew Hodge", "Matt Hodge", "SHORT_FORM_FIRST_NAME"],
        ["25862", "Jason Drake", "Deuce Drake", "DOCUMENTED_NICKNAME"],
        ["28030", "Mathias Vazquez", "Mathias Alessanco", "DOCUMENTED_FULL_NAME_FORM"],
        ["20446", "Will Berg", "William Berg", "SHORT_FORM_FIRST_NAME"]]                # S10 Checkpoint B (reviewed 2026-11-29)
    assert m["canonical_player_id"].str.fullmatch(r"P-[0-9a-f]{16}").all()
    assert m["evidence"].str.len().min() > 100                      # every nontrivial alias carries its audit note
    bad = tmp_path / "p.csv"
    for broken, msg in ((pd.concat([m, m.iloc[:1]]), "duplicate"), (m.assign(evidence=""), "required"),
                        (m.assign(alias_type="GUESS"), "alias_type"), (m.drop(columns="evidence"), "columns")):
        broken.to_csv(bad, index=False)
        with pytest.raises(ValueError, match=msg):
            W.player_aliases(bad)
    two = m.copy()
    two.loc[1, "canonical_player_id"] = two.loc[0, "canonical_player_id"]
    two.to_csv(bad, index=False)
    with pytest.raises(ValueError, match="duplicate canonical_player_id"):
        W.player_aliases(bad)


def test_player_alias_maps_only_the_exact_reviewed_id_name_and_team(ctx, tmp_path):
    al = paliases(("401", "Annie Lee", "Home U", "P2", "Ann Lee", "T1"))
    res = W.extend_maps(ctx, [_f("401", "Annie", "Lee", "Home U", pos="F")], tmp_path, aliases=aliases(), player_alias=al)
    pm = pd.read_csv(tmp_path / W.PLAYER_MAP_FILE, dtype=str)
    assert pm[["rotowire_player_id", "canonical_player_id", "method"]].values.tolist() == [["401", "P2", W.M_PLAYER_ALIAS]]
    assert not res["review"]
    assert W.WebIdentity(ctx, tmp_path).resolve({"team_name": "Home U", "rotowire_player_id": "401"}
                                                 )["canonical_player_id"] == "P2"


def test_player_alias_is_refused_on_any_mismatch_or_conflict(ctx, tmp_path):
    cases = {"402": (("402", "Annie Lee", "Home U", "P2", "Ann Lee", "T1"), _f("402", "Anne", "Lee", "Home U")),   # name differs
             "403": (("403", "Annie Lee", "Home U", "P2", "Ann Lee", "T1"), _f("403", "Annie", "Lee", "Away St")),  # team differs
             "404": (("404", "Zed Q", "Home U", "P5", "Kai Ito", "T1"), _f("404", "Zed", "Q", "Home U"))}           # not on T1
    for pid, (row, f) in cases.items():
        res = W.extend_maps(ctx, [f], tmp_path / pid, aliases=aliases(), player_alias=paliases(row))
        assert [x["reason"] for x in res["review"] if x["kind"] == "PLAYER"] == ["CURATED_PLAYER_ALIAS_MISMATCH"], pid
        assert not (tmp_path / pid / W.PLAYER_MAP_FILE).exists()
    # the alias names a canonical player another RotoWire ID already holds -> neither silently doubles up
    W.extend_maps(ctx, [_f("101", "Jon", "Doe", "Home U")], tmp_path / "dup", aliases=aliases(), player_alias=paliases())
    res = W.extend_maps(ctx, [_f("405", "Jonny", "Doe", "Home U")], tmp_path / "dup", aliases=aliases(),
                        player_alias=paliases(("405", "Jonny Doe", "Home U", "P1", "Jon Doe", "T1")))
    assert [x["reason"] for x in res["review"]] == ["CANONICAL_PLAYER_ALREADY_MAPPED"]
    # an alias that disagrees with an exact-name resolution is never applied
    res = W.extend_maps(ctx, [_f("406", "Ann", "Lee", "Home U", pos="F")], tmp_path / "x", aliases=aliases(),
                        player_alias=paliases(("406", "Ann Lee", "Home U", "P1", "Jon Doe", "T1")))
    assert [x["reason"] for x in res["review"]] == ["CURATED_PLAYER_ALIAS_CONFLICTS_WITH_EXACT_NAME"]
    assert not (tmp_path / "x" / W.PLAYER_MAP_FILE).exists()


# ============================================================================ operational player states (2026-11-08)
from cbb_platform.prod import rotowire_player_states as PS  # noqa: E402


def states(*rows):
    out = []
    for r in rows:
        d = {"rotowire_player_id": "999", "rotowire_player_name": "Ghost Player", "rotowire_team_name": "Home U",
             "affiliated_team_id": "T1", "canonical_player_id": "", "operational_class": PS.AFFILIATED_INACTIVE_ELIGIBILITY,
             "eligible_from": "", "verified_on": "2026-11-08", "review_by": "2026-11-22", "current_game_available": "",
             "evidence_checked_at": "", "evidence": "test evidence"}
        d.update(r)
        out.append(d)
    return pd.DataFrame(out, columns=PS.COLS)


GHOST = news_page(item("999", "Ghost Player", "Home U", "G", "Knee", "Ruled out", "Player is out Tuesday."),
                  item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Tuesday."))
GHOST_ROWS = DEFAULT_ROWS + [row("999", "Ghost", "Player", "Home U", "G", "Not Injury Related", "Out")]


def _frame(env, st, at=None):
    return RW.availability_frame(env["store"].frame(), GAMES, at or (env["clock"].t + timedelta(minutes=1)), states=st)


@pytest.mark.parametrize("cls", [PS.AFFILIATED_INACTIVE_ELIGIBILITY, PS.AFFILIATED_ROSTER_LIMIT, PS.STALE_NONCURRENT])
def test_known_inactive_or_stale_player_does_not_block_the_whole_game(env, cls):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    fr, reasons = _frame(env, states())                                    # an empty table: unresolved -> fails closed
    assert reasons["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    fr2, reasons = _frame(env, states({"operational_class": cls}))
    assert reasons["G1"] == []                                             # known inactive / stale != unresolved
    assert "999" not in set(fr2["rotowire_player_id"])                     # never conditions any projection
    assert fr2.drop(columns=[]).equals(fr)                                 # the resolved players' rows are unchanged


def test_delayed_eligibility_is_suppressed_identity_known_and_fails_closed_after_the_date(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    st = states({"operational_class": PS.DELAYED_ELIGIBILITY, "canonical_player_id": "P-known", "eligible_from": "2026-12-18"})
    fr, reasons = _frame(env, st)
    assert reasons["G1"] == []
    cur = fr[fr["rotowire_player_id"] == "999"]                            # Stage 05: verified non-participation of a
    assert cur[["player_id", "status", "availability_source"]].values.tolist() == [   # deterministic pool identity
        ["P-known", "UNAVAILABLE", RW.CURATED_SOURCE]]
    assert PS.classify(st, "999", "T1", env["clock"].t) == PS.DELAYED_ELIGIBILITY
    assert PS.in_force(st, env["clock"].t)["canonical_player_id"].tolist() == ["P-known"]   # identity stays known
    later = pd.Timestamp("2026-12-18T15:00:00Z")                           # eligible from today: no longer exempt
    assert PS.classify(st, "999", "T1", later) is None
    assert RW.availability_frame(env["store"].frame(), GAMES.assign(feature_cutoff=[later + pd.Timedelta(hours=2)]),
                                 later, states=st)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]


# ============================================================================ Stage 05: verified non-participation
def _cur_rows(fr):
    return fr[fr["availability_source"] == RW.CURATED_SOURCE]


@pytest.mark.parametrize("cls,status", [(PS.STALE_NONCURRENT, "UNAVAILABLE"), (PS.AFFILIATED_INACTIVE_ELIGIBILITY, "UNAVAILABLE"),
                                        (PS.AFFILIATED_ROSTER_LIMIT, "UNAVAILABLE"), (PS.PROFESSIONAL_NONCURRENT, "UNAVAILABLE"),
                                        (PS.ROSTERED_LONG_TERM_OUT, "LONG_TERM_OUT")])
def test_verified_non_participation_with_canonical_id_enters_the_frame_as_confirmed_unavailable(env, cls, status):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    at = env["clock"].t + timedelta(minutes=1)
    fr, reasons = _frame(env, states({"operational_class": cls, "canonical_player_id": "P-ghost"}))
    assert reasons["G1"] == []
    c = _cur_rows(fr)
    assert c[["game_id", "player_id", "team_id", "status", "availability_raw_status", "availability_gate"]].values.tolist() == [
        ["G1", "P-ghost", "T1", status, cls, ""]]
    assert (pd.to_datetime(c["received_at"], utc=True) <= pd.Timestamp(at)).all()       # usable at the instant
    from cbb_platform.prod import inputs as IN
    assert status in IN.UNAVAILABLE


def test_verified_non_participation_is_point_in_time_and_lapses(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    row = {"operational_class": PS.STALE_NONCURRENT, "canonical_player_id": "P-ghost"}
    later = states({**row, "verified_on": "2026-12-01", "review_by": "2026-12-20"})      # not yet verified at the instant
    assert _cur_rows(_frame(env, later)[0]).empty
    lapsed = states({**row, "verified_on": "2026-10-01", "review_by": "2026-10-20"})     # review_by passed
    assert _cur_rows(_frame(env, lapsed)[0]).empty


def test_no_canonical_id_or_source_conflict_never_becomes_confirmed_unavailable(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _cur_rows(_frame(env, states({"operational_class": PS.STALE_NONCURRENT}))[0]).empty      # identity not deterministic
    sc = states({"operational_class": PS.SOURCE_CONFLICT, "canonical_player_id": "P-ghost", "current_game_available": "UNKNOWN",
                 "evidence_checked_at": "2026-11-08T12:00:00Z"})
    assert _cur_rows(_frame(env, sc)[0]).empty                              # genuine uncertainty stays probabilistic


def test_live_resolved_rotowire_status_governs_over_a_curated_row(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    fr0, _ = _frame(env, states())
    live = fr0[fr0["availability_source"] == RW.PROVIDER].iloc[0]          # a RESOLVED RotoWire player of this game
    st = states({"operational_class": PS.STALE_NONCURRENT, "canonical_player_id": live["player_id"]})
    fr, _ = _frame(env, st)
    assert _cur_rows(fr).empty
    assert fr[fr["player_id"] == live["player_id"]]["availability_source"].tolist() == [RW.PROVIDER]


def test_row_does_not_apply_when_rotowire_places_the_provider_id_at_another_team(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    st = states({"operational_class": PS.STALE_NONCURRENT, "canonical_player_id": "P-ghost", "affiliated_team_id": "T2"})
    assert _cur_rows(_frame(env, st)[0]).empty                              # RotoWire lists 999 at Home U (T1)


def test_source_conflict_and_true_unresolved_still_block(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _frame(env, states({"operational_class": PS.SOURCE_CONFLICT}))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _frame(env, states({"rotowire_player_id": "998"}))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    # the row applies only while RotoWire places him at the affiliated team, and only inside its validity window
    assert _frame(env, states({"affiliated_team_id": "T2"}))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _frame(env, states({"verified_on": "2026-11-20", "review_by": "2026-12-01"}))[1]["G1"] == \
        ["AVAILABILITY_IDENTITY_UNRESOLVED"]                               # point in time: not yet verified
    assert _frame(env, states({"verified_on": "2026-10-01", "review_by": "2026-11-09"}))[1]["G1"] == \
        ["AVAILABILITY_IDENTITY_UNRESOLVED"]                               # lapsed review_by -> fails closed again


def test_active_current_players_and_p_play_are_untouched_by_operational_states(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    fr, _ = _frame(env, states({"operational_class": PS.STALE_NONCURRENT}))
    assert dict(zip(fr["player_id"], fr["status"])) == {"P1": "OUT", "P5": "GTD"}   # resolved players: normal handling
    rows = pd.DataFrame({"game_id": ["G1"] * 4, "team_id": ["T1", "T1", "T2", "T2"], "player_id": ["P1", "P2", "P5", "P6"],
                         "p_play": [0.91, 0.8, 0.77, 0.6], "min_mu": [30.0, 10.0, 12.0, 8.0], "min_sigma": [5.0] * 4,
                         "role_diagnostic": ["TOP5_MINUTES", "BENCH", "BENCH", "BENCH"]})
    for s_ in IN.L.STATS:
        rows[f"{s_}_mu"] = 1.0
    out, _ = IN.apply_availability(rows, fr)
    o = out.set_index("player_id").loc[["P1", "P2", "P5", "P6"]]
    # owner 2026-11-29: GTD shift is SHADOW-only -> official P(play) exactly unchanged; shadow column carries -0.86
    gtd = 1 / (1 + np.exp(-(np.log(0.77 / 0.23) + IN.SHADOW_STATUS_LOGIT_DELTA["GTD"])))
    assert IN.STATUS_LOGIT_DELTA == {} and IN.SHADOW_STATUS_LOGIT_DELTA == {"GTD": -0.86}
    # S11 owner amendment §7: the confirmed-unavailable P1 is P(play) 0 (official and shadow); the model value stays in p_play_base
    assert np.allclose(o["p_play"].to_numpy(), [0.0, 0.8, 0.77, 0.6]) and np.allclose(o["p_play_base"].to_numpy(), [0.91, 0.8, 0.77, 0.6])
    assert np.allclose(o["p_play_shadow_s10"].to_numpy(), [0.0, 0.8, gtd, 0.6])


def test_operational_states_never_touch_roster_maps_or_model_code(env, tmp_path):
    src = Path(PS.__file__).read_text()
    for forbidden in ("flagship.rosters", "duckdb", "to_csv", "write_text", "append_jsonl", "open("):
        assert forbidden not in src, forbidden                             # read-only metadata: no roster edits
    prod = Path(PS.__file__).parent
    for m in ("inputs.py", "features.py", "universe.py", "simulate.py", "pricing.py", "walkforward.py", "run.py"):
        p = prod / m
        if p.exists():
            assert "rotowire_player_states" not in p.read_text() and "operational_class" not in p.read_text(), m
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))                          # a classified player never gets a map row
    assert "999" not in set(pd.read_csv(env["maps"] / W.PLAYER_MAP_FILE, dtype=str)["rotowire_player_id"])
    assert W.player_aliases()["rotowire_player_id"].tolist() == ["23638", "25862", "28030", "20446"]   # alias protections intact


def test_player_states_table_validation(tmp_path):
    p = tmp_path / "s.csv"
    good = states({"rotowire_player_id": "1"}, {"rotowire_player_id": "2", "operational_class": PS.STALE_NONCURRENT})
    good.to_csv(p, index=False)
    assert len(PS.load(p)) == 2
    for broken, msg in ((pd.concat([good, good.iloc[:1]]), "duplicate"), (good.assign(evidence=""), "required"),
                        (good.assign(operational_class="ACTIVE_CURRENT"), "operational_class"),
                        (good.assign(operational_class=PS.DELAYED_ELIGIBILITY), "eligible_from"),
                        (good.assign(review_by="2026-11-01"), "review_by"), (good.drop(columns="evidence"), "columns")):
        broken.to_csv(p, index=False)
        with pytest.raises(ValueError, match=msg):
            PS.load(p)
    assert PS.load(tmp_path / "missing.csv").empty                         # no table -> nothing exempt (fail closed)


# ============================================================================ 08:30 light poll
def test_light_poll_only_acquires_never_forecasts_fits_or_simulates(monkeypatch, tmp_path):
    calls = []
    for name in ("forecast", "morning", "refresh", "walk_forward", "exports_for", "exports_now", "quotes"):
        if hasattr(L, name):
            monkeypatch.setattr(L, name, lambda *a, _n=name, **k: (_ for _ in ()).throw(AssertionError(f"poll called {_n}")))
    monkeypatch.setattr(L, "web_acquire", lambda life: calls.append(1) or {"auth": "PASS", "news_continuity": "CONTINUOUS"})
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: T0)
    monkeypatch.delenv("ROTOWIRE_SOURCE", raising=False)
    assert L.availability_poll(life)["note"].startswith("no availability source") and calls == []
    monkeypatch.setenv("ROTOWIRE_SOURCE", "WEB")
    monkeypatch.setenv(PC.ROTOWIRE_WEB_COOKIE_ENV, str(tmp_path / "ck"))
    assert L.availability_poll(life)["rotowire_refresh"] == "DISABLED_WEB_ACCEPTANCE_NOT_PASSED" and calls == []
    W.OS.write_json(tmp_path / "ops" / "markers" / W.ACCEPTANCE_MARKER, {"status": "PASS"})
    out = L.availability_poll(life)
    assert calls == [1] and out["forecast"] is None and out["rotowire_web_acquisition"]["auth"] == "PASS"
    h = json.loads((tmp_path / "prod" / "health" / f"{L.et_date(T0).isoformat()}.json").read_text())
    assert h["availability_poll_0830"]["lifecycle"] == "AVAILABILITY_POLL"
    with pytest.raises(ValueError):
        L.availability_poll(life, "10:00")
    assert L.ROTOWIRE_REFRESH_TIMES_ET == ("10:00", "13:00", "16:00", "18:00") and L.ROTOWIRE_LIGHT_POLL_TIMES_ET == ("08:30",)
    assert L.schedule_spec()["rotowire_light_poll"]["at"] == ["08:30"]


def _web_poll_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ROTOWIRE_SOURCE", "WEB")
    monkeypatch.setenv(PC.ROTOWIRE_WEB_COOKIE_ENV, str(tmp_path / "ck"))
    W.OS.write_json(tmp_path / "ops" / "markers" / W.ACCEPTANCE_MARKER, {"status": "PASS"})


def test_light_poll_acquires_while_another_writer_holds_the_writer_lock_and_health_folds_in_later(monkeypatch, tmp_path):
    """2026-11-26 13:30Z: the morning WALK_FORWARD stage held the CBB writer lock; the poll (then wholly under that lock)
    waited 1500 s and exited 75 with NO acquisition. Now: acquisition outside the writer lock, immutable receipt, health
    merge deferred while the lock is busy and folded in by the next health() write (which always holds the lock)."""
    import fcntl
    _web_poll_env(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(L, "web_acquire", lambda life: calls.append(1) or {"auth": "PASS", "news_continuity": "CONTINUOUS"})
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: T0)
    lock = tmp_path / "locks" / "cbb-originator.writer.lock"
    lock.parent.mkdir()
    holder = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o660)
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)                # another CBB writer (walk-forward) holds it
    hp = tmp_path / "prod" / "health" / f"{L.et_date(T0).isoformat()}.json"
    try:
        out = L.availability_poll(life, writer_lock=str(lock), health_wait_s=0.2)
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)
    assert calls == [1] and out["rotowire_web_acquisition"]["auth"] == "PASS"            # acquired despite the lock
    assert out["health"] == "DEFERRED_WRITER_LOCK" and out["GLOBAL_WRITER_LOCK_HELD_DURING_WEB_ACQUIRE"] == "NO"
    assert not hp.exists()                                                          # nothing written without the lock
    rcpt = json.loads(Path(out["receipt"]).read_text())
    assert rcpt["rotowire_web_acquisition"]["auth"] == "PASS" and rcpt["window"] == "08:30"
    h = L.health(life, L.et_date(T0), forecast={"status": "FORECAST"})               # next writer (under the lock)
    assert h["availability_poll_0830"]["finished_at"] == rcpt["finished_at"]
    assert L.availability_state(h)["AVAILABILITY_STATE"] == "PASS"
    # lock free -> merged immediately; a second, later receipt supersedes the first, an older one never wins
    later = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: T0 + timedelta(minutes=5))
    out2 = L.availability_poll(later, writer_lock=str(lock), health_wait_s=0.2)
    assert out2["health"] == "MERGED"
    assert json.loads(hp.read_text())["availability_poll_0830"]["finished_at"] == out2["finished_at"]
    assert L.latest_poll_receipts(life.ops_root, L.et_date(T0))["availability_poll_0830"]["finished_at"] == out2["finished_at"]
    L.health(life, L.et_date(T0))
    assert json.loads(hp.read_text())["availability_poll_0830"]["finished_at"] == out2["finished_at"]
    assert W.OS.create_once(Path(out["receipt"]), {"x": 1}) is False                # receipts are immutable
    assert json.loads(Path(out["receipt"]).read_text())["window"] == "08:30"
    assert len(list(L.poll_receipt_dir(life.ops_root).glob("*.json"))) == 2


def test_light_poll_health_section_is_never_replaced_by_an_older_receipt(monkeypatch, tmp_path):
    _web_poll_env(monkeypatch, tmp_path)
    monkeypatch.setattr(L, "web_acquire", lambda life: {"auth": "PASS"})
    life = L.Life(ops_root=tmp_path / "ops", prod_root=tmp_path / "prod", clock=lambda: T0)
    day = L.et_date(T0)
    newer = {"lifecycle": "AVAILABILITY_POLL", "window": "08:30", "finished_at": (T0 + timedelta(hours=1)).isoformat()}
    L.health(life, day, availability_poll_0830=newer)                               # a newer direct section
    out = L.availability_poll(life, writer_lock=str(tmp_path / "locks" / "w.lock"), health_wait_s=0.2)
    assert out["health"] == "MERGED"
    hp = tmp_path / "prod" / "health" / f"{day.isoformat()}.json"
    assert json.loads(hp.read_text())["availability_poll_0830"]["finished_at"] == newer["finished_at"]
    assert L.latest_poll_receipts(life.ops_root, day + timedelta(days=1)) == {}       # other ET dates never fold in


def test_wrapper_runs_the_light_poll_outside_the_writer_lock():
    r = (Path(__file__).resolve().parents[1] / "deploy" / "droplet" / "bin" / "cbb-originator-run").read_text()
    pre = r[:r.index('exec 9>>"$WRITER_LOCK"')]
    assert 'if [ "$CMD" = "availability-poll" ]; then' in pre and 'availability-poll --window "$2" --writer-lock "$WRITER_LOCK"' in r
    assert "CBB_POLL_WRITER_LOCK_WAIT_SEC" not in r


def test_shipped_player_states_table_is_valid_and_exempts_only_documented_players():
    from cbb_platform.prod import roster_omissions as RO
    s = PS.load()                                                          # the production table validates
    assert set(s["operational_class"]) <= set(PS.CURATED) and (s["evidence"].str.len() > 40).all()
    at = pd.Timestamp("2026-11-27T15:00Z")                                # Stage 04 re-verification of 2026-11-27
    exempt = {p for p, t in zip(s["rotowire_player_id"], s["affiliated_team_id"]) if PS.non_blocking(s, p, t, at)}
    assert exempt == {"20532", "20395", "20354", "20474", "20936", "21195", "26727", "20593", "21070", "27904", "26154",
                      "21227", "27852", "20406", "21537", "21956", "22239", "22939", "23053", "20703"}
    assert PS.classify(s, "23921", "T-7dd7b1683d08fb35", at) == PS.SOURCE_CONFLICT          # Maclin keeps blocking
    assert PS.classify(s, "20923", "T-262cae9a09cabf1a", at) == PS.SOURCE_CONFLICT          # Carter: recorded conflict
    assert PS.classify(s, "22939", "T-1515439d0974808f", at) == PS.ROSTERED_LONG_TERM_OUT  # Council (pre-map event)
    assert PS.classify(s, "26154", "T-aacc10aee85ee832", at) == PS.STALE_NONCURRENT        # Nwuli: Rutgers record
    for pid in ("25207", "22964"):                                         # not re-verified -> lapsed, fails closed
        assert not any(PS.non_blocking(s, pid, t, at) for t in s["affiliated_team_id"])
    assert not {"21059", "20575"} & set(s["rotowire_player_id"])           # Avila@TCU, Lindsay-Martin: playing
    assert not PS.non_blocking(s, "20593", "T-0d7c299d41bf5c14", pd.Timestamp("2026-12-18T15:00Z"))  # Odum: eligible
    assert not PS.non_blocking(s, "20395", "T-5b19c5328a174ffa", pd.Timestamp("2026-12-10T15:00Z"))  # re-verify
    assert not any(PS.non_blocking(s, p, t, pd.Timestamp("2027-01-04T15:00Z"))                     # every row lapses
                   for p, t in zip(s["rotowire_player_id"], s["affiliated_team_id"]))
    om = RO.load()                         # Harris/Griman now CBBD-listed, Mattingly via BOX_PARTICIPATION: moot rows removed
    assert om.empty
    assert set(om["rotowire_player_id"]).isdisjoint(s["rotowire_player_id"])               # one disposition per player

# ============================================================================ source precedence: CBBD roster omissions (2026-11-09)
from cbb_platform.prod import roster_omissions as RO  # noqa: E402

NO_OMIT = pd.DataFrame(columns=RO.COLS)


def omits(*rows):
    out = []
    for r in rows:
        d = {"rotowire_player_id": "999", "rotowire_player_name": "Ghost Player", "rotowire_team_name": "Home U",
             "canonical_team_id": "T1", "canonical_player_id": "P-ghost", "source_recruit_id": "",
             "player_name": "Ghost Player", "first_name": "Ghost", "last_name": "Player", "position": "G",
             "evidence_source": "OFFICIAL_SCHOOL_ROSTER", "evidence_url": "https://homeu.edu/roster",
             "verified_on": "2026-11-09", "review_by": "2026-11-23", "evidence": "official 2026-27 roster lists him #2"}
        d.update(r)
        out.append(d)
    return pd.DataFrame(out, columns=RO.COLS)


def _with(env, om, pmap=None, known=None):
    c = env["ctx"]
    env["ctx"] = RW.IdentityContext(c.teams, RW.with_omissions(c.roster, om, env["clock"].t, pmap, known))
    return env["ctx"]


def _gframe(env, om=NO_OMIT, st=None):
    return RW.availability_frame(env["store"].frame(), GAMES, env["clock"].t + timedelta(minutes=1),
                                 states=PS.load(Path("/nonexistent")) if st is None else st, omissions=om)


@pytest.mark.parametrize("source", ["OFFICIAL_SCHOOL_ROSTER", "CURRENT_SEASON_GAME_PARTICIPATION"])
def test_rank1_or_rank2_evidence_overrides_a_missing_cbbd_roster_row(env, source):
    # 1 + 2 + 6: missing CBBD alone no longer makes him IDENTITY_UNRESOLVED once a stronger source places him
    _with(env, omits({"evidence_source": source}))
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    pm = pd.read_csv(env["maps"] / W.PLAYER_MAP_FILE, dtype=str)
    row = pm[pm["rotowire_player_id"] == "999"]
    assert row[["canonical_player_id", "method"]].values.tolist() == [["P-ghost", W.M_PLAYER_OMISSION]]
    fr, reasons = _gframe(env)
    assert reasons["G1"] == [] and fr.set_index("player_id").loc["P-ghost", "status"] == "OUT"   # normal availability


def test_missing_cbbd_without_stronger_evidence_still_fails_closed(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _gframe(env)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    for bad in ("TRANSACTION_REPORTING", "ROTOWIRE_ROSTER", "CBBD"):     # ranks 3-5 can never create an omission row
        with pytest.raises(ValueError, match="evidence_source"):
            p = env["tmp"] / "o.csv"
            omits({"evidence_source": bad}).to_csv(p, index=False)
            RO.load(p)


@pytest.mark.parametrize("cls", [PS.PROFESSIONAL_NONCURRENT, PS.ROSTERED_LONG_TERM_OUT])
def test_professional_and_rostered_long_term_out_do_not_block(env, cls):
    # 3 + 4
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    fr, reasons = _gframe(env, st=states({"operational_class": cls}))
    assert reasons["G1"] == [] and "999" not in set(fr["rotowire_player_id"])       # never in lineup / simulation
    assert cls in PS.NON_BLOCKING


def test_recruit_anchored_cbbd_omission_does_not_block_and_creates_no_identity(env):
    # 5: deterministic identity (official roster + CBBD recruit record + RotoWire agree), no canonical id exists
    om = omits({"canonical_player_id": "", "source_recruit_id": "35172"})
    before = env["ctx"].roster.copy()
    _with(env, om)
    assert env["ctx"].roster.drop(columns="roster_source").equals(before)            # no roster row, no new id
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert "999" not in set(pd.read_csv(env["maps"] / W.PLAYER_MAP_FILE, dtype=str)["rotowire_player_id"])
    fr, reasons = _gframe(env, om)
    assert reasons["G1"] == [] and "999" not in set(fr["rotowire_player_id"])
    assert _gframe(env, om.assign(canonical_team_id="T9"))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]


def test_source_conflict_and_true_ambiguity_still_block(env):
    # 7 + 8
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _gframe(env, st=states({"operational_class": PS.SOURCE_CONFLICT}))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    c = env["ctx"]
    dup = pd.concat([c.roster, pd.DataFrame([("P-twin", "T1", "Ghost", "Player", "Ghost Player", "Guard")],
                                            columns=c.roster.columns)], ignore_index=True)
    applied, dec = RO.effective(omits({}), dup, env["clock"].t)
    assert applied.empty and dec[0]["decision"] == "REJECTED_COMPETING_CANONICAL_CANDIDATE"
    on_other = pd.concat([c.roster, pd.DataFrame([("P-ghost", "T2", "Ghost", "Player", "Ghost Player", "Guard")],
                                                 columns=c.roster.columns)], ignore_index=True)
    assert RO.effective(omits({}), on_other, env["clock"].t)[1][0]["decision"] == "REJECTED_ON_OTHER_TEAM_CBBD_ROSTER"
    assert RO.effective(omits({}), on_other.assign(canonical_team_id=on_other["canonical_team_id"].replace("T2", "T1")),
                        env["clock"].t)[1][0]["decision"] == "MOOT_CBBD_LISTS_PLAYER"
    _with(env, omits({}), known=set(c.roster["canonical_player_id"]))               # P-ghost unknown -> rejected
    assert "P-ghost" not in set(env["ctx"].roster["canonical_player_id"])


def test_no_duplicate_identities_and_no_mapping_overwrite(env, tmp_path):
    # 9 + 10
    p = tmp_path / "o.csv"
    for broken, msg in ((omits({}, {"rotowire_player_id": "998"}), "duplicate canonical_player_id"),
                        (omits({}, {"canonical_player_id": "P-other"}), "duplicate rotowire_player_id"),
                        (omits({"source_recruit_id": "1"}), "exactly one identity anchor"),
                        (omits({"review_by": "2026-11-01"}), "review_by")):
        broken.to_csv(p, index=False)
        with pytest.raises(ValueError, match=msg):
            RO.load(p)
    roster = env["ctx"].roster
    held = pd.DataFrame({"rotowire_player_id": ["999"], "canonical_player_id": ["P1"]})
    assert RO.effective(omits({}), roster, env["clock"].t, held)[1][0]["decision"] == "REJECTED_WOULD_OVERWRITE_ROTOWIRE_MAPPING"
    held = pd.DataFrame({"rotowire_player_id": ["555"], "canonical_player_id": ["P-ghost"]})
    assert RO.effective(omits({}), roster, env["clock"].t, held)[1][0]["decision"] == "REJECTED_CANONICAL_HELD_BY_OTHER_ROTOWIRE_ID"
    src = Path(RO.__file__).read_text()
    for forbidden in ("cid(", "hashlib", "uuid", "to_csv", "write_text", "append_jsonl", "open(", "duckdb"):
        assert forbidden not in src, forbidden                                     # never mints ids, never writes


def test_omissions_never_touch_cbbd_raw_rosters_or_model_code():
    # 11 + 12 (golden equivalence: tests/test_prod_golden_equivalence.py; universe identity: test_prod_live_feed)
    prod = Path(RO.__file__).parent
    for m in ("inputs.py", "features.py", "simulate.py", "pricing.py", "sync.py", "cbbd_feed.py", "cbbd_acquire.py",
              "state.py"):
        assert "roster_omissions" not in (prod / m).read_text(), m
    for d in ("walkforward", "stage3", "v2"):
        for f in (prod.parent / d).rglob("*.py"):
            assert "roster_omissions" not in f.read_text(), f
    shipped = RO.load()
    assert set(shipped["evidence_source"]) <= set(RO.SOURCES)


# ============================================================================ SOURCE_CONFLICT vs current-game participation (2026-11-09)
def conflict(**kv):
    d = {"rotowire_player_id": "999", "rotowire_player_name": "Ghost Player", "affiliated_team_id": "T1",
         "canonical_player_id": "P-mac", "operational_class": PS.SOURCE_CONFLICT, "current_game_available": "FALSE",
         "evidence_checked_at": (T0 + timedelta(minutes=5)).isoformat()}
    d.update(kv)
    return states(d)


def _cframe(env, st, participation=frozenset(), games=GAMES, at=None):
    return RW.availability_frame(env["store"].frame(), games, at or (env["clock"].t + timedelta(minutes=10)), states=st,
                                 omissions=NO_OMIT, participation=None if participation is None else set(participation))


def test_maclin_like_conflict_deterministically_out_does_not_block_and_stays_recorded(env):
    # TEST 1 + 9: SOURCE_CONFLICT + RotoWire Out + not on the active roster + no participation -> no block
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    st = conflict()
    fr, reasons = _cframe(env, st)
    assert reasons["G1"] == []
    assert PS.classify(st, "999", "T1", env["clock"].t) == PS.SOURCE_CONFLICT        # the conflict is retained
    assert "999" not in set(fr["rotowire_player_id"]) and "P-mac" not in set(fr["player_id"])  # no lineup/minutes/sim
    base, _ = _cframe(env, states())                                                 # teammates' rows unchanged
    assert fr.equals(base)


@pytest.mark.parametrize("avail", ["UNKNOWN", "POSSIBLY_ACTIVE"])
def test_conflict_with_unknown_or_possibly_active_availability_blocks(env, avail):
    # TEST 2 + 3
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _cframe(env, conflict(current_game_available=avail))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]


def test_conflict_returns_to_blocking_on_any_new_evidence_without_code_change(env):
    # TEST 10: status change, new news, participation, unverifiable participation, lapse, no current status
    site = Site(news=GHOST, rows=GHOST_ROWS)
    env["run"](site)
    st = conflict()
    assert _cframe(env, st)[1]["G1"] == []
    assert _cframe(env, st, participation={("N", "T1", "ghost player")})[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _cframe(env, st, participation={("C", "P-mac")})[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _cframe(env, st, participation=None)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _cframe(env, conflict(review_by="2026-11-10"))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]  # lapsed
    assert RW.availability_frame(env["store"].frame().iloc[0:0], GAMES, env["clock"].t, states=st, omissions=NO_OMIT,
                                 participation=set())[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]   # no status
    env["clock"].t = T0 + timedelta(hours=1)                                         # a later acquisition: GTD
    site.set(rows=DEFAULT_ROWS + [row("999", "Ghost", "Player", "Home U", "G", "Not Injury Related", "Game Time Decision")],
             news=news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Tuesday.")))
    env["run"](site)
    assert _cframe(env, st)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    env["clock"].t = T0 + timedelta(hours=2)                                         # RotoWire now lists him ACTIVE-ish
    site.set(rows=DEFAULT_ROWS)
    env["run"](site)
    assert _cframe(env, st)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]         # dropped off the list: possibly active


def test_conflict_new_news_after_the_evidence_check_blocks_until_reverified(env):
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    late = conflict(evidence_checked_at=(T0 - timedelta(days=1)).isoformat())       # the Out news is newer than the check
    assert _cframe(env, late)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]


def test_other_conflict_player_with_unresolved_availability_blocks(env):
    # TEST 4: a different SOURCE_CONFLICT player, RotoWire GTD
    rows = GHOST_ROWS + [row("997", "Other", "Guy", "Away St", "F", "Ankle", "Game Time Decision")]
    news = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out", "Doe is out Tuesday."))
    env["run"](Site(news=news, rows=rows))
    st = pd.concat([conflict(), conflict(rotowire_player_id="997", rotowire_player_name="Other Guy",
                                         affiliated_team_id="T2", canonical_player_id="P-oth")], ignore_index=True)
    assert _cframe(env, st)[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    assert _cframe(env, st.iloc[:1])[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]   # 997 unresolved, uncurated


def test_identity_unresolved_still_blocks_and_known_classes_do_not(env):
    # TEST 5-8
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    assert _cframe(env, states({"rotowire_player_id": "555"}))[1]["G1"] == ["AVAILABILITY_IDENTITY_UNRESOLVED"]
    for cls in (PS.ROSTERED_LONG_TERM_OUT, PS.STALE_NONCURRENT, PS.AFFILIATED_INACTIVE_ELIGIBILITY):
        assert _cframe(env, states({"operational_class": cls}))[1]["G1"] == [], cls


def test_conflict_row_never_changes_an_unrelated_game(env):
    # TEST 11
    env["run"](Site(news=GHOST, rows=GHOST_ROWS))
    g2 = pd.DataFrame({"canonical_game_id": ["G2"], "home_team_id": ["T3"], "away_team_id": ["T4"],
                       "feature_cutoff": [CUT], "start_time": [TIP]})
    for st in (states(), conflict(), conflict(current_game_available="UNKNOWN")):
        assert _cframe(env, st, games=g2)[1]["G2"] == []
    assert _cframe(env, conflict(current_game_available="UNKNOWN", affiliated_team_id="T9"))[1]["G1"] == \
        ["AVAILABILITY_IDENTITY_UNRESOLVED"]                                         # 999 itself still unresolved


def test_conflict_availability_table_validation_and_model_isolation(tmp_path):
    # TEST 12 (+ the shipped Maclin row)
    p = tmp_path / "s.csv"
    for broken, msg in ((conflict(current_game_available=""), "current_game_available"),
                        (conflict(current_game_available="NO"), "current_game_available"),
                        (conflict(evidence_checked_at=""), "evidence_checked_at"),
                        (states({"current_game_available": "FALSE"}), "SOURCE_CONFLICT-only")):
        broken.fillna("").to_csv(p, index=False)
        with pytest.raises(ValueError, match=msg):
            PS.load(p)
    s = PS.load()
    mac = s[s["rotowire_player_id"] == "23921"].iloc[0]
    assert (mac["operational_class"], mac["current_game_available"]) == (PS.SOURCE_CONFLICT, "FALSE")
    assert mac["review_by"] == "2026-12-10" and "SOURCE_CONFLICT retained" in mac["evidence"]
    prod = Path(PS.__file__).parent
    for m in ("inputs.py", "features.py", "universe.py", "simulate.py", "pricing.py"):
        txt = (prod / m).read_text()
        assert "conflict_blocks" not in txt and "current_game_available" not in txt, m


# ============================================================================ S11 owner amendment (2026-11-30)
def test_s11_08_single_game_news_expires_then_later_pretip_revision_governs(env):
    """Amendment tests 8 / §2: 'out Tuesday' (displayed Mon 11-09) applies through Tue 11-10 only; on Wed with no
    injury-report row it is uncertain (never OUT, never cleared); a later pre-tip news revision then governs."""
    env["run"](Site(rows=[row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]))
    e = [x for x in env["store"].load() if x["rotowire_player_id"] == "101" and x["event_kind"] == "NEWS_UPDATE"][0]
    assert (e["news_scope"], e["effective_through"]) == ("SINGLE_GAME", "2026-11-10")
    tue = state(env, pd.Timestamp("2026-11-10T23:00:00Z")).set_index("rotowire_player_id").loc["101"]
    assert tue["effective_status"] == "OUT"
    wed = state(env, pd.Timestamp("2026-11-11T16:00:00Z")).set_index("rotowire_player_id").loc["101"]
    assert (wed["effective_status"], wed["gate"]) == ("UNKNOWN", RW.GATE_UNCERTAIN)
    import unittest.mock as _m
    with _m.patch.object(RW, "NEWS_SCOPE_EXPIRY", False):                       # 486dc34 behaviour reproduced
        assert state(env, pd.Timestamp("2026-11-11T16:00:00Z")).set_index("rotowire_player_id").loc["101", "effective_status"] == "OUT"
    env["clock"].t = datetime(2026, 11, 11, 17, 0, tzinfo=timezone.utc)
    env["run"](Site(news=news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Questionable Wednesday",
                                        "Doe (knee) is questionable for Wednesday's game.", date="November 11, 2026"),
                                   *DEFAULT_NEWS_ITEMS),                       # overlapping window (continuity guard)
                    rows=[row("201", "Kai", "Ito", "Away St", "C", "Ankle", "Game Time Decision")]))
    rev = state(env, pd.Timestamp("2026-11-11T18:00:00Z")).set_index("rotowire_player_id").loc["101"]
    assert (rev["effective_status"], rev["gate"]) == ("QUESTIONABLE", RW.GATE_UNCERTAIN)


def test_s11_08b_expired_news_keeps_a_persistent_injury_report_ruling(env):
    env["run"](Site())                                     # default rows list 101 Out on the injury report
    wed = state(env, pd.Timestamp("2026-11-11T16:00:00Z")).set_index("rotowire_player_id").loc["101"]
    assert wed["effective_status"] == "OUT"


def test_s11_11_named_replacement_in_analysis_is_evidence_not_a_ruling(env):
    html = news_page(item("101", "Jon Doe", "Home U", "G", "Knee", "Ruled out Tuesday",
                          "Doe (knee) is out Tuesday against Away St.", locked=False)).replace(
        "Synthetic subscriber analysis.", "Ann Lee should see increased minutes, and Ann Lee will start in his place.")
    env["run"](Site(news=html))
    i = [x for x in W.OS.read_jsonl(env["root"] / "news_items.jsonl") if x["provider_player_id"] == "101"][-1]
    assert i["analysis_named_replacements"] == ["Ann Lee"] and i["analysis_lineup_change"] is True
    e = [x for x in env["store"].load() if x["rotowire_player_id"] == "101" and x["event_kind"] == "NEWS_UPDATE"][0]
    assert e["analysis_named_replacements"] == ["Ann Lee"] and e["normalized_status"] == "OUT"   # ruling from news text
    assert "102" not in {x["rotowire_player_id"] for x in env["store"].load()}             # no event for the replacement


def test_s11_left_game_injured_is_not_a_next_game_ruling():
    c = W.classify_news("Exits with ankle injury", "Doe left Saturday's game with an ankle injury and did not return.")
    assert c["normalized_status"] == "POSTGAME_ONLY"
