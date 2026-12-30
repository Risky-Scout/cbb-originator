"""CBB website publisher (FINAL-READINESS 2026-12-09): the isolated transfer / activation step of the QA-passed public set
into the approved CBB website directory. DORMANT: it writes nothing unless WIZARDOFODDS_PUBLICATION=enabled (production
keeps it `disabled`, and cbb-originator-run refuses any other value), and no unit or timer runs it until activation is
authorized (PUBLICATION_MANIFEST_FOR_MIRO.md sections 2 and 5).

Source  <exports>/<ET day>/public -> public.v<stamp>-<hash>/  (exports.activate_public: only a set whose row-for-row
        QA passed is ever linked there)
Target  /var/www/sportsodds/tools/odds-scanner/predictions/cbb/
          releases/v<stamp>-<hash>/{index.html, cbb_public_v1.json}   complete, immutable versions
          releases/unavailable/index.html                             kill-switch page (no data)
          current -> releases/<version>                                ONE atomic rename activates a version
          index.html -> current/index.html, cbb_public_v1.json -> current/cbb_public_v1.json   (stable entry links)

Fail closed (nothing is activated, the live version stays): publication not enabled; target missing, a symlink, not
owned by this user or group/world-writable; no QA-activated source set; QA receipt not PASS; payload fails the frozen
contract (public_contract.validate) or is not today's slate; source older than STALE_SOURCE_SEC while a pregame row
exists; a file outside the allow-list or over MAX_FILE_BYTES. Rows at or past their legal cutoff (tip - 1 h, when prices
freeze) are removed before publication, so a frozen sportsbook price is never shown as current; every published row is
verified to be an unchanged row of the QA-passed set. If the live version is older than WITHDRAW_SEC while its slate
still has pregame rows, the kill switch replaces it. Versions kept: live + previous (rollback); older ones are removed.
Private model databases, PMFs, workbooks, receipts and research never enter the target (allow-list of five files).

P0 2026-12-11: the set also carries the CBB_PUBLIC_PAGES_V2 pages (games.html, props.html, cbb_public_v2.json;
prod.public_pages). They are validated, made pregame (a game at or past its cutoff keeps its projections and loses
every price) and verified record-for-record against the QA-passed source like V1; a set missing any of the five files
is refused, so a mixed V1 / V2 publication cannot happen."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pandas as pd

from cbb_platform.prod import config as PC, offer_select as OSEL, public_contract as PUB, public_pages as PG

TZ = "America/New_York"
FLAG = "WIZARDOFODDS_PUBLICATION"
MODE_ENV = "CBB_PUBLICATION_MODE"       # PROJECTION_ONLY (default) | FULL (needs confirmed sportsbook redistribution)
V1_WITHHELD = {"available": False, "mode": PG.PROJECTION_ONLY,
               "reason": "sportsbook prices are not published; see games.html and props.html for model projections"}
WEB_ROOT = Path("/var/www/sportsodds/tools/odds-scanner/predictions/cbb")
EXPORT_ROOT = Path(os.environ.get("CBB_EXPORT_ROOT") or (PC.PROD_ROOT / "exports"))
RECEIPTS = "publish_receipts.jsonl"                      # in the CBB ops tree, never in the website directory
FILES = ("index.html", "cbb_public_v1.json") + PG.FILES   # the complete public set (qa_receipt.json stays private)
MAX_FILE_BYTES = 5 * 1024 * 1024
STALE_SOURCE_SEC = 30 * 60
WITHDRAW_SEC = 3 * 3600
KEEP = 2                                                  # live + previous
UNAVAILABLE = "unavailable"
UNAVAILABLE_HTML = ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
                    "content='width=device-width,initial-scale=1'><title>CBB Model Board</title></head><body>"
                    "<p>CBB model predictions are temporarily unavailable.</p></body></html>")


class PublishRefused(RuntimeError):
    pass


def enabled() -> bool:
    return os.environ.get(FLAG, "disabled") == "enabled"


def publication_mode() -> str:
    """PROJECTION_ONLY unless FULL is requested AND the sportsbook registry records confirmed public redistribution of
    sportsbook prices and names (otherwise FULL is refused: nothing is published)."""
    m = (os.environ.get(MODE_ENV) or PG.PROJECTION_ONLY).strip().upper()
    if m == PG.PROJECTION_ONLY:
        return m
    if m != PG.FULL:
        raise PublishRefused(f"UNKNOWN_PUBLICATION_MODE {m}")
    if not redistribution_confirmed():
        raise PublishRefused("FULL_MODE_REDISTRIBUTION_NOT_CONFIRMED")
    return m


def redistribution_confirmed() -> bool:
    return (OSEL.registry().get("disclosures") or {}).get("redistribution_status") == "CONFIRMED"


def _utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _et_day(now) -> str:
    return str(_utc(now).tz_convert(TZ).date())


def check_target(web_root: Path) -> None:
    """The approved directory, created by the site owner for this service user: exists, real directory, ours, and not
    writable by group or others (nginx reads through world-read only)."""
    if web_root.is_symlink() or not web_root.is_dir():
        raise PublishRefused(f"TARGET_NOT_A_DIRECTORY {web_root}")
    st = web_root.stat()
    if st.st_uid != os.geteuid():
        raise PublishRefused(f"TARGET_NOT_OWNED_BY_PUBLISHER uid={st.st_uid}")
    if st.st_mode & 0o022:
        raise PublishRefused(f"TARGET_GROUP_OR_WORLD_WRITABLE mode={oct(st.st_mode & 0o777)}")


def _cutoff(tip_et) -> pd.Timestamp | None:
    try:
        t = pd.Timestamp(tip_et)
    except (TypeError, ValueError):
        return None
    if pd.isna(t):
        return None
    t = t.tz_localize(TZ) if t.tzinfo is None else t
    return t.tz_convert("UTC") - pd.Timedelta(hours=PC.CUTOFF_OFFSET_HOURS)


def pregame(pay: dict, now) -> dict:
    """The payload restricted to rows strictly before their legal cutoff (an unknown tip is not provably pregame)."""
    now = _utc(now)
    keep = lambda r: (c := _cutoff(r.get("tip_et"))) is not None and now < c          # noqa: E731
    return {**pay, "tabs": {t: [r for r in rows if keep(r)] for t, rows in pay["tabs"].items()}}


def contract_order(pay: dict) -> dict:
    """The export stores the payload with sorted keys; restore the frozen field order of every row whose key set is
    exactly the contract's (any other row is left as is, so validate() rejects it)."""
    out = dict(pay)
    tabs = pay.get("tabs")
    if isinstance(tabs, dict):
        out["tabs"] = {t: [{k: r[k] for k in f} if isinstance(r, dict) and set(r) == set(f) else r
                           for r in tabs.get(t) or []] for t, f in zip(PUB.TABS, (PUB.GAME_FIELDS, PUB.PROP_FIELDS))}
        out["tabs"].update({t: v for t, v in tabs.items() if t not in PUB.TABS})
    return out


