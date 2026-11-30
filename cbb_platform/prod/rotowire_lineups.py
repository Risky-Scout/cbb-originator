"""RotoWire college basketball DFS lineup pages (S11, owner amendment 2026-11-30 §3-§7): standard and advanced lineups.

Authenticated structure (2026-11-30, subscriber session, docs/audits/2026-11-30-s11/S11_LEDGER.json):
  standard  https://www.rotowire.com/daily/ncaab/lineups.php[?site=DraftKings|FanDuel][&slateID=N]
            one card per game; per team an ordered list of positional slots (PG/SG/SF/PF/C, li.lineup__player with
            div.lineup__pos, <a title="Full Name" href="/cbasketball/player/<slug>-<id>">, span.lineup__ir status), an
            "Injuries" sublist (same markup), or li.lineup__no "No Data Available".
            RotoWire's own page text: college lineups are NOT Expected / Confirmed -- the tool places the top
            depth-chart player at each position and skips players marked OUT. Every slot occupant is therefore a
            PROJECTED_DEPTH_CHART starter, never a confirmed starter; an occupant may be an automatic promotion.
  advanced  https://www.rotowire.com/daily/ncaab/advanced-lineups.php[?slateID=N]
            per team a table: NAME (asterisk = "Started Last Game."), POS, last-5 GP, GS, Usage%, MPG, PPG, RPG,
            3PA/G, FPTS/G, next-game SAL, FPTS. The current session sees one game; the rest is a subscriber paywall.
Both pages are slate-scoped: never complete Division I coverage. Coverage is reported, never manufactured.

Semantics enforced here (amendment §3/§4): an occupant is a projected (possibly promoted) starter, not confirmed; a
player listed in several slots keeps every eligibility but is one identity; a lineup needs five DISTINCT players or it
is INCOMPLETE; MPG / Usage% / asterisk / FPTS / SAL are provider evidence fields, never a projection, a confirmed
start, a participation probability or a player-value measure. No field here changes P(play) or minutes.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from cbb_platform.prod import ops_store as OS

SITE = "https://www.rotowire.com"
STANDARD_URL = SITE + "/daily/ncaab/lineups.php"
ADVANCED_URL = SITE + "/daily/ncaab/advanced-lineups.php"
DFS_SITES = ("DraftKings", "FanDuel")
LINEUP_PARSER_VERSION = "rotowire-lineups-parser-1.0.0"
OBS_FILE = "lineup_observations.jsonl"
EVIDENCE_ENABLED = True                    # S11 switch: attach lineup evidence columns to model inputs (False = 486dc34)
MAX_LINEUP_GETS = 14                       # per refresh: default page per DFS site + its other slates (+ advanced)
SLOTS = ("PG", "SG", "SF", "PF", "C")
OUT_LIKE_IR = ("OUT", "OFS", "SUSP", "SUSPENDED", "IR", "OUT FOR SEASON")
COMPLETE, INCOMPLETE, NO_DATA = "COMPLETE", "INCOMPLETE", "NO_DATA"
ROLE_PROJECTED = "PROJECTED_DEPTH_CHART"
_PID = re.compile(r"/cbasketball/player/([a-z0-9][a-z0-9\-]*?)-(\d+)/?(?:[?#].*)?$", re.I)
_SLATE = re.compile(r"slateID=(\d+)")


def _web():
    from cbb_platform.prod import rotowire_web_acquire as W      # lazy: avoid an import cycle
    return W


def _clean(s):
    if s is None:
        return None
    s = re.sub(r"\s+", " ", str(s).replace("\xa0", " ")).strip()
    return s or None


def player_ref(a) -> dict:
    """Identity fields of a player <a>: numeric provider ID from the href, the full name from the title attribute,
    else from the URL slug -- never the concatenated link text (e.g. 'LeeL. Dort' from nested name spans)."""
    href = (a.attrs.get("href") or "") if a is not None else ""
    m = _PID.search(href)
    title = _clean(a.attrs.get("title")) if a is not None else None
    slug_name = " ".join(w.capitalize() for w in m.group(1).split("-")) if m else None
    return {"rotowire_player_id": m.group(2) if m else None, "player_name": title or slug_name,
            "display_text": _clean(a.text()) if a is not None else None, "name_source": "TITLE" if title else "SLUG"}


def parse_slates(html: str) -> list[dict]:
    """The slate selector: [{slate_id, selected, label, games, date, time}] (one DFS site per page)."""
    W = _web()
    out = []
    for a in W.parse_html(html).iter():
        if a.tag != "a" or "dfs-slate" not in a.classes:
            continue
        m = _SLATE.search(a.attrs.get("href") or "")
        if not m:
            continue
        name = a.find("dfs-slate-name")
        desc = a.find("dfs-slate-desc")
        spans = [_clean(s.text()) for s in (name.iter() if name is not None else []) if s.tag == "span"]
        dsp = [_clean(s.text()) for s in (desc.iter() if desc is not None else []) if s.tag == "span"]
        g = next((int(x.split()[0]) for x in spans if x and re.match(r"^\d+ Games?$", x)), None)
        out.append({"slate_id": m.group(1), "selected": "is-selected" in a.classes, "label": spans[0] if spans else None,
                    "games": g, "date": dsp[0] if dsp else None, "time": dsp[1] if len(dsp) > 1 else None})
    return out


def _team_list(ul) -> dict:
    slots, injuries, section, no_data = [], [], "slots", False
    for li in [c for c in ul.children if getattr(c, "tag", None) == "li"]:
        if "lineup__title" in li.classes:
            section = "injuries"
            continue
        if "lineup__no" in li.classes:
            if section == "slots":
                no_data = True
            continue
        if "lineup__player" not in li.classes:
            continue
        pos = li.find("lineup__pos")
        a = next((n for n in li.iter() if n.tag == "a"), None)
        ir = li.find("lineup__ir")
        rec = {**player_ref(a), "position": _clean(pos.text()) if pos is not None else None,
               "lineup_status": _clean(ir.text()) if ir is not None else None}
        (slots if section == "slots" else injuries).append(rec)
    return {"slots": slots, "injuries": injuries, "no_data": no_data}


def parse_standard(html: str) -> list[dict]:
    """One record per (game card, team side): {game_time, side, team_name, team_abbr, opponent_name, slots, injuries,
    no_data}. slots keep page order (depth order within a position)."""
    W = _web()
    out = []
    for card in W.parse_html(html).iter():
        if card.tag != "div" or "lineup" not in card.classes or card.find("lineup__box") is None:
            continue
        t = card.find("lineup__time")
        names = {}
        for side in ("is-visit", "is-home"):
            mt = next((n for n in card.iter() if "lineup__mteam" in n.classes and side in n.classes), None)
            tm = next((n for n in card.iter() if "lineup__team" in n.classes and side in n.classes), None)
            ab = tm.find("lineup__abbr") if tm is not None else None
            names[side] = (_clean(mt.own_text()) if mt is not None else None, _clean(ab.text()) if ab is not None else None)
        for side in ("is-visit", "is-home"):
            ul = next((n for n in card.iter() if n.tag == "ul" and "lineup__list" in n.classes and side in n.classes), None)
            if ul is None:
                continue
            other = "is-home" if side == "is-visit" else "is-visit"
            out.append({"game_time": _clean(t.text()) if t is not None else None, "side": side.split("-")[1].upper(),
                        "team_name": names[side][0], "team_abbr": names[side][1], "opponent_name": names[other][0],
                        **_team_list(ul)})
    return out


def _num(x):
    x = _clean(x)
    if x is None or x in ("-", "--"):
        return None
    x = x.replace("$", "").replace("%", "").replace(",", "")
    try:
        return float(x)
    except ValueError:
        return None


# The table header groups GP..FPTS/G under "Last 5 Games", but GP up to 9 was observed (2026-11-30): the window of these
# columns is NOT authenticated, so the names are neutral. SAL / FPTS are the "Next Game" DFS salary and projection.
ADV_COLS = {"GP": "adv_gp", "GS": "adv_gs", "Usage%": "adv_usage_pct", "MPG": "adv_mpg", "PPG": "adv_ppg",
            "RPG": "adv_rpg", "3PA/G": "adv_3pag", "FPTS/G": "adv_fptsg", "SAL": "adv_salary", "FPTS": "adv_fpts_proj"}


def parse_advanced(html: str) -> dict:
    """{teams: [{team_heading, rows: [...]}], paywalled: bool}. Row fields per ADV_COLS where present; asterisk ->
    adv_started_last_game (provider legend 'Started Last Game.'): evidence only, NOT a confirmed start."""
    W = _web()
    root = W.parse_html(html)
    teams = []
    for sec in root.iter():
        if sec.tag != "div" or "advanced-lineups" not in sec.classes:
            continue
        head = next((n for n in sec.iter() if "heading" in n.classes), None)
        heading = _clean(head.own_text()) if head is not None else None
        table = next((n for n in sec.iter() if n.tag == "table"), None)
        if table is None:
            continue
        trs = [n for n in table.iter() if n.tag == "tr"]
        hdr = next((r for r in trs if [c for c in r.children if getattr(c, "tag", None) == "th"]
                    and any(_clean(c.text()) == "NAME" for c in r.children if getattr(c, "tag", None) == "th")), None)
        labels = [_clean(c.text()) for c in hdr.children if getattr(c, "tag", None) == "th"] if hdr is not None else []
        rows = []
        for r in trs:
            tds = [c for c in r.children if getattr(c, "tag", None) == "td"]
            if not tds or len(tds) != len(labels):
                continue
            a = next((n for n in tds[0].iter() if n.tag == "a"), None)
            ref = player_ref(a)
            rec = {**ref, "position": _clean(tds[labels.index("POS")].text()) if "POS" in labels else None,
                   "adv_started_last_game": bool(ref["display_text"] and ref["display_text"].endswith("*"))}
            for lab, key in ADV_COLS.items():
                rec[key] = _num(tds[labels.index(lab)].text()) if lab in labels else None
            rows.append(rec)
        teams.append({"team_heading": heading, "rows": rows})
    return {"teams": teams, "paywalled": "paywall-full__box" in html}


# ============================================================================ lineup scenario (§3)
def team_scenario(team: dict) -> dict:
    """Projected starting scenario of one team record: distinct identities in slot order; every slot eligibility kept.
    COMPLETE only with five distinct identified players; otherwise INCOMPLETE / NO_DATA (never filled in)."""
    if team.get("no_data") or not team.get("slots"):
        return {"lineup_coverage": NO_DATA, "starters": [], "eligibility": {}, "promotion_possible": False}
    elig, order = {}, []
    for s in team["slots"]:
        pid = s["rotowire_player_id"]
        if not pid:
            continue
        elig.setdefault(pid, [])
        if s["position"] and s["position"] not in elig[pid]:
            elig[pid].append(s["position"])
        if pid not in order:
            order.append(pid)
    starters = order[:5]
    out_like = [i for i in team.get("injuries", []) if (i.get("lineup_status") or "").upper() in OUT_LIKE_IR]
    return {"lineup_coverage": COMPLETE if len(starters) == 5 else INCOMPLETE, "starters": starters,
            "eligibility": elig, "promotion_possible": bool(out_like)}


# ============================================================================ acquisition (inside the web refresh)
def acquire_lineups(page, root: Path, acq_id: str, identity=None, sites=DFS_SITES, max_gets: int = MAX_LINEUP_GETS,
                    automap=None) -> dict:
    """page(url, name) -> (fetch, meta) is rotowire_web_acquire.acquire's evidence-storing GET. Per DFS site: the default
    standard page (slate selector + selected slate), then every other listed slate, then the default advanced page;
    at most max_gets GETs. A slate whose content hash is unchanged since its last observation adds no rows.
    automap(rows), when given, offers the new rows' provider IDs to the existing persisted-map rule (extend_maps: exact
    normalized name on the mapped team's current CBBD roster, unique) BEFORE they are resolved and stored."""
    store = LineupStore(root)
    last = store.last_sha()
    rep = {"lineup_gets": 0, "lineup_slates": [], "lineup_rows_new": 0, "lineup_failures": [], "advanced_paywalled": None,
           "advanced_teams_visible": 0}

    def get(url, name):
        if rep["lineup_gets"] >= max_gets:
            raise RuntimeError("LINEUP_GET_BUDGET")
        rep["lineup_gets"] += 1
        f, meta = page(url, name)
        return f["content"].decode("utf-8", "replace"), meta

    for site in sites:
        try:
            html, meta = get(f"{STANDARD_URL}?site={site}", f"lineups_{site}")
            slates = parse_slates(html)
            sel = next((s["slate_id"] for s in slates if s["selected"]), None)
            pages = [(sel, html, meta)] if sel else []
            for s in slates:
                if s["slate_id"] != sel:
                    h2, m2 = get(f"{STANDARD_URL}?site={site}&slateID={s['slate_id']}", f"lineups_{site}_{s['slate_id']}")
                    pages.append((s["slate_id"], h2, m2))
            adv = None
            try:
                ah, am = get(f"{ADVANCED_URL}?site={site}", f"advanced_lineups_{site}")
                adv = parse_advanced(ah)
                rep["advanced_paywalled"] = bool(rep["advanced_paywalled"]) or adv["paywalled"]
                rep["advanced_teams_visible"] += len(adv["teams"])
            except Exception as e:                       # noqa: BLE001 -- advanced is optional evidence
                rep["lineup_failures"].append(f"{site}:advanced:{type(e).__name__}")
            for sid, h, m in pages:
                rep["lineup_slates"].append({"site": site, "slate_id": sid, "sha256": m["sha256"]})
                if last.get((site, sid)) == m["sha256"]:
                    continue
                rows = observation_rows(parse_standard(h), site=site, slate_id=sid, collected_at=m["collected_at"],
                                        page_sha=m["sha256"], acquisition_id=acq_id,
                                        adv=adv if sid == sel else None)
                if automap is not None:
                    try:
                        automap(rows)
                    except Exception as e:               # noqa: BLE001 -- unmapped rows stay UNMATCHED (quarantined)
                        rep["lineup_failures"].append(f"{site}:automap:{type(e).__name__}")
                rep["lineup_rows_new"] += store.append(rows, identity)
        except Exception as e:                           # noqa: BLE001 -- lineups never fail the injury acquisition
            rep["lineup_failures"].append(f"{site}:{getattr(e, 'reason', None) or type(e).__name__}")
    return rep


