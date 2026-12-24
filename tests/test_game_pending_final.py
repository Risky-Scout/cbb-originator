"""A provider FINAL can precede promotion of the team/player box scores."""
import datetime as dt
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import numpy as np
import pandas as pd
from cbb_platform.game import forecast as gf, ratings as gr


D1 = dt.date(2026, 12, 20)
CUT = pd.Timestamp("2026-12-21T11:00:00Z")


class DailyFreshness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = str(self.root / "state.duckdb")
        self.fit = gr.RatingParams(tau_days=150, lam_off=5, lam_def=5, lam_pace=2, lam_league=10)
        self.prior = gr.Ratings(list("abcd"), np.zeros(4), np.zeros(4), np.zeros(4),
                                105., 2., 68., {"state_id": "prior"})
        self.hist = pd.DataFrame({
            "game_id": ["g1", "g2"], "home": ["a", "c"], "away": ["b", "d"],
            "home_pts": [80, 96], "away_pts": [74, 65], "poss": [70., 68.],
            "poss_game": [70., 68.], "neutral": [False, False],
            "game_date_et": [pd.Timestamp(D1)] * 2,
            "knowable_at": [CUT - pd.Timedelta(hours=h) for h in (9, 8)]})
        self.sql("create schema flagship", "create schema metadata",
                 """create table flagship.games(canonical_game_id varchar, game_date_et date,
                    game_universe varchar, home_points integer, away_points integer)""",
                 "create table metadata.prod_schedule(canonical_game_id varchar, status varchar)",
                 """insert into flagship.games values
                 ('g1','2026-12-20','DI_VS_DI',80,74), ('g2','2026-12-20','DI_VS_DI',null,null),
                 ('g3','2026-12-20','DI_VS_DI',null,null), ('g4','2026-12-20','DI_VS_DI',null,null),
                 ('g5','2026-12-20','DI_VS_DI',null,null), ('g6','2026-12-20','DI_VS_NON_DI',null,null),
                 ('g7','2026-12-19','DI_VS_DI',null,null)""",
                 """insert into metadata.prod_schedule values
                 ('g1','final'), ('g2','FINAL'), ('g3','postponed'), ('g4','cancelled'),
                 ('g5','canceled'), ('g6','final'), ('g7','final')""")

    def sql(self, *queries):
        con = duckdb.connect(self.db)
        try:
            for stmt in queries:
                con.execute(stmt)
        finally:
            con.close()

    def complete(self):
        self.sql("update flagship.games set home_points=96, away_points=65 where canonical_game_id='g2'")

    def daily(self, hist, pending=None):
        if pending is None:
            pending = gf.pending_finals(self.db, D1)
        return gf.daily_ratings(self.root, hist, CUT, self.prior, self.fit, pending)

    def evidence(self):
        return {p.name: hashlib.sha256(p.read_bytes()).digest()
                for p in (self.root / gf.RATINGS_DIR).iterdir()}

    def test_final_without_promoted_box_is_pending(self):
        self.assertEqual(gf.pending_finals(self.db, D1), 1)
        self.complete()
        self.assertEqual(gf.pending_finals(self.db, D1), 0)

    def test_zero_zero_placeholder_is_pending(self):
        self.sql("update flagship.games set home_points=0, away_points=0 where canonical_game_id='g2'")
        self.assertEqual(gf.pending_finals(self.db, D1), 1)
        self.complete()
        self.assertEqual(gf.pending_finals(self.db, D1), 0)

    def test_scheduled_and_missing_schedule(self):
        self.sql("update metadata.prod_schedule set status='scheduled' where canonical_game_id='g2'")
        self.assertEqual(gf.pending_finals(self.db, D1), 1)
        self.sql("drop table metadata.prod_schedule")
        self.assertEqual(gf.pending_finals(self.db, D1), 0)
        self.assertEqual(gf.pending_finals_source(self.db), "NO_SCHEDULE_TABLE")

    def test_pending_recovery_does_not_overwrite_previous_ratings(self):
        old, a = self.daily(self.hist.iloc[:1])
        self.assertFalse(a["fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(a["game_ids"], ["g1"])
        idx = self.root / gf.RATINGS_DIR / "index.jsonl"
        original_index = idx.read_bytes()
        path = idx.parent / (old.meta["state_id"] + ".parquet")
        original_state = path.read_bytes()
        self.complete()
        new, b = self.daily(self.hist)
        self.assertEqual(b["source"], "REBUILT_RECOVERY_NOT_FRESH")
        self.assertTrue(b["fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(b["game_ids"], ["g1", "g2"])
        self.assertEqual(new.state_id(), gr.fit(self.hist, CUT, self.prior, self.fit).state_id())
        self.assertTrue(idx.read_bytes().startswith(original_index))
        self.assertEqual(path.read_bytes(), original_state)
        self.assertEqual(len(idx.read_text().splitlines()), 2)

    def test_legacy_partial_cache_is_flagged_without_rewriting(self):
        old, _ = self.daily(self.hist.iloc[:1], pending=0)  # reproduce legacy cache
        self.complete()
        evidence = self.evidence()
        with patch.object(gr, "fit", side_effect=AssertionError("unexpected intraday refit")):
            r, b = self.daily(self.hist)
        self.assertFalse(b["fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(b["fresh"]["d_minus_1_finals_in_ratings"], 1)
        self.assertEqual(b["fresh"]["d_minus_1_finals_in_state"], 2)
        self.assertEqual(b["game_ids"], ["g1"])
        self.assertEqual(r.state_id(), old.state_id())
        self.assertEqual(self.evidence(), evidence)

    def test_cached_status_cannot_hide_pending(self):
        self.daily(self.hist.iloc[:1], pending=0)
        _, b = self.daily(self.hist.iloc[:1], pending=1)
        self.assertFalse(b["fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(b["fresh"]["d_minus_1_awaiting_final"], 1)

    def test_unchanged_cache_stays_fresh(self):
        self.complete()
        a, x = self.daily(self.hist)
        b, y = self.daily(self.hist)
        self.assertEqual(a.state_id(), b.state_id())
        self.assertEqual(x["fresh"], y["fresh"])
        self.assertEqual(y["source"], "REUSED_DAILY_STATE")
        self.assertTrue(y["fresh"]["TEAM_RATINGS_FRESH"])

    def test_at_cutoff_excluded(self):
        self.complete()
        self.hist.loc[1, "knowable_at"] = CUT
        _, a = self.daily(self.hist)
        self.assertFalse(a["fresh"]["TEAM_RATINGS_FRESH"])
        self.assertEqual(a["game_ids"], ["g1"])


if __name__ == "__main__":
    unittest.main()
