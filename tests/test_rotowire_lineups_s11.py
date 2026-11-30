"""S11 owner amendment 2026-11-30: RotoWire DFS standard / advanced lineup pages and forecast-pathway tests (§8).
Synthetic pages reproduce the AUTHENTICATED markup observed 2026-11-30 (no subscriber content is committed)."""
import numpy as np
import pandas as pd
import pytest

from cbb_platform.prod import inputs as IN, rotowire_feed as RW, rotowire_lineups as RL

T0 = pd.Timestamp("2026-12-01T15:00:00Z")


def li(pos, name, pid, ir="", slug=None, inner=None, style=""):
    slug = slug or name.lower().replace(" ", "-").replace(".", "")
    a = inner if inner and inner.startswith("<a") else f'<a title="{name}" href="/cbasketball/player/{slug}-{pid}">{name}</a>'
    return f'<li class="lineup__player"><div class="lineup__pos"{style}>{pos}</div>{a}<span class="lineup__ir">{ir}</span></li>'


def team_ul(side, slots, injuries=(), no_data=False):
    body = '<li class="lineup__no"><p>No Data Available</p></li>' if no_data else "".join(slots)
    inj = "".join(injuries) if injuries else '<li class="lineup__no"><p>None</p></li>'
    return f'<ul class="lineup__list is-{side}">{body}<li class="lineup__title is-middle">Injuries</li>{inj}</ul>'


def card(visit, home, ul_visit, ul_home, time="7:00 PM ET"):
    return (f'<div class="lineup is-nfl"><div class="lineup__meta"><div class="lineup__time"><b>TUE 12/1</b>{time}</div></div>'
            f'<div class="lineup__box"><div class="lineup__top"><div class="lineup__teams">'
            f'<div class="lineup__team is-visit"><div class="lineup__abbr">{visit[:4]}</div></div>'
            f'<div class="lineup__team is-home"><div class="lineup__abbr">{home[:4]}</div></div></div></div>'
            f'<div class="lineup__matchup"><div class="lineup__mteam is-visit">{visit}<span class="lineup__wl"></span></div>'
            f'<div class="lineup__mteam is-home">{home}<span class="lineup__wl"></span></div></div>'
            f'<div class="lineup__main">{ul_visit}{ul_home}</div></div></div>')


SLATES = ('<div class="dfs-slates"><a class="dfs-slate  is-selected" href="/daily/ncaab/lineups.php?slateID=10">'
          '<div class="dfs-slate-name"><span>All</span><span>2 Games</span></div><div class="dfs-slate-desc"><span>Dec 1</span>'
          '<span>7:00 PM</span></div></a><a class="dfs-slate " href="/daily/ncaab/lineups.php?slateID=11"><div class="dfs-slate-name">'
          '<span>Home U vs Away St</span></div><div class="dfs-slate-desc"><span>Dec 1</span><span>9:00 PM</span></div></a></div>')

HOME = [li("PG", "Jon Doe", "101", ir="GTD"),                                 # (3) GTD retained in a projected slot
        li("SG", "Ann Lee", "102"), li("SF", "Ann Lee", "102"),               # (4) one player in two slots
        li("SF", "Bo Fox", "103"), li("PF", "Cy Hall", "104"), li("C", "Dee Moss", "105")]
HOME_INJ = [li("C", "Max Out", "109", ir="Out")]                              # (2) OUT player skipped -> promotion
AWAY = [li("PG", "Kai Ito", "201"), li("SG", "Lee Dort", "202",                 # (10) nested name spans, no title
           inner='<a href="/cbasketball/player/lee-dort-202"><span>Lee</span><span>L. Dort</span></a>'),
        li("SF", "Max Ray", "203")]                                            # (5) incomplete positional coverage
PAGE = "<html><body>" + SLATES + card("Away St", "Home U", team_ul("visit", AWAY), team_ul("home", HOME, HOME_INJ)) + \
       card("Far College", "Near State", team_ul("visit", [], no_data=True), team_ul("home", [], no_data=True)) + "</body></html>"