def load_source(export_root: Path, day: str) -> tuple[Path, dict, dict]:
    """(version dir, payload, QA receipt) of today's QA-activated public set, or PublishRefused. The V2 pages payload
    is returned under payload["_pages_v2"] (removed before anything is written)."""
    link = Path(export_root) / day / "public"
    if not link.is_symlink():
        raise PublishRefused(f"NO_QA_ACTIVATED_SET {link}")
    src = link.parent / os.readlink(link)
    if src.parent != link.parent or not src.name.startswith("public.v") or not src.is_dir():
        raise PublishRefused(f"SOURCE_LINK_INVALID {os.readlink(link)}")
    missing = [f for f in FILES if not (src / f).is_file()]
    if missing:
        raise PublishRefused(f"SOURCE_SET_INCOMPLETE {missing}")
    try:
        qa = json.loads((src / "qa_receipt.json").read_text())
        pay = json.loads((src / "cbb_public_v1.json").read_text())
        pay2 = json.loads((src / PG.DATA_FILE).read_text())
    except (OSError, ValueError) as e:
        raise PublishRefused(f"SOURCE_UNREADABLE {type(e).__name__}") from e
    if qa.get("WIZARDOFODDS_ROW_QA") != "PASS":
        raise PublishRefused("SOURCE_QA_NOT_PASS")
    try:
        pay = contract_order(pay)
        PUB.validate(pay)
    except (ValueError, KeyError, TypeError) as e:
        raise PublishRefused(f"CONTRACT_INVALID {str(e)[:200]}") from e
    if pay.get("slate_date") != day:
        raise PublishRefused(f"NOT_TODAYS_SLATE {pay.get('slate_date')} != {day}")
    if qa.get("generated_at") != pay.get("generated_at"):
        raise PublishRefused("QA_RECEIPT_IS_FOR_ANOTHER_BUILD")
    if (qa.get("pages_v2") or {}).get("PAGES_ROW_QA") != "PASS":
        raise PublishRefused("SOURCE_PAGES_QA_NOT_PASS")
    try:
        PG.validate(pay2)
    except (ValueError, KeyError, TypeError) as e:
        raise PublishRefused(f"PAGES_CONTRACT_INVALID {str(e)[:200]}") from e
    if pay2.get("slate_date") != day or pay2.get("generated_at") != pay.get("generated_at"):
        raise PublishRefused("PAGES_PAYLOAD_IS_FOR_ANOTHER_BUILD")
    return src, {**pay, "_pages_v2": pay2}, qa


