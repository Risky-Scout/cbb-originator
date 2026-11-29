"""Rollback aid for releases older than S10 (which read increment.duckdb directly): restore every packed state version
(versions/<V>/increment.duckdb.xz) to increment.duckdb, byte-exact against the manifest increment_sha256, then remove the
.xz. Stdlib only. Run as cbb-originator under the CBB writer lock:
    python3 -B -I cbb_state_unpack.py /var/lib/sports-models/cbb-originator/prod/state
"""
import glob, hashlib, json, lzma, os, shutil, sys
root = sys.argv[1]; n = 0
for xz in sorted(glob.glob(os.path.join(root, "versions", "*", "increment.duckdb.xz"))):
    d = os.path.dirname(xz); db = os.path.join(d, "increment.duckdb")
    want = json.load(open(os.path.join(d, "state_manifest.json")))["increment_sha256"]
    if not os.path.exists(db):
        tmp = db + ".unpack.tmp"
        with lzma.open(xz, "rb") as s, open(tmp, "wb") as o:
            shutil.copyfileobj(s, o, 1 << 20); o.flush(); os.fsync(o.fileno())
        h = hashlib.sha256(open(tmp, "rb").read()).hexdigest()
        if h != want:
            os.unlink(tmp); sys.exit(f"MISMATCH {d}: left packed, stopped")
        shutil.copystat(xz, tmp); os.replace(tmp, db)
    elif hashlib.sha256(open(db, "rb").read()).hexdigest() != want:
        sys.exit(f"MISMATCH existing {db}: stopped")
    os.unlink(xz); n += 1
shutil.rmtree(os.path.join(root, ".materialized"), ignore_errors=True)
print(json.dumps({"unpacked": n}))
