"""CBB public pages V2 (P0 2026-12-11): two embeddable static pages built from the SAME internal rows as the Boards
workbook and the V1 public contract, plus the shared affiliate-first featured offer (prod.offer_select).

    games.html          CBB game-level predictions (data embedded; no external requests)
    props.html          CBB player prop predictions (data embedded; no external requests)
    cbb_public_v2.json  the shared compact data document both pages embed (one source, one QA)

Sources (internal, never published): Board `Game Lines` rows (game_exports.LINE_COLS) + per-game priced candidates
(game_exports.board_rows offers_out); player Board rows (market_exports.BOARD_COLS) + per-row priced candidates
(market_exports.board offers_out). No probability is recomputed here: model / push / de-vigged probability, edge and EV of
the market-best offer are the Board's; those of the featured offer are the featured book's own priced candidate.

Separation of evaluations (never mixed):
    market_best   the Board's official best eligible offer (max EV over books x lines x sides). This is the evaluation
                  the frozen evaluations, Grades and Performance use; affiliate preference never touches it.
    featured      the commercially featured offer for the IDENTICAL bet (same game, participant, market, full game, side
                  and line as market_best), chosen by prod.offer_select (affiliate first, best price), with ITS OWN EV.

Model-only player projections (no quote) are carried in one compact table (stat columns x player rows), not as rows.
Rows at or past their legal cutoff keep their projections but lose every price (pregame()); the page itself removes a
link once its valid_until passes, so a stale page never keeps a clickable price.
"""
from __future__ import annotations

import html
import json
import math

import pandas as pd

from cbb_platform.prod import consensus as CN, game_quotes as GQ, offer_select as OS, public_contract as PUB

CONTRACT_ID = "CBB_PUBLIC_PAGES_V2"
DATA_FILE, GAMES_FILE, PROPS_FILE = "cbb_public_v2.json", "games.html", "props.html"
FILES = (DATA_FILE, GAMES_FILE, PROPS_FILE)
TZ = "America/New_York"
CORE = ("SPREAD", "MONEYLINE", "GAME_TOTAL", "HOME_TEAM_TOTAL", "AWAY_TEAM_TOTAL")
PROP_MAX_QUOTE_AGE_SEC = CN.CONFIDENCE_MAX_AGE_SECONDS      # existing "stale quote" age of the player consensus (60 min)
PAGE_STALE_SEC = 30 * 60                                     # = web_publish.STALE_SOURCE_SEC (stale banner)
PAGE_EXPIRE_SEC = 3 * 3600                                   # = web_publish.WITHDRAW_SEC (page hides every price)
OPEN, CLOSED = "OPEN", "CLOSED"
FULL, PROJECTION_ONLY = "FULL", "PROJECTION_ONLY"
PROJECTION_DISCLAIMER = ("Model projections for information only. No sportsbook prices are shown; nothing here is a "
                         "wagering recommendation.")
VALID_MARKET = "VALID_MARKET"


class PagesQAError(ValueError):
    pass


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _r(v, n):
    f = _num(v)
    return None if f is None else round(f, n)


def _int(v):
    f = _num(v)
    return None if f is None else int(round(f))


def _iso(t):
    x = OS._utc(t)
    return None if x is None else x.isoformat()


def _et_to_utc(s):
    """'YYYY-MM-DD HH:MM' America/New_York (the Board's display format) -> UTC ISO."""
    if not s:
        return None
    try:
        t = pd.Timestamp(s)
    except (TypeError, ValueError):
        return None
    if pd.isna(t):
        return None
    t = t.tz_localize(TZ) if t.tzinfo is None else t
    return t.tz_convert("UTC").isoformat()