def build_files(pay: dict, now) -> tuple[dict, dict]:
    """(files to publish, counts). Removes rows past their cutoff, re-validates and verifies the subset property."""
    pay = dict(pay)
    src2 = pay.pop("_pages_v2", None)
    if src2 is None:
        raise PublishRefused("PAGES_V2_MISSING")
    pub2 = PG.pregame(src2, now)
    try:
        PG.verify_published(src2, pub2)
        PG.validate(pub2)
    except (ValueError, KeyError, TypeError) as e:
        raise PublishRefused(f"PAGES_PUBLISHED_ROW_NOT_IN_QA_SET {str(e)[:200]}") from e
    if publication_mode() == PG.PROJECTION_ONLY:
        po = PG.projection_only(pub2)
        try:
            PG.validate(po)
        except (ValueError, KeyError, TypeError) as e:
            raise PublishRefused(f"PROJECTION_ONLY_INVALID {str(e)[:200]}") from e
        files = {"cbb_public_v1.json": json.dumps(V1_WITHHELD, sort_keys=True), "index.html": PG.render_index(po),
                 **PG.files(po)}
        return _sized(files), {"pages_v2": {"published": PG.open_games(po), "removed_past_cutoff": 0,
                                            "mode": PG.PROJECTION_ONLY}}
    pub = pregame(pay, now)
    for t, rows in pub["tabs"].items():
        src = [json.dumps(r, sort_keys=True, default=str) for r in pay["tabs"][t]]
        if any(json.dumps(r, sort_keys=True, default=str) not in src for r in rows):
            raise PublishRefused("PUBLISHED_ROW_NOT_IN_QA_SET")
    PUB.validate(pub)
    # The directory root is a links-only landing page (2026-12-30 website acceptance D3): the static V1 board had no
    # price expiry, raw book keys and no disclosures. cbb_public_v1.json is still published and QA-checked.
    files = {"cbb_public_v1.json": json.dumps(pub, sort_keys=True, default=str), "index.html": PG.render_index(pub2),
             **PG.files(pub2)}
    _sized(files)
    counts = {t: {"published": len(pub["tabs"][t]), "removed_past_cutoff": len(pay["tabs"][t]) - len(pub["tabs"][t])}
              for t in pay["tabs"]}
    counts["pages_v2"] = {"published": PG.open_rows(pub2), "removed_past_cutoff": PG.open_rows(src2) - PG.open_rows(pub2)}
    return files, counts


def _sized(files: dict) -> dict:
    assert tuple(sorted(files)) == tuple(sorted(FILES))
    for name, text in files.items():
        if len(text.encode()) > MAX_FILE_BYTES:
            raise PublishRefused(f"FILE_TOO_LARGE {name}")
    return files


