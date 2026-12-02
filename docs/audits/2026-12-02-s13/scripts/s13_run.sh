#!/bin/bash
# S13 guarded research runner (Droplet). Usage: s13_run.sh "<harness args>" ["<harness args>" ...]
# One transient unit per step: uid cbb-originator, MemoryMax 1200M, swap 0, CPUQuota 50%, Nice 15, IO idle, RuntimeMaxSec 34 min,
# /var/lib/sports-models read-only except this QA root. A step starts only when no production unit other than quotes is
# active, MemAvailable - 1200M >= 4 GiB, disk free >= 41,339,060,224 B (38.5 GiB), and no production window opens within 35 min.
Q=/var/lib/sports-models/cbb-originator/qa/s13-20261202
S12W=/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp/work
V=/opt/sports-models/cbb-originator/venv/bin/python
WIN="1100 1330 1500 1800 2100 2300"
ok_to_start() {
  systemctl list-units --no-legend --state=activating,active 'cbb-originator-*.service' | grep -v quotes | grep -q . && return 1
  [ -e /run/cbb-s12-deploy.lock ] && ! flock -n /run/cbb-s12-deploy.lock true && return 1
  local ma=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo)
  [ $((ma - 1200*1024*1024)) -ge $((4*1024*1024*1024)) ] || return 1
  [ $(df -B1 --output=avail / | tail -1) -ge 41339060224 ] || return 1
  local now=$((10#$(date -u +%H)*60 + 10#$(date -u +%M)))
  for w in $WIN; do local s=$((10#${w:0:2}*60 + 10#${w:2:2})); local dt=$(( (s - now + 1440) % 1440 ))
    [ $dt -le 35 ] && return 1
    [ $(( (now - s + 1440) % 1440 )) -le 25 ] && return 1
  done; return 0; }
for step in "$@"; do
  until ok_to_start; do sleep 60; done
  echo "$(date -u +%FT%TZ) START $step"
  systemd-run --wait --pipe --quiet --uid=cbb-originator --gid=cbb-originator -p MemoryMax=1200M -p MemorySwapMax=0 -p RuntimeMaxSec=2040 \
    -p CPUQuota=50% -p Nice=15 -p IOSchedulingClass=idle -p WorkingDirectory=$Q \
    -p ReadOnlyPaths=/var/lib/sports-models -p ReadWritePaths=$Q \
    -E CBB_PROD_ROOT=/var/lib/sports-models/cbb-originator/prod -E TZ=America/New_York \
    -E PYTHONPATH=$Q/code -E GSP_OUT=$S12W -E S13_WORK=$Q/work -E S13_RES=$Q/results -E S12_GSP_SCRIPTS=$Q/s12gsp \
    -E OMP_NUM_THREADS=1 -E OPENBLAS_NUM_THREADS=1 -E MKL_NUM_THREADS=1 -E NUMEXPR_NUM_THREADS=1 -E CBB_DUCKDB_THREADS=1 \
    -E PYTHONDONTWRITEBYTECODE=1 $V -B $Q/scripts/s13_harness.py $step 2>&1 | grep -v -i cookie
  rc=${PIPESTATUS[0]}; echo "$(date -u +%FT%TZ) END $step rc=$rc"; [ $rc -eq 0 ] || exit $rc
done
echo ALLDONE
