#!/bin/bash
# MRD-GC1 guarded runner (Droplet). Same admission rule as s14f_run.sh: no production unit other than quotes active,
# MemAvailable - 1400M >= 4 GiB, disk >= 38.5 GiB, outside production windows (-35/+25 min). One transient unit per step.
Q=/var/lib/sports-models/cbb-originator/qa/s14-20261202
S12G=/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp
R=/opt/sports-models/cbb-originator/releases/0f82c512b682568e71f6d63411d1c81bd3501ec8
V=/opt/sports-models/cbb-originator/venv/bin/python
WIN="1100 1330 1500 1800 2100 2300"
ok_to_start() {
  systemctl list-units --no-legend --state=activating,active 'cbb-originator-*.service' | grep -v quotes | grep -q . && return 1
  systemctl is-active --quiet run-u-mrd-gc1 && return 1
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
  systemd-run --wait --pipe --quiet --unit=run-u-mrd-gc1 --uid=cbb-originator --gid=cbb-originator -p MemoryMax=1400M -p MemorySwapMax=0 -p RuntimeMaxSec=1800 \
    -p CPUQuota=100% -p Nice=15 -p IOSchedulingClass=idle -p WorkingDirectory=$Q \
    -p ReadOnlyPaths=/var/lib/sports-models -p ReadWritePaths=$Q \
    -E PYTHONPATH=$R -E GSP_OUT=$S12G/work -E S12_GSP_SCRIPTS=$S12G -E S14_WORK=$Q/gwork -E S14_RES=$Q/results -E TZ=America/New_York \
    -E MRD_OUT=$Q/mrd -E OMP_NUM_THREADS=1 -E OPENBLAS_NUM_THREADS=1 -E MKL_NUM_THREADS=1 -E NUMEXPR_NUM_THREADS=1 \
    -E PYTHONDONTWRITEBYTECODE=1 $V -B $Q/scripts/mrd_gc1.py $step 2>&1 | grep -v -i cookie
  rc=${PIPESTATUS[0]}; echo "$(date -u +%FT%TZ) END $step rc=$rc"; [ $rc -eq 0 ] || exit $rc
done