# ============================================================================ observations (persist)
def observation_rows(teams: list[dict], *, site: str, slate_id: str, collected_at: str, page_sha: str,
                     acquisition_id: str, adv: dict | None = None) -> list[dict]:
    """One row per (team, player) seen on a slate page: slot / injury-list membership + scenario + advanced fields."""
    advmap = {}
    for t in (adv or {}).get("teams", []):
        for r in t["rows"]:
            if r["rotowire_player_id"]:
                advmap[r["rotowire_player_id"]] = r
    rows = []
    for t in teams:
        sc = team_scenario(t)
        base = {"site": site, "slate_id": slate_id, "collected_at_utc": collected_at, "knowable_at": collected_at,
                "page_sha256": page_sha, "acquisition_id": acquisition_id, "parser_version": LINEUP_PARSER_VERSION,
                "team_name": t["team_name"], "team_abbr": t["team_abbr"], "opponent_name": t["opponent_name"],
                "side": t["side"], "game_time": t["game_time"], "lineup_coverage": sc["lineup_coverage"],
                "promotion_possible": sc["promotion_possible"]}
        if sc["lineup_coverage"] == NO_DATA and not t.get("injuries"):
            rows.append({**base, "rotowire_player_id": None, "player_name": None, "lineup_role": NO_DATA})
        seen = set()
        for s in t["slots"]:
            pid = s["rotowire_player_id"]
            if not pid or pid in seen:
                continue
            seen.add(pid)
            rows.append({**base, "rotowire_player_id": pid, "player_name": s["player_name"],
                         "name_source": s["name_source"], "lineup_role": ROLE_PROJECTED if pid in sc["starters"] else "DEPTH",
                         "slot_positions": sc["eligibility"].get(pid, []), "lineup_status": s["lineup_status"],
                         **{k: v for k, v in advmap.get(pid, {}).items() if k.startswith("adv_")}})
        for i in t.get("injuries", []):
            pid = i["rotowire_player_id"]
            if not pid or pid in seen:
                continue
            seen.add(pid)
            rows.append({**base, "rotowire_player_id": pid, "player_name": i["player_name"], "name_source": i["name_source"],
                         "lineup_role": "INJURY_LIST", "slot_positions": [], "lineup_status": i["lineup_status"],
                         "position": i["position"], **{k: v for k, v in advmap.get(pid, {}).items() if k.startswith("adv_")}})
    for r in rows:
        r["observation_key"] = hashlib.sha256(json.dumps(
            [r["site"], r["slate_id"], r["team_name"], r.get("rotowire_player_id"), r["lineup_role"], r.get("slot_positions"),
             r.get("lineup_status"), r["lineup_coverage"], r.get("adv_fpts_proj"), r.get("adv_salary")], default=str).encode()).hexdigest()
    return rows


