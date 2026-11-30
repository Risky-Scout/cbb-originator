#!/bin/bash
# runs inside the transient unit cbb-s11-dryrun (uid cbb-originator, ProtectSystem=strict, PrivateNetwork, sandbox RW only)
set -u
S=$CBB_CODE_COMMIT; T=/opt/sports-models/cbb-originator/releases/$S.tmp
Q=/var/lib/sports-models/cbb-originator/qa/s11-dryrun-20261130; PY=/opt/sports-models/cbb-originator/venv/bin/python
D=$Q/bin/s11_dryrun_stage.py; CG=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
cd "$T"
$PY -B "$D" reset > "$Q/out/reset.json" 2>&1 || { echo "RESET_FAIL"; exit 1; }
for x in "forecast 2026-11-30T12:24:30Z" "exports 2026-11-30T12:34:32Z" "health 2026-11-30T12:39:34Z"; do
  set -- $x
  echo "=== $1 start $(date -u +%FT%TZ)"
  echo 0 > "$CG/memory.peak" 2>/dev/null || true
  $PY -B "$D" "$1" "$2" > "$Q/out/$1.json" 2> "$Q/out/$1.err"; rc=$?
  echo "=== $1 rc=$rc end $(date -u +%FT%TZ) cgroup_peak=$(cat "$CG/memory.peak" 2>/dev/null)"
  [ "$rc" = 0 ] || { echo "CHAIN_STOPPED_AT $1"; exit "$rc"; }
done
$PY -B "$D" lineups "$Q/probe" > "$Q/out/lineups.json" 2> "$Q/out/lineups.err" || { echo "LINEUPS_FAIL"; exit 1; }
echo "=== window start $(date -u +%FT%TZ)"
$PY -B "$D" window "16:00" "2026-11-30T21:04:00Z" > "$Q/out/window.json" 2> "$Q/out/window.err"; rc=$?
echo "=== window rc=$rc end $(date -u +%FT%TZ) cgroup_peak=$(cat "$CG/memory.peak" 2>/dev/null)"
[ "$rc" = 0 ] || { echo "CHAIN_STOPPED_AT window"; exit "$rc"; }
echo CHAIN_DONE
