#!/bin/bash
# runs inside the transient unit cbb-s10-dryrun (uid cbb-originator, ProtectSystem=strict, PrivateNetwork, sandbox RW only)
set -u
S=486dc3405a414e06e99d130d80f8319eb464e3c2; T=/opt/sports-models/cbb-originator/releases/$S.tmp
Q=/var/lib/sports-models/cbb-originator/qa/s10-dryrun-20261129; PY=/opt/sports-models/cbb-originator/venv/bin/python
D=$Q/bin/s10_dryrun_stage.py; CG=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
cd "$T"
$PY -B "$D" reset > "$Q/out/reset.json" 2>&1 || { echo "RESET_FAIL"; exit 1; }
for x in "warmup 2026-11-29T11:13:30Z" "walkforward 2026-11-29T11:22:30Z" "forecast 2026-11-29T12:13:00Z" \
         "exports 2026-11-29T12:29:00Z" "health 2026-11-29T12:35:00Z"; do
  set -- $x
  echo "=== $1 start $(date -u +%FT%TZ)"
  echo 0 > "$CG/memory.peak" 2>/dev/null || true
  $PY -B "$D" "$1" "$2" > "$Q/out/$1.json" 2> "$Q/out/$1.err"; rc=$?
  echo "=== $1 rc=$rc end $(date -u +%FT%TZ) cgroup_peak=$(cat "$CG/memory.peak" 2>/dev/null)"
  [ "$rc" = 0 ] || [ "$1" = warmup ] || { echo "CHAIN_STOPPED_AT $1"; exit "$rc"; }
done
echo CHAIN_DONE
