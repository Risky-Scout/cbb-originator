"""S14-FINAL WU5-C acquisition A1 (PROTOCOL_S14F_PLAYER.json + amendment A1): compact 2025-26 shot-range summaries from
CBBD /plays/date (shootingPlaysOnly), per-game /plays/game fallback. Owner authorization 2026-12-02. The API key comes from
the environment (systemd EnvironmentFile) and is never printed or logged. Raw payloads are reduced in memory and discarded;
per-date compact part files (play id, game, team, shooter, range, made) make the run resumable.

    s14f_acquire.py GAMES_CSV OUT_DIR       GAMES_CSV: date, cbbd_game_id (2025-26 DI-vs-DI finals)
"""
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

API = "https://api.collegebasketballdata.com"
RANGES = {"rim": "RIM", "jumper": "JUMPER", "three_pointer": "THREE", "free_throw": "FT"}
CAP, SPACING, TIMEOUT, RETRIES = 600, 1.0, 180, 2
STATE = {"calls": 0}


def get(path, params, key, logf, tag):
    for attempt in range(RETRIES + 1):
        STATE["calls"] += 1
        if STATE["calls"] > CAP:
            raise SystemExit("call cap reached")
        t0 = time.time()
        try:
            req = urllib.request.Request(f"{API}{path}?{urllib.parse.urlencode(params)}",
                                         headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                                                  "Accept-Encoding": "gzip", "User-Agent": "cbb-originator-research"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read(); st = r.status
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            plays = json.loads(body)
            logf.write(json.dumps({"req": tag, "status": st, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
                                   "n_plays": len(plays), "sec": round(time.time() - t0, 2)}) + "\n"); logf.flush()
            time.sleep(SPACING)
            return plays
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
            logf.write(json.dumps({"req": tag, "attempt": attempt, "error": type(e).__name__, "status": getattr(e, "code", None)}) + "\n"); logf.flush()
            time.sleep(5 * (attempt + 1))
    return None


def reduce(plays):
    out = []
    for p in plays:
        si = p.get("shotInfo") or {}
        rg = RANGES.get(si.get("range")); sh = si.get("shooter") or {}
        sid = sh.get("id") if isinstance(sh, dict) else sh
        if rg is not None and sid is not None:
            out.append((str(p.get("id")), str(p.get("gameId")), str(p.get("teamId")), str(sid), rg, int(bool(si.get("made")))))
    return pd.DataFrame(out, columns=["play_id", "cbbd_game_id", "cbbd_team_id", "athlete_id", "rg", "made"])


def team_fill(teams_csv, games_csv, out_dir):
    """amendment A2: GET /plays/team?season=2026&team=SCHOOL&shootingPlaysOnly=true for a greedy cover of the listed games
    still without shot rows; only plays of listed games are kept; per-team part files; then the normal aggregation."""
    global CAP
    CAP = 300
    key = os.environ.get("CBBD_API_KEY")
    if not key:
        raise SystemExit("CBBD_API_KEY missing from environment")
    out = Path(out_dir); parts = out / "parts"; G = pd.read_csv(games_csv, dtype=str); want = set(G.cbbd_game_id)
    logf = open(out / "acq_requests.jsonl", "a")
    for t in pd.read_csv(teams_csv, dtype=str).team:
        pf = parts / f"team_{hashlib.sha1(t.encode()).hexdigest()[:10]}.parquet"
        if pf.exists():
            continue
        pl = get("/plays/team", {"season": 2026, "team": t, "shootingPlaysOnly": "true"}, key, logf, f"team:{t}")
        if pl is not None:
            x = reduce(pl); x = x[x.cbbd_game_id.isin(want)]; x.to_parquet(pf, index=False); print("team", t, len(x), "calls", STATE["calls"], flush=True)
    aggregate(G, out, parts, [])


def aggregate(G, out, parts, fill):
    allp = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("*.parquet"))], ignore_index=True)
    n0 = len(allp); allp = allp.drop_duplicates("play_id")
    allp["a"] = 1
    agg = allp.pivot_table(index=["cbbd_game_id", "cbbd_team_id", "athlete_id"], columns="rg", values=["a", "made"], aggfunc="sum", fill_value=0)
    agg.columns = [f"{'a' if c0 == 'a' else 'm'}_{c1}" for c0, c1 in agg.columns]
    agg = agg.reset_index()
    for r in RANGES.values():
        for p_ in ("a", "m"):
            if f"{p_}_{r}" not in agg:
                agg[f"{p_}_{r}"] = 0
    agg.to_parquet(out / "shots_2026_cbbd_pg.parquet", index=False)
    rep = {"calls_this_run": STATE["calls"], "play_rows": n0, "duplicate_plays_dropped": n0 - len(allp), "games_listed": int(G.cbbd_game_id.nunique()),
           "games_with_shots": int(allp.cbbd_game_id.nunique()), "fill_fetched": len(fill), "player_game_rows": len(agg)}
    json.dump(rep, open(out / "acq_summary.json", "w"), indent=1); print(json.dumps(rep), flush=True)


