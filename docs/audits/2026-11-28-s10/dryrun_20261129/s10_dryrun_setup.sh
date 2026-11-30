#!/bin/bash
# S10 dry run sandbox: a point-in-time copy of CBB prod state for replaying the 2026-11-29 morning chain on 25b3a72.
# Live state is never written: copies (state versions hard-linked, mounted read-only for the dry-run units).
set -euo pipefail
B=/var/lib/sports-models/cbb-originator; Q=$B/qa/s10-dryrun-20261129
test ! -e "$Q"
install -d -o cbb-originator -g cbb-originator -m 2750 "$Q" "$Q/prod" "$Q/prod/state" "$Q/prod/runs" "$Q/tmp" "$Q/tmp/duckdb" "$Q/locks" "$Q/out"
export B Q
flock -w 1800 "$B/locks/cbb-originator.writer.lock" bash -c '
  set -euo pipefail
  cd "$B/prod"
  for x in * .[!.]*; do [ -e "$x" ] || continue; case "$x" in state|runs) ;; *) cp -a "$x" "$Q/prod/" ;; esac; done
  for x in state/*; do [ "$x" = state/versions ] || cp -a "$x" "$Q/prod/state/"; done
  cp -al state/versions "$Q/prod/state/versions"
  for r in runs/*; do [ "$(du -sm "$r" | cut -f1)" -lt 50 ] && cp -a "$r" "$Q/prod/runs/"; done
  cp -a "$B/walkforward" "$Q/walkforward"
  cp -a "$B/exports" "$Q/exports"
  sha256sum "$B/prod/state/CURRENT.json" "$B/walkforward/cbb-originator/active/ACTIVE_MODEL.json" > "$Q/out/prod_pointers_at_copy.sha256"
'
# rewind the sandbox to the 2026-11-29 morning just after PREP (prod PREP PASS 11:13:25Z)
W=$Q/walkforward/cbb-originator
rm -rf "$W/models/2026-11-29" "$Q/prod/ops/forecasts/2026-11-29" "$Q/exports/2026-11-29"
head -n -1 "$W/manifests/promotion_log.jsonl" > "$W/manifests/promotion_log.jsonl.new"
grep -q '"cbb-jm1-2026-27-20261129"' "$W/manifests/promotion_log.jsonl.new" && { echo "unexpected 11-29 promote left"; exit 1; }
mv "$W/manifests/promotion_log.jsonl.new" "$W/manifests/promotion_log.jsonl"
grep -v '"ACTIVE_MODEL_VERSION": "cbb-jm1-2026-27-20261129"' "$W/manifests/runs.jsonl" > "$W/manifests/runs.jsonl.new" || true
mv "$W/manifests/runs.jsonl.new" "$W/manifests/runs.jsonl"
rm -f "$W/manifests/freshness/2026-11-29.json"
python3 -B -I - "$W" <<'EOF'
import json, sys
W = sys.argv[1]
rec = [json.loads(l) for l in open(f"{W}/manifests/promotion_log.jsonl") if l.strip()]
last = [r for r in rec if r.get("event") == "PROMOTE"][-1]
assert last["ACTIVE_MODEL_VERSION"] == "cbb-jm1-2026-27-20261128", last
json.dump({k: last.get(k) for k in ("ACTIVE_MODEL_VERSION", "PREVIOUS_ACTIVE_MODEL_VERSION", "PRODUCTION_MANIFEST_HASH",
           "promoted_at", "reason", "run_id")}, open(f"{W}/active/ACTIVE_MODEL.json", "w"), indent=1)
prev = [r for r in rec if r.get("event") == "PROMOTE" and r["ACTIVE_MODEL_VERSION"] == last["PREVIOUS_ACTIVE_MODEL_VERSION"]][-1]
json.dump({"PRODUCTION_MANIFEST_HASH": prev["PRODUCTION_MANIFEST_HASH"], "ROLLBACK_MODEL_VERSION": prev["ACTIVE_MODEL_VERSION"],
           "set_at": last["promoted_at"]}, open(f"{W}/rollback/ROLLBACK_MODEL.json", "w"), indent=1)
EOF
python3 -B -I - "$Q/prod/ops/forecasts/index.jsonl" <<'EOF2'
import json, os, sys
f = sys.argv[1]; ls = [l for l in open(f) if l.strip()]
keep = [l for l in ls if json.loads(l).get("slate_date") != "2026-11-29"]
open(f + ".new", "w").writelines(keep); os.replace(f + ".new", f); print("index kept", len(keep), "of", len(ls))
EOF2
find "$Q" -path "$Q/prod/state/versions" -prune -o ! -user cbb-originator -exec chown -h cbb-originator:cbb-originator {} +
du -sh "$Q" | cut -f1
echo SETUP_OK
