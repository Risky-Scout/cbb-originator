"""CBB public selection ledger (CBB-PUBLIC-LEDGER-1): a compact, private, append-only record of the model sides the
website actually offered, maintained by every publisher pass (prod.web_publish.main).

Why: the website keeps only the live and the previous version (web_publish.KEEP = 2) and publish_receipts.jsonl keeps
only row counts, so which model side was visible, at which price and from when, could not be reconstructed afterwards.

One line per event, in <ops>/publish/public_selections.jsonl (never in the website directory):
    FIRST_VISIBLE    a contract (slate x game x player x stat | slate x game x market, side, line) appears as a model side
    OFFER_CHANGED    the same contract is shown again with a different market-best or featured book / price
                     ("reappeared": true when it had been NOT_VISIBLE)
    NOT_VISIBLE      a visible contract is absent from a later live state before its cutoff (a reversal, an expired or
                     withdrawn offer, a rollback, or the whole page withdrawn)
    VERSION_RECORDED one per recorded live state, written LAST: the exactly-once commit marker of that state
Every event carries the version, the sha256 of the published cbb_public_v2.json, the ORIGINAL publication time (from the
version's PUBLISHED receipt; "published_at_source" says where it came from) and the time it was recorded, plus every
displayed price / probability read from the immutable published version file (never re-priced).

Recovery: each pass (PUBLISHED, UNCHANGED, ROLLED_BACK, WITHDRAWN) records every retained version newer than the last
recorded one, oldest first, so a ledger failure after a publication is repaired by the next UNCHANGED retry.
Exactly once: a state with a VERSION_RECORDED marker is never recorded again; a partial append (crash, disk full) has no
marker, and its retry skips the event lines that did land. A torn or corrupted line is sealed and skipped on read.
Isolated: web_publish.ledger() catches every failure, so the ledger can never change a publication, its exit code or the
live website.
A small index (public_selections.index.json) caches the fold of the ledger; it is trusted only while its recorded size
equals the ledger's size, otherwise the ledger is re-read in full.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

VERSION = "cbb-public-ledger-1.1.0"
FILE, INDEX, LOCK = "public_selections.jsonl", "public_selections.index.json", "public_selections.lock"
UNAVAILABLE = "UNAVAILABLE"
LATE_SEC = 900                                                # recorded > 15 min after publication -> recorded_late
KEEP_SLATES = 3                                               # the index keeps visibility state for the latest slates


def _h(*parts) -> str:
    return hashlib.sha256("|".join("" if p is None else str(p) for p in parts).encode()).hexdigest()[:20]


def selections(pay: dict) -> list[dict]:
    """The model sides (model_side not null) of one CBB_PUBLIC_PAGES_V2 payload, deterministically ordered."""
    out = []
    slate = pay.get("slate_date")
    for g in pay.get("games") or []:
        for m in g.get("markets") or []:
            if not m.get("model_side"):
                continue
            out.append(_row("GAME", slate, g.get("matchup"), g.get("tip_et"), g.get("cutoff_utc"), None, None,
                            m.get("market"), m))
    games = (pay.get("props") or {}).get("games") or []
    for q in (pay.get("props") or {}).get("quoted") or []:
        m = q.get("market")
        if not m or not m.get("model_side"):
            continue
        gi = q.get("g")
        gl = games[gi] if isinstance(gi, int) and 0 <= gi < len(games) else [None, None, None]
        out.append(_row("PROP", slate, gl[0], gl[1], gl[2], q.get("player"), q.get("team"), q.get("stat"), m))
    return sorted(out, key=lambda r: (r["kind"], str(r["matchup"]), str(r["player"]), str(r["market"]), r["side"],
                                      str(r["line"])))


def _row(kind, slate, matchup, tip_et, cutoff, player, team, market, m) -> dict:
    mb, ft = m.get("market_best") or {}, m.get("featured") or {}
    sel = _h(kind, slate, matchup, player, team, market, m.get("side"), m.get("line"))
    offer = _h(mb.get("book"), mb.get("odds"), ft.get("book"), ft.get("odds"))
    return {"kind": kind, "slate_date": slate, "matchup": matchup, "tip_et": tip_et, "cutoff_utc": cutoff,
            "player": player, "team": team, "market": market, "model_side": m.get("model_side"), "side": m.get("side"),
            "line": m.get("line"), "model_probability": m.get("model_probability"),
            "push_probability": m.get("push_probability"), "devigged_probability": m.get("devigged_probability"),
            "edge": m.get("edge"), "ev": m.get("ev"), "market_best_book": mb.get("book"),
            "market_best_odds": mb.get("odds"), "market_best_exp": mb.get("exp"), "featured_book": ft.get("book"),
            "featured_odds": ft.get("odds"), "featured_valid_until": ft.get("valid_until"),
            "featured_status": m.get("featured_status"), "selection_key": sel, "offer_key": offer}


_NV_COLS = ("kind", "slate_date", "matchup", "tip_et", "cutoff_utc", "player", "team", "market", "model_side", "side",
            "line", "selection_key")


# ============================================================================ fold
def empty() -> dict:
    return {"recorded": [], "last": None, "last_live": None, "visible": {}, "partial": [], "skipped_lines": 0}


def apply(st: dict, e: dict) -> None:
    """Fold one ledger line into the state (visibility per selection_key, recorded states, partial-write keys)."""
    ev = e.get("event")
    if ev in ("FIRST_VISIBLE", "OFFER_CHANGED"):
        st["visible"][e["selection_key"]] = {"on": True, "offer_key": e.get("offer_key"),
                                             **{c: e.get(c) for c in _NV_COLS}}
        st["partial"].append([ev, e["selection_key"], e.get("offer_key"), e["state_key"]])
    elif ev == "NOT_VISIBLE":
        v = st["visible"].get(e["selection_key"])
        st["visible"][e["selection_key"]] = {**(v or {c: e.get(c) for c in _NV_COLS}), "on": False}
        st["partial"].append([ev, e["selection_key"], e.get("offer_key"), e["state_key"]])
    elif ev == "VERSION_RECORDED":
        st["recorded"].append(e["state_key"])
        st["last_live"] = e["live_version"]
        if e.get("kind_of_state") == "PUBLISHED_VERSION":
            st["last"] = e["live_version"]
        st["partial"] = []                                     # every line before the marker is committed
        slates = sorted({v.get("slate_date") or "" for v in st["visible"].values()})[-KEEP_SLATES:]
        st["visible"] = {k: v for k, v in st["visible"].items() if (v.get("slate_date") or "") in slates}
        st["recorded"] = st["recorded"][-500:]


def read(path: Path) -> list[dict]:
    """All complete events (a torn or corrupted line is skipped)."""
    return _scan(path)[0]


def _scan(path: Path) -> tuple[list[dict], int]:
    if not path.exists():
        return [], 0
    out, bad = [], 0
    with open(path, "rb") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                bad += 1
    return out, bad


def _load(path: Path, idx: Path) -> dict:
    size = path.stat().st_size if path.exists() else 0
    try:
        st = json.loads(idx.read_text())
        if st.get("ledger_version") == VERSION and st.get("size") == size:
            return st
    except (OSError, ValueError):
        pass
    st = empty()
    evs, bad = _scan(path)
    for e in evs:
        if "state_key" in e:
            apply(st, e)
    st["skipped_lines"] = bad
    return st


def _save(idx: Path, st: dict, size: int) -> None:
    tmp = idx.with_suffix(".tmp")
    tmp.write_text(json.dumps({**st, "ledger_version": VERSION, "size": size}, sort_keys=True, default=str))
    os.replace(tmp, idx)


# ============================================================================ events
def _t(s: str) -> datetime:
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def events(st: dict, pay: dict | None, state_key: str, live_version: str, bundle_sha256: str | None,
           published_at: str, recorded_at: str, source: str, kind_of_state: str) -> list[dict]:
    """New lines for one live state given the folded ledger (pure). pay None = nothing visible (withdrawn)."""
    if state_key in st["recorded"]:
        return []
    done = {tuple(p) for p in st["partial"]}
    late = (_t(recorded_at) - _t(published_at)).total_seconds() > LATE_SEC
    base = {"ledger_version": VERSION, "state_key": state_key, "version": live_version, "bundle_sha256": bundle_sha256,
            "published_at": published_at, "published_at_source": source, "recorded_at": recorded_at,
            "recorded_late": late}
    now = {r["selection_key"]: r for r in selections(pay)} if pay else {}
    out = []
    for k, r in now.items():
        s = st["visible"].get(k)
        if s is None:
            out.append({**base, "event": "FIRST_VISIBLE", **r})
        elif not s["on"] or s["offer_key"] != r["offer_key"]:
            out.append({**base, "event": "OFFER_CHANGED", "reappeared": not s["on"], **r})
    for k, s in sorted(st["visible"].items()):
        if s["on"] and k not in now and (s.get("cutoff_utc") or "") > published_at:
            out.append({**base, "event": "NOT_VISIBLE", **{c: s.get(c) for c in _NV_COLS}, "offer_key": None})
    out = [e for e in out if (e["event"], e["selection_key"], e.get("offer_key"), state_key) not in done]
    c: dict = {}
    for e in out:
        c[e["event"]] = c.get(e["event"], 0) + 1
    out.append({**base, "event": "VERSION_RECORDED", "live_version": live_version, "kind_of_state": kind_of_state,
                "n_visible": len(now), "events": c})
    return out


def _published_at(ops_root: Path, version: str, version_dir: Path) -> tuple[str, str]:
    """Original activation time of a version: its PUBLISHED receipt, else the version directory's mtime."""
    r = Path(ops_root) / "publish" / "publish_receipts.jsonl"
    if r.exists():
        with open(r, "rb") as fh:
            for line in fh:
                if version.encode() not in line:
                    continue
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if x.get("status") == "PUBLISHED" and x.get("active_version") == version and x.get("at"):
                    return x["at"], "PUBLISH_RECEIPT"
    return datetime.fromtimestamp(version_dir.stat().st_mtime, timezone.utc).isoformat(), "VERSION_DIR_MTIME"