ADV = """<div class="advanced-lineups col-6"><div class="heading has-action">HOME U<div class="tag">* - Started Last Game.</div></div>
<table class="full-width makesortable"><thead><tr><th colspan="2"></th><th colspan="8">Last 5 Games</th><th colspan="2">Next Game</th></tr>
<tr><th class="align-l">NAME</th><th>POS</th><th>GP</th><th>GS</th><th>Usage%</th><th>MPG</th><th>PPG</th><th>RPG</th><th>3PA/G</th>
<th>FPTS/G</th><th>SAL</th><th>FPTS</th></tr></thead>
<tr><td><a href="/cbasketball/player/jon-doe-101">J. Doe*</a></td><td>G</td><td>9</td><td>9</td><td>25.8%</td><td>31.0</td><td>14.0</td>
<td>3.0</td><td>4.0</td><td>24.9</td><td>$6500</td><td>0.0</td></tr>
<tr><td><a href="/cbasketball/player/ann-lee-102">A. Lee</a></td><td>F</td><td>9</td><td>2</td><td>18.0%</td><td>20.0</td><td>7.0</td>
<td>5.0</td><td>1.0</td><td>15.0</td><td>$4800</td><td>21.5</td></tr></table></div>
<div class="paywall-full__box">Want to see the rest of the games? Subscribe Now To Access This Feature</div>"""


def test_parse_slates_and_standard_page():
    s = RL.parse_slates(PAGE)
    assert [(x["slate_id"], x["selected"], x["games"]) for x in s] == [("10", True, 2), ("11", False, None)]
    t = {x["team_name"]: x for x in RL.parse_standard(PAGE)}
    assert set(t) == {"Away St", "Home U", "Far College", "Near State"}
    assert [x["rotowire_player_id"] for x in t["Home U"]["slots"]] == ["101", "102", "102", "103", "104", "105"]


def test_02_out_player_skipped_and_replacement_is_projected_not_confirmed():
    t = {x["team_name"]: x for x in RL.parse_standard(PAGE)}
    sc = RL.team_scenario(t["Home U"])
    assert "109" not in sc["starters"] and sc["promotion_possible"] is True
    rows = RL.observation_rows([t["Home U"]], site="DraftKings", slate_id="10", collected_at=T0.isoformat(), page_sha="x",
                               acquisition_id="W1")
    r = {x["rotowire_player_id"]: x for x in rows}
    assert r["109"]["lineup_role"] == "INJURY_LIST" and r["109"]["lineup_status"] == "Out"
    assert r["105"]["lineup_role"] == RL.ROLE_PROJECTED            # never CONFIRMED_STARTER
    assert not any(x["lineup_role"] in IN.STARTER_STATUSES for x in rows)


def test_03_gtd_player_retained_in_projected_slot_and_04_multi_slot_dedup():
    t = {x["team_name"]: x for x in RL.parse_standard(PAGE)}
    sc = RL.team_scenario(t["Home U"])
    assert sc["starters"] == ["101", "102", "103", "104", "105"] and sc["lineup_coverage"] == RL.COMPLETE
    assert sc["eligibility"]["102"] == ["SG", "SF"]                 # every eligibility kept, one identity
    rows = RL.observation_rows([t["Home U"]], site="DraftKings", slate_id="10", collected_at=T0.isoformat(), page_sha="x",
                               acquisition_id="W1")
    assert sum(1 for x in rows if x["rotowire_player_id"] == "102") == 1
    assert {x["rotowire_player_id"]: x["lineup_status"] for x in rows}["101"] == "GTD"


def test_05_incomplete_and_missing_coverage_stay_incomplete():
    t = {x["team_name"]: x for x in RL.parse_standard(PAGE)}
    assert RL.team_scenario(t["Away St"])["lineup_coverage"] == RL.INCOMPLETE
    assert len(RL.team_scenario(t["Away St"])["starters"]) == 3      # nothing manufactured
    assert RL.team_scenario(t["Near State"])["lineup_coverage"] == RL.NO_DATA


def test_10_malformed_concatenated_name_resolved_from_link_fields():
    t = {x["team_name"]: x for x in RL.parse_standard(PAGE)}
    s = [x for x in t["Away St"]["slots"] if x["rotowire_player_id"] == "202"][0]
    assert s["display_text"] == "LeeL. Dort" and s["player_name"] == "Lee Dort" and s["name_source"] == "SLUG"


