"""CBB public selection ledger (CBB-PUBLIC-LEDGER-1): a compact, private, append-only record of the model sides the
website actually offered, written after each successful FULL publication (prod.web_publish.main).

Why: the website keeps only the live and the previous version (web_publish.KEEP = 2) and publish_receipts.jsonl keeps
only row counts, so which model side was visible, at which price and from when, could not be reconstructed afterwards.

One line per event, in <ops>/publish/public_selections.jsonl (never in the website directory):
    FIRST_VISIBLE   a contract (slate x game x player x stat | slate x game x market, side, line) appears as a model side
    OFFER_CHANGED   the same contract is shown again with a different market-best or featured book / price
    NOT_VISIBLE     a contract that was visible is absent from a later version published before its cutoff (a
                    reversal or an expired / withdrawn offer); it may later reappear (FIRST_VISIBLE is never repeated:
                    the re-appearance is an OFFER_CHANGED event with "reappeared": true)
Each event carries the version, the sha256 of the published cbb_public_v2.json, publication time, cutoff, the offer's
expiry and every displayed price / probability, so settlement can match it to the frozen evaluation and the box score.

Idempotent: an event is keyed by (event, selection_key, offer_key, version); re-running the same version (a retry)
appends nothing. A torn trailing line (crash mid-write) is ignored on read and the events are re-derived next time.
Isolated: record() never raises into publication; the caller records {"status": "ERROR", ...} in the receipt instead.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

VERSION = "cbb-public-ledger-1.0.0"
FILE = "public_selections.jsonl"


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


def read(path: Path) -> list[dict]:
    """All complete events (a torn trailing line is skipped)."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def events(prior: list[dict], pay: dict, version: str, bundle_sha256: str, published_at: str) -> list[dict]:
    """New events for one published version given the prior ledger (pure)."""
    done = {(e["event"], e["selection_key"], e.get("offer_key"), e["version"]) for e in prior}
    if any(v == version for (_, _, _, v) in done):
        return []                                            # this version was already recorded (retry)
    state: dict = {}                                         # selection_key -> (visible, offer_key)
    for e in prior:
        if e["event"] in ("FIRST_VISIBLE", "OFFER_CHANGED"):
            state[e["selection_key"]] = (True, e["offer_key"], e)
        elif e["event"] == "NOT_VISIBLE":
            v = state.get(e["selection_key"])
            state[e["selection_key"]] = (False, v[1] if v else None, e)
    now = {r["selection_key"]: r for r in selections(pay)}
    base = {"ledger_version": VERSION, "version": version, "bundle_sha256": bundle_sha256, "published_at": published_at}
    out = []
    for k, r in now.items():
        s = state.get(k)
        if s is None:
            out.append({**base, "event": "FIRST_VISIBLE", **r})
        elif not s[0] or s[1] != r["offer_key"]:
            out.append({**base, "event": "OFFER_CHANGED", "reappeared": not s[0], **r})
    slate = pay.get("slate_date")
    for k, s in sorted(state.items()):
        e = s[2]
        if s[0] and k not in now and e.get("slate_date") == slate and (e.get("cutoff_utc") or "") > published_at:
            out.append({**base, "event": "NOT_VISIBLE", **{c: e.get(c) for c in (
                "kind", "slate_date", "matchup", "tip_et", "cutoff_utc", "player", "team", "market", "model_side",
                "side", "line", "selection_key")}, "offer_key": None})
    return out


def record(ops_root: Path, version_dir: Path, version: str, published_at: str) -> dict:
    """Append the events of one successful publication; one buffered write + fsync."""
    p = Path(version_dir) / "cbb_public_v2.json"
    body = p.read_bytes()
    pay = json.loads(body)
    d = Path(ops_root) / "publish"
    d.mkdir(parents=True, exist_ok=True)
    path = d / FILE
    new = events(read(path), pay, version, hashlib.sha256(body).hexdigest(), published_at)
    if new:
        buf = "".join(json.dumps(e, sort_keys=True, default=str) + "\n" for e in new)
        with open(path, "a") as fh:
            if fh.tell() and not path.read_bytes().endswith(b"\n"):
                buf = "\n" + buf                              # seal a torn trailing line before appending
            fh.write(buf)
            fh.flush()
            os.fsync(fh.fileno())
    c: dict = {}
    for e in new:
        c[e["event"]] = c.get(e["event"], 0) + 1
    return {"status": "RECORDED", "events": c, "ledger": str(path)}