def _mb_exp(quote_ts, cutoff, max_age_sec, at) -> int:
    """Until when (UTC epoch seconds) the market-best price may be shown as current: min(cutoff, quote time + the
    existing max quote age). An unknown quote time fails closed (min(cutoff, generation)); an unknown cutoff too."""
    q, c, g = OS._utc(quote_ts), OS._utc(cutoff), OS._utc(at)
    t = min(c, g) if q is None and c is not None else g if c is None else min(c, q + pd.Timedelta(seconds=float(max_age_sec)))
    return int(t.timestamp() // 1)


def _feat(sel: dict) -> dict | None:
    f = sel["featured"]
    if f is None:
        return None
    # model / push probability are those of the identical bet (validate() proves side and line equal the row's)
    return {"book": f["book"], "affiliate": f["affiliate"], "side": f["side"], "line": _r(f["line"], 1),
            "odds": f["odds"], "devigged_probability": _r(f["devigged_probability"], 4), "edge": _r(f["edge"], 4),
            "ev": _r(f["ev"], 4), "valid_until": OS._utc(f["valid_until"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "link": f["link"], "link_status": f["link_status"]}


# ============================================================================ games
def game_offers(gid: str, meta: dict) -> list[dict]:
    return [{"bet": (gid, "GAME", c["market_type"], OS.PERIOD_FULL_GAME, c["side"], _num(c["point"])),
             "book": c["book"], "side": c["side"], "line": _num(c["point"]), "decimal": c["decimal"],
             "american": None,                       # the game Board shows american(decimal): derive it the same way
             "p_win": c["p_win"], "p_lose": c["p_lose"], "p_push": c["p_push"],
             "model_p": c["model_p"], "fair_p": c.get("fair_p"), "edge": c.get("edge"), "ev": c["ev"],
             "received_at": c.get("collector_received_at")} for c in (meta or {}).get("cands") or []]


def games(line_rows: list[list], line_cols: tuple, goffers: dict, at, reg: dict) -> list[dict]:
    from cbb_platform.prod import game_exports as GXP
    out: dict = {}
    for row in line_rows:
        r = dict(zip(line_cols, row))
        gid = r["GAME_ID"]
        meta = goffers.get(gid) or {}
        if gid not in out:
            ph, pa = _num(meta.get("p_home_win")), _num(meta.get("p_away_win"))
            m = _num(r["MODEL_MARGIN"])
            out[gid] = {"matchup": r["GAME"], "away": r["AWAY_TEAM"], "home": r["HOME_TEAM"], "tip_et": r["TIP_ET"],
                        "cutoff_utc": _iso(meta.get("cutoff_utc")), "status": OPEN,
                        "proj_away": _r(r["MODEL_AWAY_SCORE"], 1), "proj_home": _r(r["MODEL_HOME_SCORE"], 1),
                        "model_spread_home": None if m is None else round(-m, 1), "model_total": _r(r["MODEL_TOTAL"], 1),
                        "p_home_win": _r(ph, 4), "p_away_win": _r(pa, 4),
                        "fair_ml_home": PUB.fair_american(ph), "fair_ml_away": PUB.fair_american(pa), "markets": []}
        mt = r.get("MARKET_TYPE")
        if mt not in CORE or r.get("BOOK") is None or _num(r.get("ODDS")) is None:
            continue                                         # model-only / stale-only market: no current price
        side, line = r["SIDE"], _num(r.get("LINE"))
        sel = OS.select(game_offers(gid, meta), (gid, "GAME", mt, OS.PERIOD_FULL_GAME, side, line), now=at,
                        cutoff=meta.get("cutoff_utc"), max_age_sec=GQ.max_offer_age(mt).total_seconds(), reg=reg)
        h, a = r["HOME_TEAM"], r["AWAY_TEAM"]
        pos = r.get("PICK") not in (None, PUB.NO_EDGE)
        out[gid]["markets"].append({
            "market": PUB.MARKET_LABEL[mt], "bet": GXP.pick_label({"market_type": mt, "side": side, "point": line}, h, a),
            "side": side, "line": _r(line, 1),
            "model_line": PUB.fair_american(r.get("MODEL%")) if mt == "MONEYLINE" else
            PUB.model_line(mt, side, r["MODEL_MARGIN"], r["MODEL_TOTAL"], r["MODEL_HOME_SCORE"], r["MODEL_AWAY_SCORE"]),
            "model_side": r["PICK"] if pos else None,
            "model_probability": _r(r.get("MODEL%"), 4), "push_probability": _r(r.get("PUSH%"), 4),
            "devigged_probability": _r(r.get("MARKET%"), 4), "edge": _r(r.get("PROBABILITY_EDGE"), 4),
            "ev": _r(r.get("EV_NET"), 4),
            "market_best": {"book": OS.book(reg, r["BOOK"])["name"], "odds": _int(r["ODDS"]),
                            "exp": _mb_exp(r.get("CAPTURE_UTC"), meta.get("cutoff_utc"),
                                           GQ.max_offer_age(mt).total_seconds(), at)},
            "books_quoted": _int(r.get("BOOKS_QUOTED")),
            "featured": _feat(sel), "featured_status": sel["status"],
            "featured_is_market_best": sel["featured_is_market_best"]})
    return list(out.values())


# ============================================================================ props
def prop_offers(key: tuple, cands: list[dict]) -> list[dict]:
    gid, pid, stat = key
    return [{"bet": (gid, pid, stat, OS.PERIOD_FULL_GAME, c["side"], _num(c["line"])), "book": c["book"],
             "side": c["side"], "line": _num(c["line"]), "decimal": c["decimal"], "american": c.get("american"),
             "p_win": c["p_win"], "p_lose": c["p_lose"], "p_push": c["p_push"], "model_p": c["model_p"],
             "fair_p": c.get("fair_p"), "edge": c.get("edge"), "ev": c["ev_net"],
             "received_at": c.get("collector_received_at")} for c in cands or []]


def props(board_rows: list[list], board_cols: tuple, boffers: dict, at, reg: dict) -> dict:
    gidx: dict = {}
    pgames, quoted, mo_stats, mo = [], [], [], {}
    for row in board_rows:
        r = dict(zip(board_cols, row))
        gid = r["Canonical Game ID"]
        if gid not in gidx:
            gidx[gid] = len(pgames)
            pgames.append([r["Game"], r["Tip Time ET"], _et_to_utc(r["Legal Cutoff ET"])])
        gi = gidx[gid]
        if r["Market Status"] != VALID_MARKET or _num(r.get("Best Market Line")) is None:
            st = r["Stat"]
            if st not in mo_stats:
                mo_stats.append(st)
            k = (gi, r["Canonical Player ID"])
            if k not in mo:
                mo[k] = [gi, r["Player"], r["Team"], {}]
            mo[k][3][st] = _r(r.get("Model Projection"), 2)
            continue
        key = (gid, r["Canonical Player ID"], r["Stat"])
        side, line = r["Best Offer Side"], _num(r["Best Market Line"])
        sel = OS.select(prop_offers(key, boffers.get(key)), key + (OS.PERIOD_FULL_GAME, side, line), now=at,
                        cutoff=pgames[gi][2], max_age_sec=PROP_MAX_QUOTE_AGE_SEC, reg=reg)
        pref = r.get("Preferred Side")
        quoted.append({"g": gi, "player": r["Player"], "team": r["Team"], "opponent": r["Opponent"], "stat": r["Stat"],
                       "projection": _r(r.get("Model Projection"), 2), "market": {
                           "side": side, "line": _r(line, 1),
                           "model_side": None if pref in (None, "", PUB.NO_EDGE) else str(pref).title(),
                           "model_probability": _r(r.get("Model Probability"), 4),
                           "push_probability": _r(r.get("Push Probability"), 4),
                           "model_fair_odds": _int(r.get("Model Fair Odds")),
                           "devigged_probability": _r(r.get("Fair Market Probability"), 4),
                           "edge": _r(r.get("Probability Edge"), 4), "ev": _r(r.get("Preferred EV"), 4),
                           "market_best": {"book": OS.book(reg, r["Best Book"])["name"],
                                           "odds": _int(r.get("Best American Odds")),
                                           "exp": _mb_exp(r.get("Quote Timestamp"), pgames[gi][2],
                                                          PROP_MAX_QUOTE_AGE_SEC, at)},
                           "books_at_line": _int(r.get("Books At Line")),
                           "featured": _feat(sel), "featured_status": sel["status"],
                           "featured_is_market_best": sel["featured_is_market_best"]}})
    rows = [[v[0], v[1], v[2], [v[3].get(s) for s in mo_stats]] for v in mo.values()]
    return {"games": pgames, "quoted": quoted, "model_only": {"stats": mo_stats, "rows": rows}}


# ============================================================================ payload, QA, pregame
def payload(line_rows, line_cols, goffers, board_rows, board_cols, boffers, at, slate_date, reg=None) -> dict:
    reg = reg or OS.registry()
    p = {"contract": CONTRACT_ID, "slate_date": slate_date, "generated_at": pd.Timestamp(at).isoformat(),
         "disclaimer": PUB.DISCLAIMER, "actionability_validated": PUB.ACTIONABILITY_VALIDATED,
         "disclosures": {k: v for k, v in reg["disclosures"].items() if k in ("affiliate", "jurisdiction")},
         "page_stale_sec": PAGE_STALE_SEC, "page_expire_sec": PAGE_EXPIRE_SEC,
         "games": games(line_rows, line_cols, goffers, at, reg),
         "props": props(board_rows, board_cols, boffers, at, reg)}
    validate(p)
    return p


def _keys(o, acc: set) -> set:
    if isinstance(o, dict):
        for k, v in o.items():
            acc.add(str(k).lower())
            _keys(v, acc)
    elif isinstance(o, list):
        for v in o:
            _keys(v, acc)
    return acc


def _offers_of(p: dict):
    for g in p["games"]:
        for m in g["markets"]:
            yield g["cutoff_utc"], m
    for q in p["props"]["quoted"]:
        if q["market"] is not None:
            yield p["props"]["games"][q["g"]][2], q["market"]


def validate(p: dict) -> None:
    """Allow-list + integrity of a V2 payload (raises PagesQAError)."""
    if p.get("contract") != CONTRACT_ID or p.get("actionability_validated") is not False:
        raise PagesQAError("not a CBB_PUBLIC_PAGES_V2 payload")
    bad = sorted(k for k in _keys(p, set()) if any(t in k for t in PUB.FORBIDDEN_TOKENS) and k != "actionability_validated")
    if bad:
        raise PagesQAError(f"forbidden keys {bad}")
    txt = json.dumps([p["games"], p["props"]]).lower()
    if "validated wager" in txt or "actionable" in txt:
        raise PagesQAError("validated-wager wording in public rows")
    gen = OS._utc(p["generated_at"])
    mode = p.get("mode", FULL)
    if mode not in (FULL, PROJECTION_ONLY):
        raise PagesQAError(f"unknown mode {mode}")
    if mode == PROJECTION_ONLY and (any(_offers_of(p)) or any((p.get("disclosures") or {}).values())):
        raise PagesQAError("projection-only payload carries a sportsbook price, book or affiliate disclosure")
    for cutoff, m in _offers_of(p):
        e, c = m["market_best"].get("exp"), OS._utc(cutoff)
        vu = pd.Timestamp(e, unit="s", tz="UTC") if isinstance(e, int) else None
        if vu is None or vu > (c if c is not None else gen):        # unknown cutoff: only an already-expired price
            raise PagesQAError("market-best price valid past its cutoff (or without an expiry)")
        f = m["featured"]
        if f is None:
            if m["featured_status"] != OS.NONE:
                raise PagesQAError("featured status without an offer")
            continue
        if (f["side"], f["line"]) != (m["side"], m["line"]):
            raise PagesQAError(f"featured offer is not the identical bet: {f['side']} {f['line']} vs {m['side']} {m['line']}")
        if f["affiliate"] != (m["featured_status"] == OS.AFFILIATE):
            raise PagesQAError("featured affiliate flag disagrees with its status")
        if f["link"] is not None and f["link_status"] != OS.VERIFIED:
            raise PagesQAError("link on an unverified destination")
        c = OS._utc(cutoff)
        if c is None or gen >= c or OS._utc(f["valid_until"]) > c or OS._utc(f["valid_until"]) <= gen:
            raise PagesQAError("featured offer at or past its cutoff or already expired")
        if m["featured_is_market_best"] and f["odds"] != m["market_best"]["odds"]:
            raise PagesQAError("featured labelled market-best at a different price")


def qa(p: dict, line_rows, line_cols, goffers, board_rows, board_cols, boffers, at, reg=None) -> dict:
    """Row-for-row QA: rebuild the payload from the internal rows; require equality; recompute every featured EV from
    its own book's priced candidate (independent of the selector) and require agreement to the published precision."""
    reg = reg or OS.registry()
    fails = []
    try:
        validate(p)
        rebuilt = payload(line_rows, line_cols, goffers, board_rows, board_cols, boffers, at, p["slate_date"], reg)
        if json.dumps(rebuilt, sort_keys=True, default=str) != json.dumps(p, sort_keys=True, default=str):
            fails.append("REBUILD_MISMATCH")
    except (PagesQAError, OS.SelectorIntegrityError, KeyError, TypeError) as e:
        fails.append(f"{type(e).__name__}: {str(e)[:200]}")
    checked = 0
    pool: dict = {}
    for gid, meta in goffers.items():
        for o in game_offers(gid, meta):
            pool.setdefault((o["bet"][2], o["side"], o["line"], o["book"], gid), o)
    gids = list(dict.fromkeys(dict(zip(line_cols, r))["GAME_ID"] for r in line_rows))
    for gid, g in zip(gids, p.get("games", [])):
        for m in g["markets"]:
            f = m["featured"]
            if f is None:
                continue
            mt = next(k for k, v in PUB.MARKET_LABEL.items() if v == m["market"])
            keys = [k for k in pool if k[0] == mt and k[1] == f["side"] and _r(k[2], 1) == f["line"] and k[4] == gid
                    and OS.book(reg, k[3])["name"] == f["book"]]
            if len(keys) != 1:
                fails.append(f"FEATURED_SOURCE_NOT_UNIQUE {g['matchup']} {m['market']}")
                continue
            o = pool[keys[0]]
            if round(OS.ev(o["p_win"], o["p_lose"], float(o["decimal"])), 4) != f["ev"]:
                fails.append(f"FEATURED_EV_MISMATCH {g['matchup']} {m['market']}")
            checked += 1
    pq = p.get("props", {}).get("quoted", [])
    keys = [(r["Canonical Game ID"], r["Canonical Player ID"], r["Stat"]) for r in (dict(zip(board_cols, x)) for x in board_rows)
            if r["Market Status"] == VALID_MARKET and _num(r.get("Best Market Line")) is not None]
    if len(keys) != len(pq):
        fails.append("PROP_ROW_COUNT_MISMATCH")
    for k, q in zip(keys, pq):
        f = (q.get("market") or {}).get("featured")
        if f is None:
            continue
        src = [o for o in prop_offers(k, boffers.get(k)) if o["side"] == f["side"] and _r(o["line"], 1) == f["line"]
               and OS.book(reg, o["book"])["name"] == f["book"]]
        if len(src) != 1:
            fails.append(f"FEATURED_SOURCE_NOT_UNIQUE {q['player']} {q['stat']}")
        elif round(OS.ev(src[0]["p_win"], src[0]["p_lose"], float(src[0]["decimal"])), 4) != f["ev"]:
            fails.append(f"FEATURED_EV_MISMATCH {q['player']} {q['stat']}")
        else:
            checked += 1
    st: dict = {}
    if "games" in p and "props" in p:
        for _, m in _offers_of(p):
            st[m["featured_status"]] = st.get(m["featured_status"], 0) + 1
    return {"PAGES_ROW_QA": "PASS" if not fails else "FAIL", "failures": fails[:20],
            "games": len(p.get("games", [])), "game_markets": sum(len(g["markets"]) for g in p.get("games", [])),
            "prop_rows_quoted": len(p.get("props", {}).get("quoted", [])),
            "model_only_players": len(p.get("props", {}).get("model_only", {}).get("rows", [])),
            "featured": st, "featured_ev_rechecked": checked}


def pregame(p: dict, now) -> dict:
    """The payload as it may be shown at `now`: a game at or past its legal cutoff (or with an unknown cutoff) keeps its
    projections, loses every price (status CLOSED); player rows of such games lose their market block."""
    t = OS._utc(now)
    closed = lambda c: (x := OS._utc(c)) is None or t >= x                         # noqa: E731
    gs = [{**g, "status": CLOSED, "markets": []} if closed(g["cutoff_utc"]) else g for g in p["games"]]
    pg = p["props"]["games"]
    qs = [{**q, "market": None} if closed(pg[q["g"]][2]) else q for q in p["props"]["quoted"]]
    return {**p, "games": gs, "props": {**p["props"], "quoted": qs}}


def projection_only(p: dict) -> dict:
    """The payload with every sportsbook element removed (prices, book names, market comparison, featured offers,
    links, affiliate disclosures): games keep matchup, tip, status and model projections / win probabilities; every
    player row keeps its projection. Used while public redistribution of sportsbook data is not confirmed."""
    return {**p, "mode": PROJECTION_ONLY, "disclaimer": PROJECTION_DISCLAIMER,
            "disclosures": {},
            "games": [{**g, "markets": []} for g in p["games"]],
            "props": {**p["props"], "quoted": [{**q, "market": None} for q in p["props"]["quoted"]]}}


def open_games(p: dict) -> int:
    return sum(g["status"] == OPEN for g in p["games"])


def open_rows(p: dict) -> int:
    return sum(len(g["markets"]) for g in p["games"]) + sum(q["market"] is not None for q in p["props"]["quoted"])


def verify_published(src: dict, pub: dict) -> None:
    """Every published record is its QA-passed source record, unchanged except for prices removed at the cutoff."""
    if len(src["games"]) != len(pub["games"]) or len(src["props"]["quoted"]) != len(pub["props"]["quoted"]):
        raise PagesQAError("published set is not the QA-passed set")
    for a, b in zip(src["games"], pub["games"]):
        if b != a and b != {**a, "status": CLOSED, "markets": []}:
            raise PagesQAError("published game differs from its QA-passed source")
    for a, b in zip(src["props"]["quoted"], pub["props"]["quoted"]):
        if b != a and b != {**a, "market": None}:
            raise PagesQAError("published prop differs from its QA-passed source")
    if src["props"]["model_only"] != pub["props"]["model_only"] or src["props"]["games"] != pub["props"]["games"]:
        raise PagesQAError("published model-only table differs from its QA-passed source")


# ============================================================================ pages
_CSS = (   # light only: the WizardOfOdds football (Massey) visual system, predictions/football/assets/woo-football.css
    ":root{color-scheme:light;--bg:#fff;--bg2:#f8f4ea;--fg:#1f2421;--mut:#5f665f;--line:#eee8da;--border:#e2dac6;"
    "--card:#fff;--cream:#faf6ec;--acc:#0f4d2a;--acc2:#1a6b3c;--acc-soft:#e6f1e9;--gold:#b8891a;--win:#1e7a3c;"
    "--warn:#6b4d00;--warn-bg:#fff6dd;--chip:#f8f4ea;--gold-soft:#fbf4df;--away:#c49a32}"
    "*{box-sizing:border-box}html{background:var(--cream)}body{margin:0 auto;max-width:1180px;background:var(--cream);"
    "color:var(--fg);font:14px/1.5 system-ui,-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}"
    "a{color:#14532d;text-underline-offset:2px}a:hover{color:var(--fg)}:focus-visible{outline:2px solid var(--gold);"
    "outline-offset:2px}header{margin:12px 16px 8px;padding:10px 14px;background:var(--acc);color:#fff;border-radius:8px;"
    "border-bottom:3px solid var(--gold)}header .mut{color:#d6e6da}h1{font-size:20px;line-height:1.25;margin:0 0 2px;"
    "letter-spacing:-.01em}.mut{color:var(--mut)}.small{font-size:12.5px}.banner{margin:8px 16px;padding:8px 12px;"
    "border-radius:6px;background:var(--warn-bg);color:var(--warn);border:1px solid #efd999;font-weight:600}"
    ".banner[hidden]{display:none}.bar{display:flex;flex-wrap:wrap;gap:8px;padding:8px 16px}.bar input,.bar select,"
    ".bar label{font:inherit;padding:7px 10px;border:1px solid var(--border);border-radius:6px;background:#fff;"
    "color:var(--fg)}.bar input,.bar select{max-width:100%;min-width:0}.bar input[type=search]{flex:1 1 180px}"
    ".bar label{display:flex;gap:6px;align-items:center;font-weight:600}.bar input[type=checkbox]{accent-color:var(--acc)}"
    "main{padding:4px 16px 16px;overflow-x:auto}table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--border);"
    "border-radius:8px;font-size:12.5px}th,td{padding:6px 6px;text-align:left;border-bottom:1px solid var(--line);"
    "vertical-align:top}th{background:var(--acc);color:#fff;font-size:11px;font-weight:700;text-transform:uppercase;"
    "letter-spacing:.03em;line-height:1.25;vertical-align:bottom;border-bottom:2px solid var(--gold)}tbody tr:last-child>*{border-bottom:0}"
    "tbody tr:hover{background:#fcfaf3}td:first-child{min-width:112px}td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}"
    ".pos{color:var(--win);font-weight:600}.chip{display:inline-block;padding:0 6px;border:1px solid var(--border);"
    "border-radius:3px;background:var(--chip);font-size:10.5px;font-weight:600;color:var(--mut)}"
    ".chip.aff{color:var(--acc);border-color:var(--acc-soft);background:var(--acc-soft)}a.odds{display:inline-block;"
    "padding:3px 9px;border-radius:6px;background:var(--acc);color:#fff;text-decoration:none;font-weight:700}"
    "a.odds,.odds.off{white-space:nowrap}a.odds:hover{background:#0a3a1f}.odds.off{display:inline-block;padding:3px 9px;border-radius:6px;"
    "background:var(--bg2);border:1px solid var(--border);color:var(--fg);font-weight:600}.exp{text-decoration:line-through;"
    "color:var(--mut)}"
    # matchup card (woo-football .wf-sb scoreboard / .wf-kpis): green card header with a gold rule and a betting-status
    # pill, a white scoreboard (projected score, win %, fair price, win-probability bar) and a cream KPI grid
    ".game{background:var(--card);border:1px solid var(--border);border-radius:10px;margin:0 0 14px;"
    "box-shadow:0 1px 3px rgba(31,36,33,.08)}.gh{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;"
    "gap:6px 12px;padding:10px 14px;background:var(--acc);color:#fff;border-bottom:3px solid var(--gold)}"
    ".gh h2{font-size:17px;line-height:1.3;margin:0;color:#fff;letter-spacing:-.005em}.gh .tip{font-size:12px;color:#d6e6da}"
    ".st{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.04em;"
    "text-transform:uppercase;white-space:nowrap;background:var(--bg2);color:var(--mut);border:1px solid var(--border)}"
    ".st.open{background:var(--acc-soft);color:var(--acc);border-color:#bfd9c7}.st.closed{background:var(--warn-bg);"
    "color:var(--warn);border-color:#efd999}.gb{padding:12px 14px 14px;overflow-x:auto}.gh{border-radius:10px 10px 0 0}"
    ".sb{border:1px solid var(--border);border-radius:8px;background:#fff;margin:0 0 10px;padding:0 0 9px}"
    ".sbh,.sbt{display:grid;grid-template-columns:minmax(0,1fr) 110px 120px;gap:8px;align-items:baseline;padding:0 14px}"
    ".sbh{padding-top:7px;padding-bottom:5px;font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;"
    "color:var(--mut);border-bottom:1px solid var(--line)}.sbh span+span,.sbt .sc,.sbt .wp{text-align:right}"
    ".sbt{padding-top:7px;padding-bottom:7px;border-bottom:1px solid var(--line)}.sbt .tn{font-size:15.5px;line-height:1.3;"
    "overflow-wrap:anywhere}.sbt .tn i{font-style:normal;font-weight:500;color:var(--mut);font-size:12px;margin-right:4px}"
    ".sbt .sc{font-size:26px;line-height:1.1;font-weight:800;color:var(--acc);font-variant-numeric:tabular-nums}"
    ".sbt .wp{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums}.sbt .wp small{display:block;font-size:11.5px;"
    "font-weight:500;color:var(--mut)}.wpbar{display:flex;height:10px;margin:9px 14px 0;border-radius:5px;overflow:hidden;"
    "background:#e4ddcb}.wpbar i{display:block;height:100%}.wpbar i.a{background:var(--away)}.wpbar i.h{background:var(--acc2)}"
    ".wpk{display:flex;justify-content:space-between;gap:8px;margin:3px 14px 0;font-size:11px;color:var(--mut)}"
    ".kg{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin:0 0 12px}"
    ".kg>div{background:var(--bg2);border:1px solid var(--line);border-radius:6px;padding:8px 10px}.kg>div:first-child{"
    "background:var(--gold-soft);border-color:#ecd9a2}.kg dt{font-size:11px;font-weight:700;text-transform:uppercase;"
    "letter-spacing:.04em;color:var(--mut)}.kg dd{margin:2px 0 0;font-size:16px;font-weight:700;font-variant-numeric:tabular-nums}"
    ".kg dd.sm{font-size:13px}.sec{margin:0 0 6px;font-size:11.5px;font-weight:700;letter-spacing:.06em;"
    "text-transform:uppercase;color:var(--acc)}.empty{padding:10px 12px;border:1px dashed var(--border);border-radius:6px;"
    "background:var(--bg2);color:var(--mut)}.empty b{color:var(--fg)}"
    # props page: one gold-tinted matchup band per game (tip-time order) carrying the same betting-status pill
    "tr.grp>td{background:var(--gold-soft);color:var(--acc);border-top:2px solid var(--acc);border-bottom:1px solid #ecd9a2;"
    "padding:7px 8px}tr.grp b{font-size:13.5px}tr.grp .tip{margin:0 8px;color:var(--mut);font-size:12px}"
    "tbody tr.grp:hover{background:transparent}.kick{display:none;font-size:11.5px;font-weight:700;letter-spacing:.06em;"
    "text-transform:uppercase;color:#f3e3b5}.more{margin:12px 0;"
    "padding:9px 16px;border-radius:6px;border:0;background:var(--acc);color:#fff;font:inherit;font-weight:600;"
    "cursor:pointer}.more:hover{background:#0a3a1f}.more[disabled]{opacity:.45;cursor:default}"
    ".pager{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:0 16px}.pager[hidden]{display:none}"
    "footer{margin:16px 16px 0;padding:10px 0 18px;"
    "border-top:1px solid var(--border)}"
    "@media (max-width:960px){header{margin:8px 12px 6px}h1{font-size:18px}.bar,main{padding-left:12px;"
    "padding-right:12px}table{border:0;background:transparent}thead{display:none}table,tbody,tr,td{display:block;"
    "width:100%}tr{border:1px solid var(--border);border-radius:8px;margin:0 0 8px;padding:4px 0;background:#fff}"
    "td{border:0;padding:3px 10px;display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:baseline;"
    "gap:2px 8px;text-align:right}"
    "td.n{text-align:right}td:first-child{min-width:0}td::before{content:attr(data-l);color:var(--mut);font-size:12px;text-align:left;margin-right:auto}"
    "tbody tr:hover{background:#fff}.sbh,.sbt{grid-template-columns:minmax(0,1fr) 64px 86px;padding-left:10px;"
    "padding-right:10px}.sbt .sc{font-size:22px}.sbt .tn{font-size:14px}.wpbar,.wpk{margin-left:10px;margin-right:10px}"
    ".gh,.gb{padding-left:12px;padding-right:12px}.kg{grid-template-columns:repeat(2,minmax(0,1fr))}"
    "tr.grp{background:var(--gold-soft);border-color:#ecd9a2;border-top:3px solid var(--acc)}tr.grp>td{display:block;"
    "border:0;text-align:left;background:transparent}tr.grp>td::before{content:none}tr.grp .tip{display:block;margin:0}}"
    # embedded in the CMS page (which carries the page title): keep the green band and gold rule, show a short label
    # in place of the repeated h1
    "body.embed header{margin:8px 16px}body.embed header h1{display:none}body.embed .kick{display:block}")

_JS_CORE = r"""
let D;try{D=JSON.parse(document.getElementById('d').textContent);}catch(e){document.getElementById('list').innerHTML='<div class="empty"><b>This page could not be loaded.</b> Please reload the page in a few minutes.</div>';throw e;}
if(new URLSearchParams(location.search).get('embed')==='1')document.body.classList.add('embed');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct=v=>v==null?'—':(v*100).toFixed(1)+'%';
const sgn=v=>v==null?'—':(v>0?'+':'')+(v*100).toFixed(1)+'%';
const am=v=>v==null?'—':(v>0?'+':'')+v;
const ln=v=>v==null?'':(v>0?'+':'')+v;
const gen=Date.parse(D.generated_at);
const RP=typeof window.CBB_REPLAY_NOW==='number';
const NOW=()=>RP?window.CBB_REPLAY_NOW:Date.now();
const pageAge=()=>(NOW()-gen)/1000;
const et=(ms,o)=>new Date(ms).toLocaleString('en-US',Object.assign({timeZone:'America/New_York'},o||{}))+' ET';
function banner(){const b=document.getElementById('stale');const a=pageAge();
 if(RP){b.hidden=false;b.textContent='Replay as of '+new Date(NOW()).toLocaleString()+' (preview clock, not live).';return;}
 if(a>D.page_expire_sec){b.hidden=false;b.textContent='Prices are out of date and have been hidden. Model projections are shown for reference only. Reload the page for current prices.';}
 else if(a>D.page_stale_sec){b.hidden=false;b.textContent='Prices last updated '+et(gen,{hour:'numeric',minute:'2-digit'})+'; they may have changed. Reload the page for current prices.';}
 else b.hidden=true;}
const PO=D.mode==='PROJECTION_ONLY';
function shut(cut){return !cut||NOW()>=Date.parse(cut);}
function mopen(m,cut){return !shut(cut)&&pageAge()<=D.page_expire_sec&&NOW()<m.market_best.exp*1000;}
function gone(cut){return '<span class="mut small">'+(shut(cut)?'Betting closed':'Price expired')+'</span>';}
function live(f){return f&&pageAge()<=D.page_expire_sec&&NOW()<Date.parse(f.valid_until);}
function featured(m){const f=m.featured;
 if(!f)return '<span class="mut small">No current offer for this exact bet</span>';
 const ok=live(f);const tag=f.affiliate?'<span class="chip aff">Affiliate</span>':'<span class="chip">Non-affiliate</span>';
 const price=esc(f.book)+' '+esc(am(f.odds));
 const btn=(ok&&f.link)?'<a class="odds" rel="sponsored nofollow noopener" target="_blank" title="Opens the '+esc(f.book)+' website (affiliate link)" href="'+esc(f.link)+'">'+price+'</a>'
  :'<span class="odds off'+(ok?'':' exp')+'" title="'+(ok?'Link not available':'Expired')+'">'+price+'</span>';
 let s=btn+' '+tag+'<div class="small">EV at this price <span class="'+(f.ev>0?'pos':'')+'">'+sgn(f.ev)+'</span>'+(ok?'':' · expired')+'</div>';
 if(!m.featured_is_market_best)s+='<div class="small mut">Market best: '+esc(m.market_best.book)+' '+esc(am(m.market_best.odds))+' (EV '+sgn(m.ev)+')</div>';
 return s;}
let fitH=0;
function fit(){try{const h=Math.ceil(document.body.getBoundingClientRect().bottom+scrollY);if(h===fitH)return;fitH=h;
 parent.postMessage({type:'cbb-embed-height',height:h,frameHeight:h},'*')}catch(e){}}
if(window.ResizeObserver)new ResizeObserver(fit).observe(document.body);addEventListener('load',fit);
document.getElementById('upd').textContent=et(gen);
function newer(){if(RP||!window.fetch)return;fetch('cbb_public_v2.json',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(j=>{if(j&&j.generated_at&&Date.parse(j.generated_at)>gen){const n=document.getElementById('newer');if(n&&n.hidden){n.hidden=false;fit();}}}).catch(()=>{});}
setInterval(newer,300000);
function pager(id,page,pages,go){const el=document.getElementById(id);if(!el)return;el.hidden=pages<=1;if(pages<=1){el.innerHTML='';return;}
 el.innerHTML='<button class="more" type="button" data-p="-1"'+(page<=0?' disabled':'')+'>Previous</button><span class="mut small">Page '+(page+1)+' of '+pages+'</span>'
  +'<button class="more" type="button" data-p="1"'+(page>=pages-1?' disabled':'')+'>Next</button>';
 el.querySelectorAll('button').forEach(b=>b.onclick=()=>{go(page+(+b.dataset.p));const top=document.getElementById('list');if(top&&top.scrollIntoView)top.scrollIntoView();});}

"""

_JS_GAMES = r"""
const sel={q:document.getElementById('q'),mk:document.getElementById('mk'),pos:document.getElementById('pos'),so:document.getElementById('so')};
const GPAGE=12;let gpage=0;
function card(g,closed){const pa=g.p_away_win,ph=g.p_home_win;
 const st=closed?'<span class="st closed">Betting closed</span>':PO?'':!g.markets.length?'<span class="st">No sportsbook market</span>':g.markets.some(m=>mopen(m,g.cutoff_utc))?'<span class="st open">Betting open</span>':'<span class="st">Prices expired</span>';
 const team=(nm,sc,p,ml,at)=>'<div class="sbt"><b class="tn">'+(at?'<i>@</i>':'')+esc(nm)+'</b><span class="sc">'+esc(sc??'—')+'</span><span class="wp">'+pct(p)+'<small>fair '+esc(am(ml))+'</small></span></div>';
 const bar=(pa!=null&&ph!=null)?'<div class="wpbar" role="img" aria-label="Model win probability: '+esc(g.away)+' '+pct(pa)+', '+esc(g.home)+' '+pct(ph)+'"><i class="a" style="width:'+(pa*100).toFixed(1)+'%"></i><i class="h" style="width:'+(ph*100).toFixed(1)+'%"></i></div>'
  +'<div class="wpk"><span>'+esc(g.away)+' '+pct(pa)+'</span><span>'+esc(g.home)+' '+pct(ph)+'</span></div>':'';
 return '<div class="game"><div class="gh"><div><h2>'+esc(g.matchup)+'</h2><div class="tip">Tip '+esc(g.tip_et)+' ET</div></div>'+st+'</div><div class="gb">'
  +'<div class="sb"><div class="sbh"><span>Team</span><span>Projected</span><span>Win %</span></div>'+team(g.away,g.proj_away,pa,g.fair_ml_away,0)+team(g.home,g.proj_home,ph,g.fair_ml_home,1)+bar+'</div>'
  +'<dl class="kg"><div><dt>Model spread</dt><dd>'+esc(g.home)+' '+esc(ln(g.model_spread_home))+'</dd></div><div><dt>Model total</dt><dd>'+esc(g.model_total??'—')+'</dd></div>'
  +'<div><dt>Fair moneyline</dt><dd class="sm">'+esc(g.away)+' '+esc(am(g.fair_ml_away))+' · '+esc(g.home)+' '+esc(am(g.fair_ml_home))+'</dd></div></dl>';}
function render(){banner();const q=sel.q.value.toLowerCase(),mk=PO?'':sel.mk.value,pos=!PO&&sel.pos.checked;
 const ev=(m,g)=>mopen(m,g.cutoff_utc)?(m.ev??-9):-9;
 const shutG=g=>g.status==='CLOSED'||shut(g.cutoff_utc);
 let gs=D.games.filter(g=>!q||(g.away+' '+g.home).toLowerCase().includes(q))
  .sort((a,b)=>(shutG(a)-shutG(b))||String(a.tip_et).localeCompare(String(b.tip_et))||a.matchup.localeCompare(b.matchup));
 if(!PO&&sel.so.value==='ev')gs=[...gs].sort((a,b)=>Math.max(-9,...b.markets.map(m=>ev(m,b)))-Math.max(-9,...a.markets.map(m=>ev(m,a))));
 const pages=Math.max(1,Math.ceil(gs.length/GPAGE));if(gpage>pages-1)gpage=pages-1;
 gs=gs.slice(gpage*GPAGE,(gpage+1)*GPAGE);
 const out=gs.map(g=>{const ms=g.markets.filter(m=>(!mk||m.market===mk)&&(!pos||ev(m,g)>0));
  const closed=g.status==='CLOSED'||shut(g.cutoff_utc);
  const head=card(g,closed);
  if(PO)return head+'</div></div>';
  if(!ms.length)return head+'<div class="empty">'+(g.markets.length?'No markets match the filters.':(closed?'<b>Betting closed.</b> Sportsbook prices are no longer shown for this game.':'No current sportsbook market for this game.'))+'</div></div></div>';
  return head+'<div class="sec">Sportsbook comparison'+(closed?' · betting closed, prices withdrawn':'')+'</div><table><thead><tr><th>Market</th><th>Bet</th><th>Model line</th><th>Model %</th><th>Push %</th><th>No-vig market %</th><th>Edge</th><th>Model EV (best)</th><th>Market best</th><th>Featured sportsbook</th></tr></thead><tbody>'
  +ms.map(m=>{const o=mopen(m,g.cutoff_utc);return '<tr><td data-l="Market">'+esc(m.market)+'</td><td data-l="Bet"><b>'+esc(m.bet)+'</b>'+(o&&m.model_side?' <span class="chip aff">Model side</span>':'')+'</td>'
   +'<td class="n" data-l="Model line">'+esc(m.market==='Moneyline'?am(m.model_line):m.model_line??'—')+'</td><td class="n" data-l="Model %">'+pct(m.model_probability)+'</td>'
   +'<td class="n" data-l="Push %">'+pct(m.push_probability)+'</td><td class="n" data-l="No-vig market %">'+(o?pct(m.devigged_probability):'—')+'</td>'
   +'<td class="n" data-l="Edge">'+(o?sgn(m.edge):'—')+'</td><td class="n" data-l="Model EV (best)">'+(o?'<span class="'+(m.ev>0?'pos':'')+'">'+sgn(m.ev)+'</span>':'—')+'</td>'
   +'<td class="n" data-l="Market best">'+(o?esc(m.market_best.book)+' '+esc(am(m.market_best.odds)):gone(g.cutoff_utc))+'</td><td data-l="Featured sportsbook">'+(o?featured(m):gone(g.cutoff_utc))+'</td></tr>';}).join('')
  +'</tbody></table></div></div>';});
 document.getElementById('list').innerHTML=out.join('')||'<p class="mut">'+(D.games.length?'No games match the filters.':'No games are scheduled for this slate.')+'</p>';
 pager('pg',gpage,pages,p=>{gpage=p;render();});fit();}
for(const k in sel)if(sel[k])sel[k].addEventListener('input',()=>{gpage=0;render();});render();setInterval(render,60000);
"""

_JS_PROPS = r"""
const P=D.props,G=P.games;const sel={g:document.getElementById('g'),q:document.getElementById('q'),st:document.getElementById('st'),
 so:document.getElementById('so'),mo:document.getElementById('mo')};const PPAGE=100;let ppage=0;
G.forEach((g,i)=>sel.g.insertAdjacentHTML('beforeend','<option value="'+i+'">'+esc(g[0])+' · '+esc(g[1])+'</option>'));
[...new Set([...P.quoted.map(r=>r.stat),...P.model_only.stats])].forEach(s=>sel.st.insertAdjacentHTML('beforeend','<option>'+esc(s)+'</option>'));
function rows(){const gi=sel.g.value,q=sel.q.value.toLowerCase(),st=sel.st.value;
 const keep=(g,p,t,s)=>(gi===''||+gi===g)&&(!st||st===s)&&(!q||(p+' '+t).toLowerCase().includes(q));
 let r=P.quoted.filter(x=>keep(x.g,x.player,x.team,x.stat));
 if(PO||sel.mo.checked||q)P.model_only.rows.forEach(([g,p,t,v])=>v.forEach((pr,j)=>{const s=P.model_only.stats[j];
  if(pr!=null&&keep(g,p,t,s))r.push({g,player:p,team:t,stat:s,projection:pr,market:null});}));
 const k=PO?'tip':sel.so.value,mv=(x,f)=>x.market&&x.market[f]!=null&&(f==='model_probability'||mopen(x.market,G[x.g][2]))?x.market[f]:-9;
 const byTip=(a,b)=>(shut(G[a.g][2])-shut(G[b.g][2]))||(G[a.g][1]||'').localeCompare(G[b.g][1]||'')||a.g-b.g||a.player.localeCompare(b.player)||a.stat.localeCompare(b.stat);
 return r.sort(k==='tip'?byTip:(a,b)=>mv(b,k)-mv(a,k)||byTip(a,b));}
function band(g){return '<tr class="grp"><td colspan="12"><b>'+esc(g[0])+'</b><span class="tip">Tip '+esc(g[1])+' ET</span>'
 +(shut(g[2])?'<span class="st closed">Betting closed</span>':'<span class="st open">Betting open</span>')+'</td></tr>';}
function render(){banner();const r=rows();const pages=Math.max(1,Math.ceil(r.length/PPAGE));if(ppage>pages-1)ppage=pages-1;const sh=r.slice(ppage*PPAGE,(ppage+1)*PPAGE);const grp=!PO&&sel.so.value==='tip';let last=-1;
 document.getElementById('cnt').textContent=r.length+' rows';
 const hd=PO?'<table><thead><tr><th>Player</th><th>Stat</th><th>Projection</th><th>Game</th></tr></thead><tbody>':null;
 document.getElementById('list').innerHTML=sh.length&&PO?hd+sh.map(x=>{const g=G[x.g];return '<tr><td data-l="Player"><b>'+esc(x.player)+'</b> <span class="mut small">'+esc(x.team)+'</span></td><td data-l="Stat">'+esc(x.stat)+'</td><td class="n" data-l="Projection">'+esc(x.projection)+'</td><td class="mut small" data-l="Game">'+esc(g[0])+' · '+esc(g[1])+' ET'+(shut(g[2])?' · closed':'')+'</td></tr>';}).join('')+'</tbody></table>'
 :sh.length?'<table><thead><tr><th>Player</th><th>Stat</th><th>Projection</th><th>Line</th><th>Model %</th><th>Push %</th><th>Fair odds</th><th>No-vig market %</th><th>Edge</th><th>Model EV (best)</th><th>Market best</th><th>Featured sportsbook</th></tr></thead><tbody>'
 +sh.map(x=>{const m=x.market,g=G[x.g];const pre=grp&&x.g!==last?band(g):'';last=x.g;
  const who='<b>'+esc(x.player)+'</b> <span class="mut small">'+esc(x.team)+(grp?'':' · '+esc(g[0])+' · '+esc(g[1]))+'</span>';
  if(!m)return pre+'<tr><td data-l="Player">'+who+'</td><td data-l="Stat">'+esc(x.stat)+'</td><td class="n" data-l="Projection">'+esc(x.projection)+'</td><td colspan="9" class="mut small" data-l="Market">'+(shut(g[2])?'Betting closed':'Model only · no sportsbook line')+'</td></tr>';
  const o=mopen(m,g[2]);
  return pre+'<tr><td data-l="Player">'+who+'</td><td data-l="Stat">'+esc(x.stat)+'</td><td class="n" data-l="Projection">'+esc(x.projection)+'</td>'
  +'<td class="n" data-l="Line"><b>'+esc(m.side==='OVER'?'Over':'Under')+' '+esc(m.line)+'</b>'+(o&&m.model_side?' <span class="chip aff">Model side</span>':'')+'</td>'
  +'<td class="n" data-l="Model %">'+pct(m.model_probability)+'</td><td class="n" data-l="Push %">'+pct(m.push_probability)+'</td>'
  +'<td class="n" data-l="Fair odds">'+am(m.model_fair_odds)+'</td><td class="n" data-l="No-vig market %">'+(o?pct(m.devigged_probability):'—')+'</td>'
  +'<td class="n" data-l="Edge">'+(o?sgn(m.edge):'—')+'</td><td class="n" data-l="Model EV (best)">'+(o?'<span class="'+(m.ev>0?'pos':'')+'">'+sgn(m.ev)+'</span>':'—')+'</td>'
  +'<td class="n" data-l="Market best">'+(o?esc(m.market_best.book)+' '+esc(am(m.market_best.odds)):gone(g[2]))+'</td><td data-l="Featured sportsbook">'+(o?featured(m):gone(g[2]))+'</td></tr>';}).join('')+'</tbody></table>'
  :'<div class="empty">'+(!PO&&!P.quoted.length?'<b>No open player-prop prices.</b> Betting has closed or no sportsbook has posted a line for this slate. Tick “Include model-only projections” to see the model’s player projections.':'No rows match the filters.')+'</div>';
 pager('pg',ppage,pages,p=>{ppage=p;render();});fit();}
for(const k in sel)if(sel[k])sel[k].addEventListener('input',()=>{ppage=0;render();});render();setInterval(render,60000);
"""


def _page(title: str, p: dict, data: dict, bar: str, js: str) -> str:
    blob = json.dumps(data, separators=(",", ":"), default=str).replace("<", "\\u003c").replace(">", "\\u003e") \
        .replace("&", "\\u0026")
    d = p["disclosures"]
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='color-scheme' content='light'><meta name='viewport' content='width=device-width,"
            f"initial-scale=1'><meta name='robots' content='noindex'><title>{html.escape(title)}</title><style>{_CSS}</style>"
            f"</head><body><header><div class='kick'>{html.escape(title.replace('CBB ', 'College basketball · ', 1))} · "
            f"{html.escape(p['slate_date'])}</div><h1>{html.escape(title)} · {html.escape(p['slate_date'])}</h1><div class='mut small'>"
            f"Updated <span id='upd'></span>. {html.escape(p['disclaimer'])}</div></header>"
            f"<div id='stale' class='banner' hidden></div><div id='newer' class='banner' hidden>Newer prices have been published. "
            "<button type='button' class='more' style='margin:0 0 0 8px;padding:3px 10px' onclick='location.reload()'>Reload</button></div>"
            f"<div class='bar'>{bar}</div><main id='list'></main><div id='pg' class='pager' hidden></div>"
            + (f"<footer class='mut small'><p>{html.escape(d['affiliate'])}</p><p>{html.escape(d['jurisdiction'])}</p>"
               "<p>Model % is the model's probability of the bet winning given no push; Model EV is the model's estimated return per unit staked at the quoted "
               "price (a push refunds the stake); it is an estimate, not a prediction of actual results. The featured sportsbook's EV is computed at its own price. "
               "Prices are shown only until their quote expires or betting closes.</p></footer>"
               if p.get("mode", FULL) == FULL else
               "<footer class='mut small'><p>Projections are the model's expected values; player projections assume the "
               "player plays.</p></footer>")
            + f"<script type='application/json' id='d'>{blob}</script><script>{_JS_CORE}{js}</script></body></html>")


def _data(p: dict, part: str) -> dict:
    keep = ("slate_date", "generated_at", "page_stale_sec", "page_expire_sec")
    return {**{k: p[k] for k in keep}, "mode": p.get("mode", FULL), part: p[part]}


def render_games(p: dict) -> str:
    if p.get("mode") == PROJECTION_ONLY:
        bar = "<input id='q' type='search' placeholder='Search team' aria-label='Search team'>"
        return _page("CBB Game Projections", p, _data(p, "games"), bar, _JS_GAMES)
    opts = "".join(f"<option>{html.escape(v)}</option>" for v in (PUB.MARKET_LABEL[k] for k in CORE))
    bar = ("<input id='q' type='search' placeholder='Search team' aria-label='Search team'>"
           f"<select id='mk' aria-label='Market'><option value=''>All markets</option>{opts}</select>"
           "<select id='so' aria-label='Sort'><option value='tip'>Sort: tip time</option><option value='ev'>Sort: model EV"
           "</option></select><label><input id='pos' type='checkbox'> Model EV above 0 only</label>")
    return _page("CBB Game Predictions", p, _data(p, "games"), bar, _JS_GAMES)


def render_props(p: dict) -> str:
    if p.get("mode") == PROJECTION_ONLY:
        bar = ("<select id='g' aria-label='Matchup'><option value=''>All matchups</option></select>"
               "<input id='q' type='search' placeholder='Search player or team' aria-label='Search player or team'>"
               "<select id='st' aria-label='Stat'><option value=''>All stats</option></select>"
               "<span id='cnt' class='mut small' style='align-self:center'></span>")
        return _page("CBB Player Projections", p, _data(p, "props"), bar, _JS_PROPS)
    bar = ("<select id='g' aria-label='Matchup'><option value=''>All matchups</option></select>"
           "<input id='q' type='search' placeholder='Search player or team' aria-label='Search player or team'>"
           "<select id='st' aria-label='Stat'><option value=''>All stats</option></select>"
           "<select id='so' aria-label='Sort'><option value='tip'>Sort: tip time</option><option value='ev'>Sort: model EV"
           "</option><option value='edge'>Sort: edge</option><option value='model_probability'>Sort: model %</option>"
           "</select><label><input id='mo' type='checkbox'> Include model-only projections</label>"
           "<span id='cnt' class='mut small' style='align-self:center'></span>")
    return _page("CBB Player Prop Predictions", p, _data(p, "props"), bar, _JS_PROPS)


def render_index(p: dict) -> str:
    """The landing page at the directory root: links to the two pages, no data of its own (no prices, so nothing that can
    go stale). Used in both publication modes (2026-12-30: the full-mode root no longer renders the static V1 board)."""
    t = html.escape(p["slate_date"])
    full = p.get("mode", FULL) == FULL
    title = "CBB Model Board" if full else "CBB Model Projections"
    links = (("games.html", "Game predictions"), ("props.html", "Player prop predictions")) if full else \
        (("games.html", "Game projections"), ("props.html", "Player projections"))
    d = p.get("disclosures") or {}
    foot = "".join(f"<p>{html.escape(d[k])}</p>" for k in ("affiliate", "jurisdiction") if full and d.get(k))
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='color-scheme' content='light'><meta name='viewport' content='width=device-width,"
            f"initial-scale=1'><meta name='robots' content='noindex'><title>{title} · {t}</title>"
            f"<style>{_CSS}</style></head><body><header><h1>{title} · {t}</h1><div class='mut small'>"
            f"{html.escape(p['disclaimer'])}</div></header><main style='padding:8px 16px'>"
            + "".join(f"<p><a href='{h}'>{a}</a></p>" for h, a in links)
            + "</main>" + (f"<footer class='mut small'>{foot}</footer>" if foot else "") + "</body></html>")


def files(p: dict) -> dict:
    return {DATA_FILE: json.dumps(p, sort_keys=True, default=str, separators=(",", ":")),
            GAMES_FILE: render_games(p), PROPS_FILE: render_props(p)}