class LineupStore:
    """rotowire_web/lineup_observations.jsonl (append-only). A slate page whose content hash equals the last stored
    hash for that (site, slate) adds nothing (dedupe identical content)."""

    def __init__(self, root: Path):
        self.path = Path(root) / OBS_FILE

    def load(self) -> list[dict]:
        return OS.read_jsonl(self.path)

    def last_sha(self) -> dict:
        out = {}
        for r in self.load():
            out[(r["site"], r["slate_id"])] = r["page_sha256"]
        return out

    def append(self, rows: list[dict], identity=None) -> int:
        if not rows:
            return 0
        if identity is not None:
            for r in rows:
                res = identity.resolve({"team_name": r["team_name"], "rotowire_player_id": r.get("rotowire_player_id")}) \
                    if r.get("rotowire_player_id") else {"canonical_player_id": None, "canonical_team_id": identity.resolve_team(r["team_name"])[0],
                                                         "identity_resolution_status": "NO_PLAYER", "identity_method": None}
                r.update({"canonical_player_id": res.get("canonical_player_id"), "canonical_team_id": res.get("canonical_team_id"),
                          "identity_resolution_status": res.get("identity_resolution_status"),
                          "identity_method": res.get("identity_method")})
        OS.append_jsonl(self.path, rows)
        return len(rows)