def test_advanced_fields_06_zero_fpts_and_07_previous_starter_are_evidence_only():
    a = RL.parse_advanced(ADV)
    assert a["paywalled"] is True and len(a["teams"]) == 1
    r = {x["rotowire_player_id"]: x for x in a["teams"][0]["rows"]}
    assert (r["101"]["adv_started_last_game"], r["101"]["adv_fpts_proj"], r["101"]["adv_mpg"], r["101"]["adv_usage_pct"],
            r["101"]["adv_salary"]) == (True, 0.0, 31.0, 25.8, 6500.0)
    assert r["102"]["adv_started_last_game"] is False
    # forecast pathway: FPTS 0 + previous-game starter never changes P(play) / minutes / starter status
    rows = pd.DataFrame({"game_id": "G1", "team_id": "T1", "player_id": ["P1", "P2"], "p_play": 0.9, "min_mu": [31.0, 20.0],
                         "min_sigma": 5.0, "role_diagnostic": "TOP5_MINUTES", **{f"{s}_mu": 1.0 for s in IN.L.STATS}})
    out, _ = IN.apply_availability(rows, None)
    ev = pd.DataFrame({"game_id": ["G1"], "player_id": ["P1"], "rw_lineup_role": [RL.ROLE_PROJECTED],
                       "rw_adv_fpts_proj": [0.0], "rw_adv_started_last_game": [True]})
    att = RL.attach(out, ev).set_index("player_id")
    assert att.loc["P1", "p_play"] == 0.9 and att.loc["P1", "min_mu"] == 31.0
    assert att.loc["P1", "availability_status"] == "NO_REPORT" and att.loc["P2", "rw_lineup_role"] == "NOT_ON_SLATE"


class _Ident:
    teams = {"Home U": "T1", "Away St": "T2"}
    players = {"101": "P1", "102": "P2", "103": "P3", "104": "P4", "105": "P5", "109": "P9", "201": "Q1", "202": "Q2", "203": "Q3"}

    def resolve_team(self, name):
        return (self.teams.get(name), "EXPLICIT_WEB_TEAM_MAP")

    def resolve(self, f):
        tid = self.teams.get(f["team_name"])
        pid = self.players.get(f["rotowire_player_id"]) if tid else None
        return {"canonical_team_id": tid, "canonical_player_id": pid,
                "identity_resolution_status": "RESOLVED" if pid else "UNMATCHED", "identity_method": "TEST"}


def test_store_dedupes_identical_content_and_evidence_frame_is_point_in_time(tmp_path):
    fetched = []

    def page(url, name):
        fetched.append(url)
        body = ADV if "advanced" in url else PAGE
        return {"content": body.encode()}, {"sha256": "sha-" + str(hash(body)), "collected_at": T0.isoformat()}
    rep = RL.acquire_lineups(page, tmp_path, "W1", identity=_Ident(), sites=("DraftKings",))
    assert rep["lineup_gets"] == 3 and rep["advanced_paywalled"] is True and rep["lineup_rows_new"] > 0
    n1 = len(RL.LineupStore(tmp_path).load())
    rep2 = RL.acquire_lineups(page, tmp_path, "W2", identity=_Ident(), sites=("DraftKings",))
    assert rep2["lineup_rows_new"] == 0 and len(RL.LineupStore(tmp_path).load()) == n1          # identical content
    games = pd.DataFrame({"canonical_game_id": ["G1"], "home_team_id": ["T1"], "away_team_id": ["T2"],
                          "feature_cutoff": [pd.Timestamp("2026-12-02T00:00:00Z")]})
    obs = RL.LineupStore(tmp_path).load()
    assert RL.evidence_frame(obs, games, T0 - pd.Timedelta(minutes=1)).empty                     # not yet knowable
    ev = RL.evidence_frame(obs, games, T0 + pd.Timedelta(hours=1)).set_index("player_id")
    assert ev.loc["P5", "rw_lineup_role"] == RL.ROLE_PROJECTED and ev.loc["P9", "rw_lineup_role"] == "INJURY_LIST"
    assert ev.loc["P1", "rw_adv_fpts_proj"] == 0.0 and ev.loc["Q1", "rw_lineup_coverage"] == RL.INCOMPLETE


def test_get_budget_is_enforced(tmp_path):
    def page(url, name):
        return {"content": PAGE.encode()}, {"sha256": url, "collected_at": T0.isoformat()}
    rep = RL.acquire_lineups(page, tmp_path, "W1", identity=_Ident(), max_gets=2)
    assert rep["lineup_gets"] == 2 and any("LINEUP_GET_BUDGET" in f or "RuntimeError" in f for f in rep["lineup_failures"])


