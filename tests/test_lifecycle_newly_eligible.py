"""FT-0 closeout: a refresh window forecasts pre-cutoff slate games that no earlier FORECAST snapshot contains (a TBD tip that
became EXACT after INITIAL), in addition to the games whose availability changed; already-forecast games are not added."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd

from cbb_platform.prod import lifecycle as L


def _life(tmp_path, recs):
    (tmp_path / "forecasts").mkdir()
    (tmp_path / "forecasts" / "index.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
    return SimpleNamespace(forecasts=lambda *p: tmp_path.joinpath("forecasts", *p))


def _games(ids):
    return pd.DataFrame({"canonical_game_id": ids})


def test_never_forecast_lists_only_games_absent_from_every_forecast_snapshot(tmp_path):
    life = _life(tmp_path, [{"slate_date": "2026-11-28", "snapshot_id": "F1", "status": "FORECAST", "games": ["G-a", "G-b"]},
                            {"slate_date": "2026-11-28", "snapshot_id": "F2", "status": "NO_FORECAST_DUE", "games": ["G-c"]},
                            {"slate_date": "2026-11-28", "snapshot_id": "F3", "status": "FORECAST", "games": ["G-b"]}])
    assert L.never_forecast(life, _games(["G-a", "G-b", "G-c", "G-d"])) == ["G-c", "G-d"]


def test_never_forecast_empty_index_returns_every_slate_game(tmp_path):
    life = _life(tmp_path, [])
    assert L.never_forecast(life, _games(["G-x"])) == ["G-x"]
