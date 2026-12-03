#!/bin/bash
# Defect D-1 read-only profiler runner: production availability-unit environment, uid cbb-originator, MemoryMax 1400M, swap 0,
# one core, Nice 15, IO idle, RuntimeMaxSec 34 min; /var/lib/sports-models READ-ONLY except D1_OUT; same start guard as final_run.sh.
Q=/var/lib/sports-models/cbb-originator/qa/s14-20261202
R=${D1_RELEASE:-/opt/sports-models/cbb-originator/releases/0f82c512b682568e71f6d63411d1c81bd3501ec8}
V=/opt/sports-models/cbb-originator/venv/bin/python
O=${D1_OUT:-$Q/d1}
WIN="1100 1330 1500 1800 2100 2300"
ok_to_start() {
  systemctl list-units --no-legend --state=activating,active 'cbb-originator-*.service' | grep -v quotes | grep -q . && return 1
  local ma=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo)
  [ $((ma - 1400*1024*1024)) -ge $((4*1024*1024*1024)) ] || return 1
  [ $(df -B1 --output=avail / | tail -1) -ge 41339060224 ] || return 1
  local now=$((10#$(date -u +%H)*60 + 10#$(date -u +%M)))
  for w in $WIN; do local s=$((10#${w:0:2}*60 + 10#${w:2:2})); local dt=$(( (s - now + 1440) % 1440 ))
    [ $dt -le 35 ] && return 1
    [ $(( (now - s + 1440) % 1440 )) -le 25 ] && return 1
  done; return 0; }
mkdir -p $O/tmp; chown -R cbb-originator:cbb-originator $O
for step in "$@"; do
  until ok_to_start; do sleep 60; done
  echo "$(date -u +%FT%TZ) START $step"
  systemd-run --wait --pipe --quiet --uid=cbb-originator --gid=cbb-originator -p MemoryMax=1400M -p MemorySwapMax=0 -p RuntimeMaxSec=2040 \
    -p CPUQuota=100% -p Nice=15 -p IOSchedulingClass=idle -p WorkingDirectory=$O -p PrivateTmp=yes \
    -p ReadOnlyPaths=/var/lib/sports-models -p ReadWritePaths=$O -p EnvironmentFile=/etc/sports-models/cbb-originator.env \
    -E PYTHONPATH=$R -E D1_OUT=$O -E D1_CAND=$O/cand -E TMPDIR=$O/tmp -E TZ=America/New_York -E PYTHONUNBUFFERED=1 -E CBB_GAME_MODEL=SHADOW \
    -E CBB_APP_ROOT=$R -E CBB_PROD_ROOT=/var/lib/sports-models/cbb-originator/prod -E CBB_WF_ROOT=/var/lib/sports-models/cbb-originator/walkforward \
    -E CBB_EXPORT_ROOT=$O/exports -E CBB_DUCKDB_THREADS=1 \
    -E OMP_NUM_THREADS=1 -E OPENBLAS_NUM_THREADS=1 -E MKL_NUM_THREADS=1 -E NUMEXPR_NUM_THREADS=1 \
    -E PYTHONDONTWRITEBYTECODE=1 $V -B $Q/scripts/final_d1_profile.py $step 2>&1 | grep -v -i -E "cookie|key|token"
  rc=${PIPESTATUS[0]}; echo "$(date -u +%FT%TZ) END $step rc=$rc"
done
echo ALLDONE