def main(games_csv, out_dir):
    key = os.environ.get("CBBD_API_KEY")
    if not key:
        raise SystemExit("CBBD_API_KEY missing from environment")
    out = Path(out_dir); parts = out / "parts"; parts.mkdir(parents=True, exist_ok=True)
    G = pd.read_csv(games_csv, dtype=str); logf = open(out / "acq_requests.jsonl", "a")
    for d, gd in G.groupby("date"):
        pf = parts / f"date_{d}.parquet"
        if pf.exists():
            continue
        plays = get("/plays/date", {"date": d, "shootingPlaysOnly": "true", "utcOffset": -5}, key, logf, f"date:{d}")
        if plays is not None:
            x = reduce(plays)
        else:                                                    # per-game fallback for this date
            xs = []
            for gid in gd.cbbd_game_id:
                pl = get(f"/plays/game/{gid}", {"shootingPlaysOnly": "true"}, key, logf, f"game:{gid}")
                if pl is not None:
                    xs.append(reduce(pl))
            x = pd.concat(xs, ignore_index=True) if xs else reduce([])
        x.to_parquet(pf, index=False); print(d, len(x), "calls", STATE["calls"], flush=True)
    allp = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("*.parquet"))], ignore_index=True)
    miss = sorted(set(G.cbbd_game_id) - set(allp.cbbd_game_id))
    print("games without shot rows after date pass", len(miss), flush=True)
    fill = []
    for gid in miss:
        pf = parts / f"game_{gid}.parquet"
        if pf.exists():
            continue
        pl = get(f"/plays/game/{gid}", {"shootingPlaysOnly": "true"}, key, logf, f"fill:{gid}")
        if pl is not None:
            x = reduce(pl); x.to_parquet(pf, index=False); fill.append(len(x))
    allp = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("*.parquet"))], ignore_index=True)
    n0 = len(allp); allp = allp.drop_duplicates("play_id")
    allp["a"] = 1
    agg = allp.pivot_table(index=["cbbd_game_id", "cbbd_team_id", "athlete_id"], columns="rg", values=["a", "made"], aggfunc="sum", fill_value=0)
    agg.columns = [f"{'a' if c0 == 'a' else 'm'}_{c1}" for c0, c1 in agg.columns]
    agg = agg.reset_index()
    for r in RANGES.values():
        for p_ in ("a", "m"):
            if f"{p_}_{r}" not in agg:
                agg[f"{p_}_{r}"] = 0
    agg.to_parquet(out / "shots_2026_cbbd_pg.parquet", index=False)
    rep = {"calls": STATE["calls"], "play_rows": n0, "duplicate_plays_dropped": n0 - len(allp), "games_listed": int(G.cbbd_game_id.nunique()),
           "games_with_shots": int(allp.cbbd_game_id.nunique()), "fill_fetched": len(fill), "player_game_rows": len(agg)}
    json.dump(rep, open(out / "acq_summary.json", "w"), indent=1); print(json.dumps(rep), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "team":
        team_fill(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        main(sys.argv[1], sys.argv[2])
