#!/bin/bash
# S11 dry run sandbox: point-in-time copy of CBB prod state, rewound to 2026-11-30 just after WALK_FORWARD (prod PASS
# 12:20:11Z), for replaying INITIAL_FORECAST / EXPORTS / HEALTH + one later RotoWire window on the staged candidate.
# Live state is never written (state versions hard-linked, mounted read-only for the dry-run unit).
set -euo pipefail
B=/var/lib/sports-models/cbb-originator; Q=$B/qa/s11-dryrun-20261130
test ! -e "$Q"
AV=$(df -B1 --output=avail / | tail -1); [ "$AV" -gt $((44 * 1024 ** 3)) ] || { echo "DISK_ADMISSION_FAIL $AV"; exit 1; }
install -d -o cbb-originator -g cbb-originator -m 2750 "$Q" "$Q/prod" "$Q/prod/state" "$Q/prod/runs" "$Q/tmp" "$Q/tmp/duckdb" "$Q/locks" "$Q/out" "$Q/bin"
export B Q
flock -w 1800 "$B/locks/cbb-originator.writer.lock" bash -c '
  set -euo pipefail
  cd "$B/prod"
  for x in * .[!.]*; do [ -e "$x" ] || continue; case "$x" in state|runs) ;; *) cp -a "$x" "$Q/prod/" ;; esac; done
  for x in state/*; do [ "$x" = state/versions ] || cp -a "$x" "$Q/prod/state/"; done
  cp -al state/versions "$Q/prod/state/versions"
  cp -a "$B/walkforward" "$Q/walkforward"
  cp -a "$B/exports" "$Q/exports"
  cp -a "$B/history" "$Q/history" 2>/dev/null || true
  sha256sum "$B/prod/state/CURRENT.json" "$B/walkforward/cbb-originator/active/ACTIVE_MODEL.json" > "$Q/out/prod_pointers_at_copy.sha256"
'
rm -rf "$Q/prod/ops/forecasts/2026-11-30" "$Q/exports/2026-11-30"
# pin the sandbox to the state version the live 2026-11-30 morning consumed (FEATURE_WARMUP STATE_VERSION)
SV=S20261130T063142Z-8a68eadd9717; test -f "$Q/prod/state/versions/$SV/state_manifest.json"
printf '{"state_version": "%s", "promoted_at": "2026-11-30T06:31:42+00:00", "last_successful_sync": "2026-11-30T06:30:21.874886+00:00", "pinned_by": "s11_dryrun_setup"}\n' "$SV" > "$Q/prod/state/CURRENT.json"
python3 -B -I - "$Q/prod/ops/forecasts/index.jsonl" <<'EOF2'
import json, os, sys
f = sys.argv[1]; ls = [l for l in open(f) if l.strip()]
keep = [l for l in ls if json.loads(l).get("slate_date") != "2026-11-30"]
open(f + ".new", "w").writelines(keep); os.replace(f + ".new", f); print("index kept", len(keep), "of", len(ls))
EOF2
find "$Q" -path "$Q/prod/state/versions" -prune -o ! -user cbb-originator -exec chown -h cbb-originator:cbb-originator {} +
du -sh "$Q" | cut -f1
echo SETUP_OK
