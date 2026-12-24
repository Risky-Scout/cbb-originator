"""Regression from incomplete provider results to saved distributions and export selection."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import duckdb
import pandas as pd
from cbb_platform.game import forecast as gf, markets as gm
from cbb_platform.prod import game_exports as gx, lifecycle as life


class RefreshBatches(TestCase):
    def merged(self, *flags):
        batches = [dict(status="COMPLETE", game_pmfs=1, games_due=1, failed=0,
                        ratings_fresh={"TEAM_RATINGS_FRESH": f} if f is not None else {}) for f in flags]
        out = life._merge_game_forecast(batches)
        self.assertEqual(out["game_pmfs"], len(flags))
        self.assertEqual(out["status"], "COMPLETE")
        self.assertEqual([p["ratings_fresh"].get("TEAM_RATINGS_FRESH") for p in batches], list(flags))
        return life.game_state({}, {"game_forecast": out}, False)["TEAM_RATINGS_FRESH"]

    def test_stale_batch_survives_in_either_order(self):
        self.assertIs(self.merged(False, True), False)
        self.assertIs(self.merged(True, False), False)

    def test_unknown_batch_cannot_claim_fresh(self):
        self.assertIsNone(self.merged(None, True))
        self.assertIs(self.merged(False, None), False)

    def test_fully_fresh_unchanged(self):
        self.assertIs(self.merged(True, True), True)


class ExportRecovery(TestCase):
    day = "2026-12-21"
    cutoff = pd.Timestamp("2026-12-21T11:00:00Z")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ops = Path(tmp.name)
        self.day_dir = self.ops / "forecasts" / self.day
        self.db = str(self.ops / "test.duckdb")
        self.sql("create schema metadata", "create schema flagship",
                 "create table metadata.prod_schedule(canonical_game_id varchar, status varchar)",
                 "insert into metadata.prod_schedule values ('x', 'final'), ('y','FINAL')",
                 """create table flagship.games(canonical_game_id varchar, season integer,
                    game_date_et date, scheduled_tip_utc timestamp, home_team_id varchar, away_team_id varchar,
                    neutral_site boolean, conference_game boolean, home_points integer, away_points integer,
                    home_conference_id varchar, away_conference_id varchar, game_universe varchar)""",
                 """insert into flagship.games values
                    ('x',2027,'2026-12-20','2026-12-20 20:00:00','a','b',true,false,74,70,'q','q','DI_VS_DI'),
                    ('y',2027,'2026-12-20','2026-12-20 21:00:00','c','d',true,false,NULL,NULL,'q','q','DI_VS_DI')""",
                 """create table flagship.team_game_outcomes(canonical_game_id varchar,
                    canonical_team_id varchar, overtime_count integer, fga integer, orb integer,
                    tov_total integer, fta integer, historical_knowable_at timestamp)""",
                 """insert into flagship.team_game_outcomes values
                    ('x','a',0,58,10,12,20,'2026-12-21 01:00:00'),
                    ('x','b',0,58,10,12,20,'2026-12-21 01:00:00')""")

    def sql(self, *statements):
        con = duckdb.connect(self.db)
        try:
            for q in statements:
                con.execute(q)
        finally:
            con.close()

    def promote(self, at):
        self.sql("update flagship.games set home_points=91, away_points=64 where canonical_game_id='y'",
                 f"""insert into flagship.team_game_outcomes values
                    ('y','c',0,58,10,12,20,'{at}'), ('y','d',0,58,10,12,20,'{at}')""")

    def emit(self, hour):
        sid = f"F{hour}"
        games = pd.DataFrame([dict(canonical_game_id="z", home_team_id="c", away_team_id="a",
                                   neutral_site=True, scheduled_tip_utc="2026-12-21T23:00:00Z",
                                   cutoff="2026-12-21T22:00:00Z")])
        snap = dict(snapshot_id=sid, slate_date=self.day, prediction_as_of=f"{self.day}T{hour}:00:00Z",
                    state_version="S"+sid, run_id="TEST", model_version="TEST")
        rec = gf.forecast(self.day_dir/sid, snap, games, self.db, self.cutoff, None, 2027)
        self.assertEqual(rec["status"], "COMPLETE", rec)
        return rec, gx.game_pmfs(self.ops, self.day).iloc[0].to_dict()

    def test_recovery_reaches_board_input_without_rewriting_history(self):
        first, a = self.emit(12)
        saved = self.day_dir / "F12" / gf.FILE
        old = saved.read_bytes()
        self.promote("2026-12-21 02:00:00")
        second, b = self.emit(13)
        self.assertEqual(a["game_id"], b["game_id"])
        self.assertEqual(b["forecast_id"], "F13")
        self.assertEqual(saved.read_bytes(), old)
        self.assertEqual(gx.game_pmfs(self.ops, self.day, at="2026-12-21T12:30:00Z").iloc[0]["pmf_sha256"],
                         a["pmf_sha256"])
        self.assertEqual(a["ratings_games"], 1)
        self.assertEqual(b["ratings_games"], 2)
        self.assertFalse(first["ratings_fresh"]["TEAM_RATINGS_FRESH"])
        self.assertTrue(second["ratings_fresh"]["TEAM_RATINGS_FRESH"])
        self.assertNotEqual(a["pmf_sha256"], b["pmf_sha256"])
        self.assertTrue(gm.coherence(gf.pmf_of(b))["COHERENT"])
        self.assertEqual(self.emit(22)[1]["forecast_id"], "F13")

    def test_knowable_at_cutoff_does_not_move_price(self):
        _, a = self.emit(12)
        self.promote("2026-12-21 11:00:00")
        second, b = self.emit(13)
        self.assertFalse(second["ratings_fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(a["pmf_sha256"], b["pmf_sha256"])