def _swap(web_root: Path, name: str, target: str) -> None:
    tl = web_root / f".{name}.tmp"
    if tl.is_symlink() or tl.exists():
        tl.unlink()
    os.symlink(target, tl)
    os.replace(tl, web_root / name)                         # atomic


def _entry_links(web_root: Path) -> None:
    for f in FILES:
        p = web_root / f
        if not (p.is_symlink() and os.readlink(p) == f"current/{f}"):
            _swap(web_root, f, f"current/{f}")


def _write_version(web_root: Path, name: str, files: dict) -> Path:
    rel = web_root / "releases"
    rel.mkdir(mode=0o755, exist_ok=True)
    ver = rel / name
    if ver.is_dir():
        return ver
    tmp = rel / f".{name}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(mode=0o755)
    for f, text in files.items():
        with open(tmp / f, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp / f, 0o644)
    os.replace(tmp, ver)
    return ver


def _live(web_root: Path) -> str | None:
    c = web_root / "current"
    return Path(os.readlink(c)).name if c.is_symlink() else None


def _versions(web_root: Path) -> list[str]:
    rel = web_root / "releases"
    return sorted(p.name for p in rel.glob("v*") if p.is_dir()) if rel.is_dir() else []


def _activate(web_root: Path, name: str) -> str | None:
    prev = _live(web_root)
    _swap(web_root, "current", f"releases/{name}")
    _entry_links(web_root)
    keep = {name, *([prev] if prev else [])}
    for old in _versions(web_root)[:-KEEP]:
        if old not in keep:
            shutil.rmtree(web_root / "releases" / old)
    return prev


def withdraw(web_root: Path = WEB_ROOT) -> dict:
    """Kill switch: the live page becomes the no-data 'temporarily unavailable' page (versions are kept)."""
    check_target(web_root)
    off = json.dumps({"available": False})
    files = {f: (UNAVAILABLE_HTML if f.endswith(".html") else off) for f in FILES}
    ver = web_root / "releases" / UNAVAILABLE
    if ver.is_dir() and sorted(p.name for p in ver.iterdir()) != sorted(FILES):     # written by an older file set
        shutil.rmtree(ver)
    _write_version(web_root, UNAVAILABLE, files)
    prev = _live(web_root)
    _swap(web_root, "current", f"releases/{UNAVAILABLE}")
    _entry_links(web_root)
    return {"status": "WITHDRAWN", "previous_version": prev}


def rollback(web_root: Path = WEB_ROOT) -> dict:
    """Make the previous data version live again (one atomic rename)."""
    check_target(web_root)
    cur = _live(web_root)
    prev = [v for v in _versions(web_root) if v != cur]
    if not prev:
        return {"status": "NO_PREVIOUS_VERSION", "active_version": cur}
    _swap(web_root, "current", f"releases/{prev[-1]}")
    _entry_links(web_root)
    return {"status": "ROLLED_BACK", "active_version": prev[-1], "from_version": cur}


def _live_is_overdue(web_root: Path, now) -> bool:
    cur = _live(web_root)
    if not cur or cur == UNAVAILABLE:
        return False
    try:
        pay = json.loads((web_root / "releases" / cur / "cbb_public_v1.json").read_text())
        if "tabs" not in pay:                                   # projection-only version: its pages payload decides
            pay = json.loads((web_root / "releases" / cur / PG.DATA_FILE).read_text())
            has_pregame = any(g.get("cutoff_utc") and _utc(now) < _utc(g["cutoff_utc"]) for g in pay["games"])
        else:
            has_pregame = any(pregame(pay, now)["tabs"].values())
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return has_pregame and (_utc(now) - _utc(pay["generated_at"])).total_seconds() > WITHDRAW_SEC


