#!/bin/bash
# root: launch the sandboxed 2026-11-30 replay of the S11 candidate as one transient unit (live CBB state read-only)
set -euo pipefail
S=${1:?candidate sha}; T=/opt/sports-models/cbb-originator/releases/$S.tmp
B=/var/lib/sports-models/cbb-originator; Q=$B/qa/s11-dryrun-20261130
test -d "$T" && test -f "$Q/bin/s11_dryrun_stage.py"
AV=$(free -b | awk '/Mem:/{print $7}'); [ "$AV" -gt $((4 * 1024 ** 3)) ] || { echo "MEM_ADMISSION_FAIL $AV"; exit 1; }
systemd-run --unit=cbb-s11-dryrun --collect --uid=cbb-originator --gid=cbb-originator \
  -p EnvironmentFile=/etc/sports-models/cbb-originator.env $(cat /root/cbb-unit-env.args) \
  -E CBB_APP_ROOT=$T -E CBB_CODE_COMMIT=$S -E PYTHONPATH=$T \
  -E CBB_PROD_ROOT=$Q/prod -E CBB_WF_ROOT=$Q/walkforward -E CBB_EXPORT_ROOT=$Q/exports -E CBB_LOCK_DIR=$Q/locks \
  -E CBB_WRITER_LOCK=$Q/locks/cbb-originator.writer.lock -E TMPDIR=$Q/tmp -E CBB_DUCKDB_TEMP_DIR=$Q/tmp/duckdb \
  -E CBB_HEAVY_LOCK=$Q/locks/heavy.lock -E SKIP_MORNING=${2:-0} \
  -E CBB_DUCKDB_MEMORY_LIMIT=2000MB -E CBB_DUCKDB_HISTORY_MEMORY_LIMIT=700MB \
  -E MALLOC_MMAP_THRESHOLD_=131072 -E MALLOC_TRIM_THRESHOLD_=131072 -E MALLOC_ARENA_MAX=2 \
  -E WIZARDOFODDS_PUBLICATION=disabled -E AUTOMATIC_WAGERING=disabled -E REAL_MONEY_ACTIONABILITY=disabled \
  -p UMask=0027 -p MemoryHigh=2800M -p MemoryMax=3200M -p CPUWeight=50 -p IOWeight=50 -p RuntimeMaxSec=7200 \
  -p PrivateNetwork=yes -p ProtectSystem=strict -p ProtectHome=yes \
  -p ReadWritePaths="$Q" -p ReadOnlyPaths=$Q/prod/state/versions \
  -p StandardOutput=file:$Q/out/chain.log -p StandardError=file:$Q/out/chain.log \
  /bin/bash $Q/bin/s11_dryrun_chain.sh
echo LAUNCHED