def _versions(web_root: Path) -> list[str]:
    d = Path(web_root) / "releases"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and p.name.startswith("v")) if d.exists() else []


# ============================================================================ record
def plan(st: dict, rec: dict, web_root: Path, ops_root: Path, now: str) -> list[tuple]:
    """The live states this publisher pass must record: (state_key, live_version, version_dir, published_at, source,
    kind). Retained versions newer than the last recorded one come first, oldest first."""
    states = []
    live, status = rec.get("active_version"), rec.get("status")
    if status in ("PUBLISHED", "UNCHANGED", "ROLLED_BACK") and live:
        for v in _versions(web_root):
            if v in st["recorded"] or (st["last"] is not None and v <= st["last"]) or v > live:
                continue
            vd = Path(web_root) / "releases" / v
            at, src = ((rec["at"], "THIS_PASS") if (v == live and status == "PUBLISHED")
                       else _published_at(ops_root, v, vd))
            states.append((v, v, vd, at, src, "PUBLISHED_VERSION"))
        if not any(s[1] == live for s in states) and live != st["last_live"]:
            at = rec.get("at") or now                         # e.g. a rollback to an already-recorded version
            states.append((f"{live}@{at}", live, Path(web_root) / "releases" / live, at, "THIS_PASS",
                           "LIVE_TRANSITION"))
    elif status == "WITHDRAWN" and st["last_live"] not in (None, UNAVAILABLE):
        at = rec.get("at") or now
        states.append((f"{UNAVAILABLE}@{at}", UNAVAILABLE, None, at, "THIS_PASS", "WITHDRAWN"))
    return states


