"""Quote identity: a player is matched under every exact name production knows him by (core.players display name and
every roster name), never fuzzily. 2026-12-21: 'Mo Dioubate' (LSU 2026-27 roster) was stored in core.players as
'Mouhamed Dioubate' (his first historical name), so all 69 of his quotes from 11-26 to 12-18 were IDENTITY_MISMATCH."""
import duckdb
import pandas as pd

from cbb_platform.prod import matching as MT, run as RN


def _db(tmp_path):
    p = tmp_path / "canonical_asof.duckdb"
    con = duckdb.connect(str(p))
    con.execute("CREATE SCHEMA core; CREATE SCHEMA flagship")
    con.execute("CREATE TABLE core.teams (canonical_team_id VARCHAR, school VARCHAR, display_name VARCHAR, mascot VARCHAR)")
    con.execute("INSERT INTO core.teams VALUES ('T-lsu', 'LSU', 'LSU Tigers', 'Tigers'), ('T-opp', 'Opp', 'Opp U', 'X')")
    con.execute("CREATE TABLE core.players (canonical_player_id VARCHAR, display_name VARCHAR)")
    con.execute("""INSERT INTO core.players VALUES ('P-mo', 'Mouhamed Dioubate'), ('P-same', 'Taylor Bol Bowen'),
                   ('P-hist', 'Old Only')""")
    con.execute("CREATE TABLE flagship.rosters (canonical_player_id VARCHAR, canonical_team_id VARCHAR, season INTEGER, player_name VARCHAR)")
    con.execute("""INSERT INTO flagship.rosters VALUES ('P-mo', 'T-ken', 2026, 'Mouhamed Dioubate'), ('P-mo', 'T-lsu', 2027, 'Mo Dioubate'),
                   ('P-same', 'T-lsu', 2027, 'Taylor Bol Bowen'), ('P-new', 'T-opp', 2027, 'Fresh Man'),
                   ('P-twin1', 'T-lsu', 2027, 'Chris Smith'), ('P-twin2', 'T-opp', 2027, 'Chris Smith')""")
    con.close()
    return p


def test_label_is_the_latest_roster_name_and_aliases_keep_every_exact_name(tmp_path):
    db = _db(tmp_path)
    _, players = RN._names(db)
    lab = players.set_index("canonical_player_id")["display_name"].to_dict()
    assert lab["P-mo"] == "Mo Dioubate" and lab["P-same"] == "Taylor Bol Bowen"
    assert lab["P-hist"] == "Old Only" and lab["P-new"] == "Fresh Man"           # no roster row / no core row
    al = RN.name_aliases(db)
    assert al["P-mo"] == {"Mouhamed Dioubate", "Mo Dioubate"} and al["P-new"] == {"Fresh Man"}


def _quotes(*names):
    return pd.DataFrame({"quote_status": "VALID", "canonical_game_id": "G1", "provider_player_name": list(names),
                         "suppression_reason": None})


def _cands(aliases, pids):
    rows = [{"game_id": "G1", "team_id": "T", "player_id": p, "display_name": n} for p in pids for n in sorted(aliases[p])]
    return pd.DataFrame(rows)


def test_matcher_accepts_either_exact_name_and_stays_strict(tmp_path):
    al = RN.name_aliases(_db(tmp_path))
    c = _cands(al, ["P-mo", "P-same", "P-twin1", "P-twin2"])
    q = MT.match_players(_quotes("Mo Dioubate", "Mouhamed Dioubate", "Taylor Bol Bowen", "Chris Smith", "Mo Diubate",
                                 "Malique Ewin"), c, None)
    assert list(q["canonical_player_id"][:3]) == ["P-mo", "P-mo", "P-same"]
    assert list(q["suppression_reason"][3:]) == ["AMBIGUOUS_PLAYER", "UNMATCHED_PLAYER", "UNMATCHED_PLAYER"]   # never fuzzy


def test_old_single_name_candidates_reproduce_the_defect(tmp_path):
    c = pd.DataFrame([{"game_id": "G1", "team_id": "T", "player_id": "P-mo", "display_name": "Mouhamed Dioubate"}])
    q = MT.match_players(_quotes("Mo Dioubate"), c, None)
    assert q["suppression_reason"].iloc[0] == "UNMATCHED_PLAYER"


def test_names_without_rosters_relation_falls_back_to_core_players(tmp_path):
    p = tmp_path / "h.duckdb"
    con = duckdb.connect(str(p))
    con.execute("CREATE SCHEMA core; CREATE TABLE core.teams (canonical_team_id VARCHAR, school VARCHAR, display_name VARCHAR, mascot VARCHAR)")
    con.execute("CREATE TABLE core.players (canonical_player_id VARCHAR, display_name VARCHAR); INSERT INTO core.players VALUES ('P1', 'A B')")
    con.close()
    _, players = RN._names(p)
    assert players.to_dict("records") == [{"canonical_player_id": "P1", "display_name": "A B"}]
    assert RN.name_aliases(p) == {"P1": {"A B"}}
