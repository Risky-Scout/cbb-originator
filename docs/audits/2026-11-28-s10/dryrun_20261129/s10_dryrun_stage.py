"""S10 dry run driver: one production morning stage of 2026-11-29 on the staged release, against the sandbox roots
(CBB_PROD_ROOT / CBB_WF_ROOT / CBB_EXPORT_ROOT from the unit env), with the lifecycle clock replayed from CLOCK_START.
    s10_dryrun_stage.py reset                     (sandbox progress: keep PREP PASS, blank every later stage)
    s10_dryrun_stage.py STAGE CLOCK_START_ISO     (STAGE in warmup walkforward forecast exports health)
"""
import json, os, sys, time
from datetime import date
from pathlib import Path

import pandas as pd

from cbb_platform import duckdb_limits as DLM
from cbb_platform.prod import lifecycle as L, morning_stages as MS

DAY = date(2026, 11, 29)
PROD = Path(os.environ["CBB_PROD_ROOT"]); OPS = PROD / "ops"
assert "/qa/s10-dryrun-" in str(PROD) and "/qa/s10-dryrun-" in os.environ["CBB_WF_ROOT"] and "/qa/s10-dryrun-" in os.environ["CBB_EXPORT_ROOT"]

if sys.argv[1] == "reset":
    with MS.locked(OPS, DAY) as p:
        assert p["PREP"]["STATUS"] == MS.PASS
        for s in MS.STAGES[1:]:
            p[s] = MS._blank_stage(s)
        p.update(MORNING_COMPLETE=False, RECOVERY_REQUIRED=False, RECOVERY_LAST_ACTION=None,
                 RECOVERY={"ACTIVE": False, "PASSES_REQUESTED": 0, "HISTORY": []}, CODE_COMMIT=os.environ["CBB_CODE_COMMIT"])
    print(json.dumps({"reset": True, "first_incomplete": MS.first_incomplete(MS.load(OPS, DAY))}))
    raise SystemExit(0)

stage, t0 = sys.argv[1], pd.Timestamp(sys.argv[2])
w0 = time.time()
DLM.install()
life = L.Life(ops_root=OPS, prod_root=PROD, clock=lambda: (t0 + pd.Timedelta(seconds=time.time() - w0)).to_pydatetime())
code, out = MS.run_stage(life, DAY, MS.CLI_STAGES[stage])
fin = MS.finalize(life, DAY, MS.CLI_STAGES[stage], env={"SERVICE_RESULT": "success", "EXIT_CODE": "exited", "EXIT_STATUS": str(code)})
print(json.dumps({"stage": stage, "code": code, "out": out, "finalize": fin}, default=str)[:6000])
raise SystemExit(code)
