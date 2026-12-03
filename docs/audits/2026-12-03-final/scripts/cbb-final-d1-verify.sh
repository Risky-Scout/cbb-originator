#!/bin/bash
# FINAL-D1 post-activation natural verification (owner 2026-12-03: "require successful natural production refresh verification
# following activation, including all five workbooks. Roll back if material regressions occur.")
# Runs 2026-12-04 12:40Z and 14:05Z (timer cbb-final-d1-verify.timer). Read-only unless HARD_FAIL -> rollback to 0f82c51.
set -uo pipefail
S=f6f0937397f3eeaeaa3f59bdcb71d91c10eb3a58; RB=0f82c512b682568e71f6d63411d1c81bd3501ec8; DAY=${VERIFY_DAY:-2026-12-04}
R=/opt/sports-models/cbb-originator; ENV=/etc/sports-models/cbb-originator.env; B=/var/lib/sports-models/cbb-originator
A=$B/audit/final-d1-20261203; LOG=$A/verify_receipt.jsonl; STATE=/root/cbb-final-d1-verify.state; [ "${DRYRUN:-0}" = 1 ] && { LOG=/tmp/cbb-d1-verify-dry.jsonl; STATE=/tmp/cbb-d1-verify-dry.state; }
rec(){ printf "{\"at\":\"%s\",\"event\":\"%s\",\"detail\":\"%s\"}\n" "$(date -u +%FT%TZ)" "$1" "$(echo "$2" | tr "\n\"" "  " | cut -c1-1500)" >> "$LOG"; }
exec 9>/run/cbb-final-d1-verify.lock; flock -n 9 || exit 0
[ -f "$STATE" ] && exit 0
FINAL=0; [ "$(date -u +%H%M)" -ge 1400 ] && FINAL=1
CUR=$(basename "$(readlink -f $R/current)")
[ "$CUR" = "$S" ] || { echo SUPERSEDED > $STATE; rec SUPERSEDED "current=$CUR"; exit 0; }
OUT=$(python3 -I - "$B" "$DAY" <<'PY'
import json, sys, zipfile, re, glob, subprocess
from pathlib import Path
B, day = Path(sys.argv[1]), sys.argv[2]
p = json.loads((B / "prod/ops/morning" / day / "progress.json").read_text()) if (B / "prod/ops/morning" / day / "progress.json").exists() else {}
st = {k: p.get(k, {}).get("STATUS") for k in ("PREP", "FEATURE_WARMUP", "WALK_FORWARD", "INITIAL_FORECAST", "EXPORTS", "HEALTH")}
mm, dd, yy = day[5:7], day[8:10], day[:4]
prior = subprocess.run(["date", "-d", day + " -1 day", "+%m_%d_%Y"], capture_output=True, text=True).stdout.strip()
E = B / "exports" / day
want = {f"CBB_Boards_{mm}_{dd}_{yy}.xlsx": 5, f"CBB_Distributions_{mm}_{dd}_{yy}.xlsx": 1, f"CBB_Grades_{prior}.xlsx": 11,
        f"CBB_Performance_{mm}_{dd}_{yy}.xlsx": 10, f"CBB_Game_Performance_{mm}_{dd}_{yy}.xlsx": 12}
wb = {}
for f, n in want.items():
    try:
        names = re.findall(r"<sheet name=\"([^\"]*)\"", zipfile.ZipFile(E / f).read("xl/workbook.xml").decode())
        wb[f] = "OK" if len(names) >= n and (not f.startswith("CBB_Grades") or names[1] == "Success by Stat and Role") else f"SHEETS {len(names)}"
    except Exception as e:
        wb[f] = f"MISSING {type(e).__name__}"
try:
    qa = json.loads((E / "public/qa_receipt.json").read_text()).get("WIZARDOFODDS_ROW_QA")
except Exception:
    qa = "MISSING"
abort = subprocess.run("journalctl --since \"2026-12-03 21:47\" --no-pager -o cat -u \"cbb-originator-availability@*\" | grep -c PHASE_B_WATCHDOG_ABORT",
                       shell=True, capture_output=True, text=True).stdout.strip()
print(json.dumps({"morning_complete": p.get("MORNING_COMPLETE"), "stages": st, "workbooks": wb, "public_qa": qa, "watchdog_aborts_since_deploy": int(abort or 0)}))
PY
)
rec CHECK "final=$FINAL $OUT"
VERD=$(echo "$OUT" | python3 -I -c "
import json,sys; d=json.load(sys.stdin); final=int(sys.argv[1])
failed=[k for k,v in d[\"stages\"].items() if v and v not in (\"PASS\",\"RUNNING\",\"PENDING\",None) and \"FAIL\" in str(v)]
ok=d[\"morning_complete\"] is True and all(v==\"PASS\" for v in d[\"stages\"].values()) and all(v==\"OK\" for v in d[\"workbooks\"].values()) and d[\"public_qa\"]==\"PASS\" and d[\"watchdog_aborts_since_deploy\"]==0
if ok: print(\"PASS\")
elif failed and any(k in (\"INITIAL_FORECAST\",\"EXPORTS\") for k in failed): print(\"HARD_FAIL stage \"+\",\".join(failed))
elif d[\"watchdog_aborts_since_deploy\"]>0: print(\"HARD_FAIL watchdog_abort\")
elif final and any(v.startswith(\"MISSING\") for v in d[\"workbooks\"].values()): print(\"HARD_FAIL workbooks_missing\")
elif final: print(\"FAIL_NEEDS_OPERATOR_REVIEW\")
else: print(\"PENDING\")
" $FINAL)
rec VERDICT "$VERD"; [ "${DRYRUN:-0}" = 1 ] && { echo "DRYRUN verdict: $VERD"; exit 0; }
case "$VERD" in
  PASS) echo PASS > $STATE; exit 0;;
  PENDING) exit 0;;
  FAIL_NEEDS_OPERATOR_REVIEW) echo "$VERD" > $STATE; exit 0;;
esac
# HARD_FAIL: roll back to $RB once no CBB unit is active (<= 20 min)
for i in $(seq 1 40); do
  busy=""; for u in $(systemctl list-units --all --plain --no-legend "cbb-originator-*.service" | awk "{print \$1}"); do
    a=$(systemctl show "$u" -p ActiveState --value); case "$a" in inactive|failed) ;; *) busy="$u";; esac; done
  [ -z "$busy" ] && break; sleep 30; done
[ -n "$busy" ] && { echo "ROLLBACK_BLOCKED $busy" > $STATE; rec ROLLBACK_BLOCKED "$busy active after 20 min"; exit 0; }
(cd "$R/releases/$RB" && sha256sum -c --quiet "$R/releases/$RB.sha256sums") || { echo ROLLBACK_TREE_BAD > $STATE; rec ROLLBACK_TREE_BAD "$RB"; exit 0; }
cd "$R" && ln -sfn "releases/$RB" current.new && mv -T current.new current
echo "$S" > ROLLBACK_RELEASE.new && mv -T ROLLBACK_RELEASE.new ROLLBACK_RELEASE
sed -i "s/^CBB_EXPECTED_COMMIT=.*/CBB_EXPECTED_COMMIT=$RB/" "$ENV"
PF=$(systemd-run --pipe --wait --collect -p EnvironmentFile=$ENV $(cat /root/cbb-unit-env.args) "$R/current/deploy/droplet/bin/cbb-originator-run" preflight 2>&1 | tail -c 400)
echo "ROLLED_BACK $VERD" > $STATE; rec ROLLED_BACK "$VERD; current=$(basename $(readlink -f $R/current)); preflight: $PF"