def evidence_frame(obs: list[dict], games: pd.DataFrame, as_of) -> pd.DataFrame:
    """Per (game_id, player_id): the latest lineup observation knowable before min(as_of, feature_cutoff) on the game's
    ET date for a RESOLVED player of a team in that game. Evidence columns only (amendment §7: no probability effect
    without empirical support). Teams with no observation get no rows (coverage is slate-scoped)."""
    cols = ["game_id", "player_id", "team_id", "rw_lineup_role", "rw_slot_positions", "rw_lineup_coverage",
            "rw_promotion_possible", "rw_lineup_status", "rw_lineup_knowable_at"] + [f"rw_{k}" for k in ADV_COLS.values()] + \
           ["rw_adv_started_last_game"]
    if not obs or games is None or games.empty:
        return pd.DataFrame(columns=cols)
    O = pd.DataFrame(obs)
    O = O[O["identity_resolution_status"] == "RESOLVED"].copy() if "identity_resolution_status" in O else O.iloc[0:0]
    if O.empty:
        return pd.DataFrame(columns=cols)
    O["_k"] = pd.to_datetime(O["knowable_at"], utc=True, format="ISO8601")
    aso = pd.Timestamp(as_of)
    aso = aso.tz_localize("UTC") if aso.tzinfo is None else aso.tz_convert("UTC")
    rows = []
    for g in games.itertuples(index=False):
        T = min(aso, pd.Timestamp(g.feature_cutoff))
        day = T.tz_convert("America/New_York").date()
        sub = O[(O["_k"] < T) & O["canonical_team_id"].isin([g.home_team_id, g.away_team_id])
                & (O["_k"].dt.tz_convert("America/New_York").dt.date == day)]
        if sub.empty:
            continue
        # the latest page observed for each team (all its rows), then one row per player (first role precedence)
        lastk = sub.groupby("canonical_team_id")["_k"].transform("max")
        sub = sub[sub["_k"] == lastk]
        for r in sub.sort_values(["lineup_role"]).drop_duplicates("canonical_player_id").itertuples(index=False):
            d = r._asdict()
            rows.append({"game_id": g.canonical_game_id, "player_id": d["canonical_player_id"], "team_id": d["canonical_team_id"],
                         "rw_lineup_role": d["lineup_role"], "rw_slot_positions": d.get("slot_positions"),
                         "rw_lineup_coverage": d["lineup_coverage"], "rw_promotion_possible": d["promotion_possible"],
                         "rw_lineup_status": d.get("lineup_status"), "rw_lineup_knowable_at": d["knowable_at"],
                         **{f"rw_{k}": d.get(k) for k in ADV_COLS.values()},
                         "rw_adv_started_last_game": d.get("adv_started_last_game")})
    return pd.DataFrame(rows, columns=cols)


def attach(rows: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
    """Evidence columns onto model input rows (left join on game_id, player_id). Never touches p_play / minutes."""
    if rows is None or not len(rows):
        return rows
    keep = [c for c in ev.columns if c.startswith("rw_")]
    out = rows.merge(ev[["game_id", "player_id"] + keep], on=["game_id", "player_id"], how="left") if len(ev) else rows.assign(
        **{c: None for c in keep})
    out["rw_lineup_role"] = out["rw_lineup_role"].fillna("NOT_ON_SLATE")
    return out