def test_12_confirmed_unavailable_reaches_forecast_pathway_with_zero_play_and_minutes():
    rows = pd.DataFrame({"game_id": "G1", "team_id": "T1", "player_id": ["P1", "P2"], "p_play": 0.9, "min_mu": [31.0, 20.0],
                         "min_sigma": 5.0, "role_diagnostic": "TOP5_MINUTES", **{f"{s}_mu": 1.0 for s in IN.L.STATS}})
    av = pd.DataFrame([{"game_id": "G1", "player_id": "P1", "status": "OUT", "received_at": T0}])
    out, flags = IN.apply_availability(rows, av)
    r = out.set_index("player_id")
    assert (r.loc["P1", "p_play"], r.loc["P1", "min_mu"], r.loc["P1", "player_suppression"]) == (0.0, 0.0, "CONFIRMED_UNAVAILABLE")
    assert (r.loc["P1", "p_play_base"], r.loc["P1", "min_mu_base"]) == (0.9, 31.0)
    assert flags["G1"]["shock_players"] == ["P1"]                    # shock still judged on the baseline minutes
    assert r.loc["P2", "p_play"] == 0.9 and r.loc["P2", "min_mu"] == 20.0


def test_01_injury_report_player_absent_from_every_dfs_slate_reaches_availability(tmp_path):
    """The injury report is ingested independently of slate membership: a report-only player (no lineup row) is in the
    availability frame for his team's game."""
    import json
    store = RW.EventStore(tmp_path / "ev")
    e = {k: None for k in RW.EVENT_FIELDS}
    e.update({"provider": "ROTOWIRE", "event_kind": "SNAPSHOT_OBSERVATION", "rotowire_player_id": "777",
              "canonical_player_id": "P7", "canonical_team_id": "T1", "normalized_status": "OUT", "raw_status": "Out",
              "collected_at_utc": (T0 - pd.Timedelta(hours=2)).isoformat(), "knowable_at": (T0 - pd.Timedelta(hours=2)).isoformat(),
              "identity_resolution_status": "RESOLVED", "identity_method": "EXPLICIT_WEB_PLAYER_MAP"})
    e["semantic_key"] = RW.semantic_key(e)
    e["event_id"] = "RW-" + e["semantic_key"][:20]
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps(e) + "\n")
    games = pd.DataFrame({"canonical_game_id": ["G1"], "home_team_id": ["T1"], "away_team_id": ["T2"],
                          "feature_cutoff": [T0 + pd.Timedelta(hours=5)]})
    fr, _ = RW.availability_frame(store.frame(), games, T0, states=pd.DataFrame(), omissions=pd.DataFrame())
    assert fr.set_index("player_id").loc["P7", "status"] == "OUT"
    assert RL.evidence_frame([], games, T0).empty                    # no lineup coverage needed


def test_s11_lineup_players_are_offered_to_the_persisted_map_rule_before_resolution(tmp_path):
    """Section 5: a lineup-only player (never on an injury page) is resolved through the SAME persisted CBBD-roster map
    rule (extend_maps) before storage; the map input carries the full title-attribute name, never the link text."""
    from cbb_platform.prod import rotowire_web_acquire as W
    ident, offered = _Ident(), []
    ident.players = {k: v for k, v in _Ident.players.items() if k != "105"}        # 105 not yet in the persisted map

    def automap(rows):
        f = W.lineup_map_fields(rows)
        offered.extend(f)
        if any(x["rotowire_player_id"] == "105" for x in f):
            ident.players["105"] = "P5"                                            # what extend_maps + reload would add

    def page(url, name):
        body = ADV if "advanced" in url else PAGE
        return {"content": body.encode()}, {"sha256": "sha-" + str(hash(body)), "collected_at": T0.isoformat()}
    RL.acquire_lineups(page, tmp_path, "W1", identity=ident, sites=("DraftKings",), automap=automap)
    obs = [r for r in RL.LineupStore(tmp_path).load() if r.get("rotowire_player_id") == "105"]
    assert obs and all(r["canonical_player_id"] == "P5" and r["identity_resolution_status"] == "RESOLVED" for r in obs)
    f105 = next(x for x in offered if x["rotowire_player_id"] == "105")
    assert f105["team_name"] in _Ident.teams and " ".join([f105["first_name"], f105["last_name"]]) == obs[0]["player_name"]

    def boom(rows):
        raise ValueError("map unavailable")
    rep = RL.acquire_lineups(page, tmp_path / "b", "W2", identity=_Ident(), sites=("DraftKings",), automap=boom)
    assert any("automap:ValueError" in x for x in rep["lineup_failures"]) and rep["lineup_rows_new"] > 0