def record_live(ops_root: Path, web_root: Path, rec: dict, now: str | None = None) -> dict:
    """Bring the ledger up to the publisher pass `rec` (status PUBLISHED / UNCHANGED / ROLLED_BACK / WITHDRAWN)."""
    now = now or datetime.now(timezone.utc).isoformat()
    d = Path(ops_root) / "publish"
    d.mkdir(parents=True, exist_ok=True)
    path, idx = d / FILE, d / INDEX
    with open(d / LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        st = _load(path, idx)
        states = plan(st, rec, web_root, ops_root, now)
        lines, summary = [], {}
        for key, ver, vd, at, src, kind in states:
            pay, sha = None, None
            if vd is not None:
                body = (vd / "cbb_public_v2.json").read_bytes()
                pay, sha = json.loads(body), hashlib.sha256(body).hexdigest()
            for e in events(st, pay, key, ver, sha, at, now, src, kind):
                apply(st, e)
                lines.append(e)
                if e["event"] != "VERSION_RECORDED":
                    summary[e["event"]] = summary.get(e["event"], 0) + 1
        if lines:
            buf = "".join(json.dumps(e, sort_keys=True, default=str) + "\n" for e in lines).encode()
            with open(path, "ab") as fh:
                if fh.tell():
                    with open(path, "rb") as rf:
                        rf.seek(-1, os.SEEK_END)
                        if rf.read(1) != b"\n":
                            buf = b"\n" + buf                   # seal a torn trailing line before appending
                fh.write(buf)
                fh.flush()
                os.fsync(fh.fileno())
        if lines or not idx.exists():
            _save(idx, st, path.stat().st_size if path.exists() else 0)
    return {"status": "RECORDED" if lines else "UP_TO_DATE", "states": [s[0] for s in states], "events": summary,
            "skipped_lines": st.get("skipped_lines", 0)}
