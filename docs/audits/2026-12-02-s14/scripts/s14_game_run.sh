#!/bin/bash
# S14 WU1-WU3 guarded runner (Droplet; PROTOCOL_S14_GAME.json resources). Usage: s14_game_run.sh "<harness args>" ...
# One transient unit per step: uid cbb-originator, MemoryMax 1400M, swap 0, CPUQuota 100% (one core), Nice 15, IO idle,
# RuntimeMaxSec 34 min, /var/lib/sports-models read-only except this QA root. Start only when no production unit other than
# quotes is active, MemAvailable - 1400M >= 4 GiB, disk free >= 41,339,060,224 B and no production window within 35 min.
Q=/var/lib/sports-models/cbb-originator/qa/s14-20261202
S12G=/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp
R=/opt/sports-models/cbb-originator/releases/0f82c512b682568e71f6d63411d1c81bd3501ec8
V=/opt/sports-models/cbb-originator/venv/bin/python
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
for step in "$@"; do
  until ok_to_start; do sleep 60; done
  echo "$(date -u +%FT%TZ) START $step"
  systemd-run --wait --pipe --quiet --uid=cbb-originator --gid=cbb-originator -p MemoryMax=1400M -p MemorySwapMax=0 -p RuntimeMaxSec=2040 \
    -p CPUQuota=100% -p Nice=15 -p IOSchedulingClass=idle -p WorkingDirectory=$Q \
    -p ReadOnlyPaths=/var/lib/sports-models -p ReadWritePaths=$Q \
    -E PYTHONPATH=$R -E GSP_OUT=$S12G/work -E S12_GSP_SCRIPTS=$S12G -E S14_WORK=$Q/gwork -E S14_RES=$Q/results -E TZ=America/New_York \
    -E OMP_NUM_THREADS=1 -E OPENBLAS_NUM_THREADS=1 -E MKL_NUM_THREADS=1 -E NUMEXPR_NUM_THREADS=1 \
    -E PYTHONDONTWRITEBYTECODE=1 $V -B $Q/scripts/s14_game.py $step 2>&1 | grep -v -i cookie
  rc=${PIPESTATUS[0]}; echo "$(date -u +%FT%TZ) END $step rc=$rc"; [ $rc -eq 0 ] || exit $rc
done
echo ALLDONE
