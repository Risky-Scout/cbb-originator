"""S12 T2 player-adjusted team strength from persistent absences (PROTOCOL_S12_T.json T2; research).

    s12_t2.py extract_hist           Mac, lockbox read-only: compact player box 2021-2026 -> GSP_OUT/pbox_hist.parquet
    s12_t2.py extract_live INC_DB    Droplet, production CURRENT increment read-only: 2027  -> GSP_OUT/pbox_2027.parquet
    s12_t2.py build                  D_t per team-game (point-in-time)                     -> GSP_OUT/t2_D.parquet
    s12_t2.py fit                    beta by OLS on 2022-2023, predictions                  -> GSP_OUT/t2.parquet, results/t2_fit.json

Hollinger game score GS = PTS + 0.4 FGM - 0.7 FGA - 0.4 (FTA - FTM) + 0.7 ORB + 0.3 DRB + STL + 0.7 AST + 0.7 BLK - 0.4 PF - TOV.
For team t before game g (same season, previous <= 10 team games, >= 3 required): share_i = minutes_i / team minutes;
absent_i = share_i >= 0.15 and player i did not play (0 minutes / no row) in t's previous game;
v_i = share_i * (40 GS_i / minutes_i - 40 GS_team / team minutes); D_t = sum_absent v_i.  margin += beta (D_away - D_home).
"""
import json, os, sys
from pathlib import Path
import numpy as np
import pandas as pd

OUT = Path(os.environ.get("GSP_OUT", "work")); RES = Path(os.environ.get("GSP_RES", "results"))
COLS = ("select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, season, "
        "coalesce(minutes,0) as mins, coalesce(points,0) + 0.4*coalesce(fgm,0) - 0.7*coalesce(fga,0) - 0.4*(coalesce(fta,0)-coalesce(ftm,0)) "
        "+ 0.7*coalesce(orb,0) + 0.3*coalesce(drb,0) + coalesce(stl,0) + 0.7*coalesce(ast,0) + 0.7*coalesce(blk,0) - 0.4*coalesce(pf,0) "
        "- coalesce(tov,0) as gs from {t} where season {w} and canonical_player_id is not null")
SHARE, NPREV, NMIN = 0.15, 10, 3


def extract(db, table, where, out):
    import duckdb
    c = duckdb.connect(db, read_only=True); c.execute("set threads=1")
    d = c.execute(COLS.format(t=table, w=where)).df(); c.close()
    d = d.rename(columns={"mins": "minutes"}); d["minutes"] = d["minutes"].astype("float32"); d["gs"] = d["gs"].astype("float32")
    d.to_parquet(OUT / out, index=False)
    print(out, len(d), d.groupby("season").size().to_dict())


def build():
    G = pd.read_parquet(OUT / "games.parquet", columns=["game_id", "season", "home", "away", "tip_utc"])
    G = G[G.season >= 2021]
    B = pd.concat([pd.read_parquet(OUT / "pbox_hist.parquet"), pd.read_parquet(OUT / "pbox_2027.parquet")], ignore_index=True)
    tg = pd.concat([G[["game_id", "season", "tip_utc", "home"]].rename(columns={"home": "team_id"}),
                    G[["game_id", "season", "tip_utc", "away"]].rename(columns={"away": "team_id"})]).sort_values("tip_utc")
    B = B[B.game_id.isin(G.game_id)]
    out = []
    bx = dict(tuple(B.groupby(["season", "team_id"])))
    for (s, t), gs in tg.groupby(["season", "team_id"], sort=False):
        b = bx.get((s, t))
        ids = gs.game_id.to_numpy()
        D = np.zeros(len(ids)); NA = np.zeros(len(ids), int)
        if b is not None and len(b):
            M = b.pivot_table(index="game_id", columns="player_id", values="minutes", aggfunc="sum").reindex(ids).fillna(0.0)
            S = b.pivot_table(index="game_id", columns="player_id", values="gs", aggfunc="sum").reindex(ids).fillna(0.0)
            has = b.groupby("game_id").size().reindex(ids).fillna(0).to_numpy() > 0   # games with a player box
            Mv, Sv = M.to_numpy(float), S.to_numpy(float)
            done = np.flatnonzero(has)
            for k in range(len(ids)):
                prev = done[done < k][-NPREV:]
                if len(prev) < NMIN:
                    continue
                m, sg = Mv[prev].sum(0), Sv[prev].sum(0)
                tm = m.sum()
                if tm <= 0:
                    continue
                share = m / tm
                ab = (share >= SHARE) & (Mv[prev[-1]] <= 0)
                if ab.any():
                    per = np.where(m > 0, 40 * sg / np.maximum(m, 1e-9), 0.0) - 40 * sg.sum() / tm
                    D[k] = float((share * per)[ab].sum()); NA[k] = int(ab.sum())
        out.append(pd.DataFrame({"game_id": ids, "team_id": t, "D": D, "n_abs": NA}))
    R = pd.concat(out, ignore_index=True)
    R.to_parquet(OUT / "t2_D.parquet", index=False)
    print("t2_D", len(R), "nonzero", int((R.D != 0).sum()), "mean_nonzero", float(R.D[R.D != 0].mean()))


def fit():
    sys.path.insert(0, str(Path(__file__).parent))
    import s12_t as T
    G = pd.read_parquet(OUT / "games.parquet", columns=["game_id", "season", "home", "away", "home_pts", "away_pts"])
    D = pd.read_parquet(OUT / "t2_D.parquet")
    P = T.inc_all().merge(G, on="game_id")
    P = P.merge(D.rename(columns={"team_id": "home", "D": "Dh", "n_abs": "nh"}), on=["game_id", "home"], how="left")
    P = P.merge(D.rename(columns={"team_id": "away", "D": "Da", "n_abs": "na"}), on=["game_id", "away"], how="left")
    P[["Dh", "Da"]] = P[["Dh", "Da"]].fillna(0.0)
    P["x"] = P.Da - P.Dh
    P["res"] = (P.home_pts - P.away_pts) - (P.exp_home - P.exp_away)
    e = P[P.season.isin([2022, 2023])]
    beta = float((e.x * e.res).sum() / (e.x ** 2).sum())
    r = e.res - beta * e.x
    se = float(np.sqrt((r ** 2).sum() / (len(e) - 1) / (e.x ** 2).sum()))
    P = P[P.season >= 2022]
    pred = pd.DataFrame({"game_id": P.game_id, "exp_home": P.exp_home + beta * P.x / 2, "exp_away": P.exp_away - beta * P.x / 2})
    pred.to_parquet(OUT / "t2.parquet", index=False)
    rep = {"beta": beta, "se": se, "n_est": int(len(e)), "n_est_nonzero_x": int((e.x != 0).sum()),
           "x_nonzero_share_by_season": P.assign(nz=P.x != 0).groupby("season").nz.mean().round(4).to_dict()}
    json.dump(rep, open(RES / "t2_fit.json", "w"), indent=1, default=str)
    print(json.dumps(rep, default=str))


if __name__ == "__main__":
    c = sys.argv[1]
    if c == "extract_hist":
        OUT.mkdir(parents=True, exist_ok=True)
        extract(str(Path(__file__).resolve().parents[4] / "data/lockbox_2025_26/canonical/cbb.duckdb"), "fact.player_games",
                "between 2021 and 2026", "pbox_hist.parquet")
    elif c == "extract_live":
        extract(sys.argv[2], "flagship.player_game_outcomes", "= 2027", "pbox_2027.parquet")
    elif c == "build":
        build()
    elif c == "fit":
        fit()
