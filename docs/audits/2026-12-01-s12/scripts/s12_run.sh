#!/bin/bash
# S12 guarded research runner (Droplet). Usage: s12_run.sh "<step args>" ["<step args>" ...]
# Each step = one transient unit (uid cbb-originator, MemoryMax 700M (S12_MEM), at most 2 runners, CPUQuota 100%, Nice 15, IO idle).
# A step starts only if: no cbb-originator production unit is active, MemAvailable - 1400M >= 4 GiB,
# disk free >= 41,339,060,224 B (38.5 GiB), and no production window opens within 35 minutes; each step is killed at 34 min (RuntimeMaxSec), so a
# running challenger can never overlap a production window.
Q=/var/lib/sports-models/cbb-originator/qa/s12-20261201
V=$Q/rvenv/bin/python        # isolated research venv: prod venv lacks scipy; same numpy/pandas/pyarrow pins
WIN="1100 1330 1500 1800 2100 2300"          # UTC starts: morning, 08:30/10:00/13:00/16:00/18:00 ET (EST)
ok_to_start() {
  systemctl list-units --no-legend --state=activating,active 'cbb-originator-*.service' | grep -v quotes | grep -q . && return 1
  local ma=$(awk '/MemAvailable/{print $2*1024}' /proc/meminfo)
  [ $((ma - 1400*1024*1024)) -ge $((4*1024*1024*1024)) ] || return 1   # 2 streams x 700M
  [ $(df -B1 --output=avail / | tail -1) -ge 41339060224 ] || return 1
  local now=$((10#$(date -u +%H)*60 + 10#$(date -u +%M)))
  for w in $WIN; do local s=$((10#${w:0:2}*60 + 10#${w:2:2})); local dt=$(( (s - now + 1440) % 1440 ))
    [ $dt -le 35 ] && return 1          # hard bound below: RuntimeMaxSec 34 min < 35 min margin
    [ $(( (now - s + 1440) % 1440 )) -le 25 ] && return 1          # production window still running
  done; return 0; }
for step in "$@"; do
  until ok_to_start; do sleep 60; done
  echo "$(date -u +%FT%TZ) START $step"
  prog=s12_harness.py; args=$step
  case "$step" in p2\ *) prog=s12_p2.py; args=${step#p2 };; esac
  systemd-run --wait --pipe --quiet --uid=cbb-originator --gid=cbb-originator -p MemoryMax=${S12_MEM:-700M} -p MemorySwapMax=0 -p RuntimeMaxSec=2040 \
    -p CPUQuota=100% -p Nice=15 -p IOSchedulingClass=idle -p WorkingDirectory=$Q \
    -E PYTHONPATH=$Q/scripts:$Q -E OMP_NUM_THREADS=1 -E OPENBLAS_NUM_THREADS=1 -E MKL_NUM_THREADS=1 -E NUMEXPR_NUM_THREADS=1 \
    -E PYTHONDONTWRITEBYTECODE=1 $V -B $Q/scripts/$prog $args 2>&1 | grep -v -i cookie
  rc=${PIPESTATUS[0]}; echo "$(date -u +%FT%TZ) END $step rc=$rc"; [ $rc -eq 0 ] || exit $rc
done
echo ALLDONE