def publish(now=None, *, export_root: Path = EXPORT_ROOT, web_root: Path = WEB_ROOT) -> dict:
    """One publication pass. Returns its receipt; never raises for a refused publication (the live version stays)."""
    now = _utc(now if now is not None else pd.Timestamp.now(tz="UTC"))
    rec = {"at": now.isoformat(), "web_root": str(web_root)}
    if not enabled():
        return {**rec, "status": "DISABLED"}                   # nothing read, nothing written
    try:
        check_target(web_root)
        day = _et_day(now)
        src, pay, qa = load_source(export_root, day)
        files, counts = build_files(pay, now)
        rec.update(source=src.name, slate_date=day, generated_at=pay["generated_at"], rows=counts)
        if not any(c["published"] for c in counts.values()):
            raise PublishRefused("NO_PREGAME_ROWS")
        age = (now - _utc(pay["generated_at"])).total_seconds()
        if age > STALE_SOURCE_SEC:
            raise PublishRefused(f"SOURCE_STALE age={age:.0f}s > {STALE_SOURCE_SEC}s")
        body = hashlib.sha256("".join(files[k] for k in sorted(files)).encode()).hexdigest()[:12]
        name = f"v{_utc(pay['generated_at']).strftime('%Y%m%dT%H%M%SZ')}-{body}"
        if _live(web_root) == name:
            return {**rec, "status": "UNCHANGED", "active_version": name}
        _write_version(web_root, name, files)
        prev = _activate(web_root, name)
        return {**rec, "status": "PUBLISHED", "active_version": name, "previous_version": prev}
    except PublishRefused as e:
        out = {**rec, "status": "REFUSED", "reason": str(e)}
        try:
            if _live_is_overdue(web_root, now):
                out["withdrawal"] = withdraw(web_root)
        except PublishRefused as w:
            out["withdrawal"] = {"status": "REFUSED", "reason": str(w)}
        return out


LEDGER_STATUSES = ("PUBLISHED", "UNCHANGED", "ROLLED_BACK", "WITHDRAWN")


def ledger(rec: dict, ops_root: Path, web_root: Path | None = None) -> dict:
    """Private public-selection ledger (prod.public_ledger) after a publisher pass. Runs on UNCHANGED too, so a ledger
    failure after a publication is repaired by the next retry. Isolated: any failure is reported in the receipt and
    never changes the publication, its exit code or the live version."""
    try:
        from cbb_platform.prod import public_ledger as PL
        web_root = Path(web_root or rec.get("web_root") or WEB_ROOT)    # the publisher's own target
        if rec.get("status") == "REFUSED" and (rec.get("withdrawal") or {}).get("status") == "WITHDRAWN":
            rec = {"status": "WITHDRAWN", "at": rec.get("at")}       # the overdue page was withdrawn by this pass
        return PL.record_live(ops_root, web_root, rec)
    except Exception as e:                                        # noqa: BLE001 -- analytics never block publication
        return {"status": "ERROR", "error": f"{type(e).__name__}: {str(e)[:200]}"}


def _receipt(rec: dict, ops_root: Path) -> None:
    d = Path(ops_root) / "publish"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / RECEIPTS, "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -B -m cbb_platform.prod.web_publish")
    ap.add_argument("cmd", choices=("publish", "rollback", "withdraw"))
    a = ap.parse_args(argv)
    if a.cmd != "publish" and not enabled():
        rec = {"status": "DISABLED", "cmd": a.cmd}
    else:
        try:
            rec = {"publish": publish, "rollback": rollback, "withdraw": withdraw}[a.cmd]()
        except PublishRefused as e:
            rec = {"status": "REFUSED", "reason": str(e)}
        rec["cmd"] = a.cmd
    if rec["status"] in LEDGER_STATUSES or (rec.get("withdrawal") or {}).get("status") == "WITHDRAWN":
        rec["public_ledger"] = ledger(rec, PC.OPS_ROOT)
    # state changes and refusals only; an UNCHANGED pass is receipted only when the ledger recovered or failed
    if rec["status"] not in ("DISABLED", "UNCHANGED") or \
            (rec.get("public_ledger") or {}).get("status") in ("RECORDED", "ERROR"):
        _receipt(rec, PC.OPS_ROOT)
    print(json.dumps(rec, sort_keys=True, default=str))
    return 0 if rec["status"] in ("DISABLED", "PUBLISHED", "UNCHANGED", "ROLLED_BACK", "WITHDRAWN") else 1


if __name__ == "__main__":
    sys.exit(main())
