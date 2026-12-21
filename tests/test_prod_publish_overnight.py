"""Overnight NO_QA_ACTIVATED_SET (isolated, no live publisher touched): the refusal never withdraws a valid previous
bundle whose games are all closed; a live bundle that still has pregame rows and is overdue is still withdrawn."""
import json

import pandas as pd

from cbb_platform.prod import public_pages as PG, web_publish as WP


def _site(tmp_path, cutoff, generated):
    web = tmp_path / "web"
    v = web / "releases" / "v20261220T233000Z-abc"
    v.mkdir(parents=True)
    (v / "cbb_public_v1.json").write_text(json.dumps(WP.V1_WITHHELD))
    (v / PG.DATA_FILE).write_text(json.dumps({"generated_at": generated, "games": [{"cutoff_utc": cutoff}]}))
    (web / "current").symlink_to("releases/v20261220T233000Z-abc")
    exp = tmp_path / "exports"
    (exp / "2026-12-21").mkdir(parents=True)                        # morning QA set not activated yet
    return web, exp


def test_overnight_refusal_keeps_the_closed_previous_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
    web, exp = _site(tmp_path, "2026-12-21T02:00:00+00:00", "2026-12-21T01:55:00+00:00")
    rec = WP.publish(pd.Timestamp("2026-12-21T09:05:00Z"), export_root=exp, web_root=web)
    assert rec["status"] == "REFUSED" and rec["reason"].startswith("NO_QA_ACTIVATED_SET")
    assert "withdrawal" not in rec
    assert (web / "current").resolve().name == "v20261220T233000Z-abc"


def test_overdue_bundle_with_pregame_rows_is_still_withdrawn(tmp_path, monkeypatch):
    monkeypatch.setenv(WP.FLAG, "enabled")
    web, exp = _site(tmp_path, "2026-12-21T23:00:00+00:00", "2026-12-21T05:00:00+00:00")
    rec = WP.publish(pd.Timestamp("2026-12-21T09:05:00Z"), export_root=exp, web_root=web)
    assert rec["status"] == "REFUSED" and rec["withdrawal"]["status"] == "WITHDRAWN"
    assert (web / "current").resolve().name == WP.UNAVAILABLE
