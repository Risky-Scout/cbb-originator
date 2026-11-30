"""S11 dry run driver: one 2026-11-30 production stage on the staged candidate against the sandbox roots.
    s11_dryrun_stage.py reset                 (keep PREP / FEATURE_WARMUP / WALK_FORWARD PASS, blank every later stage)
    s11_dryrun_stage.py STAGE CLOCK_START_ISO (forecast exports health)
    s11_dryrun_stage.py lineups PROBE_DIR     (authenticated 18:26Z lineup pages -> sandbox lineup_observations.jsonl)
    s11_dryrun_stage.py window LABEL CLOCK    (a later RotoWire window: Phase B forecast + exports, no acquisition)
"""
import json, os, sys, time
from datetime import date
from pathlib import Path

import pandas as pd

from cbb_platform import duckdb_limits as DLM
from cbb_platform.prod import lifecycle as L, morning_stages as MS

DAY = date(2026, 11, 30)
PROD = Path(os.environ["CBB_PROD_ROOT"]); OPS = PROD / "ops"
assert all("/qa/s11-dryrun-" in os.environ[k] for k in ("CBB_PROD_ROOT", "CBB_WF_ROOT", "CBB_EXPORT_ROOT"))

if sys.argv[1] == "reset":
    with MS.locked(OPS, DAY) as p:
        for s in ("PREP", "FEATURE_WARMUP", "WALK_FORWARD"):
            assert p[s]["STATUS"] == MS.PASS, s
        for s in MS.STAGES[MS.STAGES.index("WALK_FORWARD") + 1:]:
            p[s] = MS._blank_stage(s)
        p.update(MORNING_COMPLETE=False, RECOVERY_REQUIRED=False, RECOVERY_LAST_ACTION=None,
                 RECOVERY={"ACTIVE": False, "PASSES_REQUESTED": 0, "HISTORY": []}, CODE_COMMIT=os.environ["CBB_CODE_COMMIT"])
    print(json.dumps({"reset": True, "first_incomplete": MS.first_incomplete(MS.load(OPS, DAY))}))
    raise SystemExit(0)

if sys.argv[1] == "lineups":
    import gzip
    from cbb_platform.prod import config as PC, rotowire_feed as RW, rotowire_lineups as RL, rotowire_web_acquire as W
    from cbb_platform.prod import history_extract as HX
    ctx = RW.load_identity_context(PC.STATE_ROOT, HX.resolve())
    ident = W.WebIdentity(ctx, PC.ROTOWIRE_MAP_ROOT)
    pdir = Path(sys.argv[2]); at = "2026-11-30T18:26:30+00:00"
    std = gzip.decompress((pdir / "daily_ncaab_lineups_php.html.gz").read_bytes()).decode()
    adv = RL.parse_advanced(gzip.decompress((pdir / "daily_ncaab_advanced_lineups_php.html.gz").read_bytes()).decode())
    sel = next(s["slate_id"] for s in RL.parse_slates(std) if s["selected"])
    rows = RL.observation_rows(RL.parse_standard(std), site="DraftKings", slate_id=sel, collected_at=at,
                               page_sha="probe-20261130T1826Z", acquisition_id="PROBE-S11", adv=adv)
    maps = W._map_counts(W.extend_maps(ctx, W.lineup_map_fields(rows), PC.ROTOWIRE_MAP_ROOT, pd.Timestamp(at).to_pydatetime())); ident.reload()
    n = RL.LineupStore(PC.ROTOWIRE_WEB_ROOT).append(rows, ident)
    st = pd.Series([r.get("identity_resolution_status") for r in rows]).value_counts().to_dict()
    print(json.dumps({"maps": maps, "lineup_rows": n, "identity": st, "roles": pd.Series([r["lineup_role"] for r in rows]).value_counts().to_dict()}))
    raise SystemExit(0)

DLM.install()
if sys.argv[1] == "window":
    label, t0 = sys.argv[2], pd.Timestamp(sys.argv[3]); w0 = time.time()
    life = L.Life(ops_root=OPS, prod_root=PROD, clock=lambda: (t0 + pd.Timedelta(seconds=time.time() - w0)).to_pydatetime())
    rec = L.forecast(life, label)
    ex = L._brief(L.exports_for(life, DAY))
    print(json.dumps({"window": label, "status": rec.get("status"), "snapshot_id": rec.get("snapshot_id"), "exports": ex}, default=str)[:4000])
    raise SystemExit(0 if rec.get("status") == "FORECAST" else 1)

stage, t0 = sys.argv[1], pd.Timestamp(sys.argv[2])
w0 = time.time()
life = L.Life(ops_root=OPS, prod_root=PROD, clock=lambda: (t0 + pd.Timedelta(seconds=time.time() - w0)).to_pydatetime())
code, out = MS.run_stage(life, DAY, MS.CLI_STAGES[stage])
fin = MS.finalize(life, DAY, MS.CLI_STAGES[stage], env={"SERVICE_RESULT": "success", "EXIT_CODE": "exited", "EXIT_STATUS": str(code)})
print(json.dumps({"stage": stage, "code": code, "out": out, "finalize": fin}, default=str)[:6000])
raise SystemExit(code)
