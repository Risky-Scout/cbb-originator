"""S13 Droplet research harness (PROTOCOL_S13.json; research only, read-only on production and the S12 GSP cache).

    s13_harness.py t5_live_box        2027 player box GS components from the production CURRENT increment (read-only)
    s13_harness.py t5_snaps           availability_status per snapshot from ops/forecasts/*/*/forecast_players.parquet
    s13_harness.py t5                 b_o, b_d frozen on 2022-2023 previous-game absences; T5L / T5I predictions 2027
    s13_harness.py t3                 shot luck L (point-in-time), beta on 2022-2023, predictions 2022-2025
    s13_harness.py t2r                a_o, a_d on 2024 from Mac RAPM features, predictions 2024-2025
    s13_harness.py tr_walk SEASON     S12 T1 robust walk at nu=8 for one season
    s13_harness.py tr                 totals-only robust predictions (robust total, incumbent margin)
    s13_harness.py screen TAG         S12 point-prediction screen (dseM, dseT, date-block bootstrap) vs incumbent
Env: GSP_OUT = S12 work (read-only inputs), S13_WORK = S13 outputs, S13_RES = S13 results.
"""
import glob
import json
import os
import sys
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_v, "1")
import numpy as np
import pandas as pd

S12 = Path(os.environ["GSP_OUT"]); W = Path(os.environ["S13_WORK"]); RES = Path(os.environ["S13_RES"])
sys.path.insert(0, os.environ["S12_GSP_SCRIPTS"])
import s12_t as T  # noqa: E402  (reads GSP_OUT = S12 work, read-only)
from cbb_platform.walkforward import config as WC  # noqa: E402

OUT_CLASS = {"OUT", "LONG_TERM_OUT", "UNAVAILABLE", "SUSPENDED"}
SHARE, NPREV, NMIN = 0.15, 10, 3
SFX = ""          # amendment A1 commands set SHARE = 0.075, SFX = "_a1"
GS_OFF = ("coalesce(points,0) + 0.4*coalesce(fgm,0) - 0.7*coalesce(fga,0) - 0.4*(coalesce(fta,0)-coalesce(ftm,0)) "
          "+ 0.7*coalesce(orb,0) + 0.7*coalesce(ast,0) - coalesce(tov,0)")
GS_DEF = "0.3*coalesce(drb,0) + coalesce(stl,0) + 0.7*coalesce(blk,0) - 0.4*coalesce(pf,0)"


def games():
    return pd.read_parquet(S12 / "games.parquet")


def base(seasons):
    G = games()[["game_id", "season", "game_date_et", "tip_utc", "home", "away", "neutral", "home_pts", "away_pts", "knowable_at", "poss_game"]]
    P = T.inc_all().merge(G, on="game_id")
    return P[P.season.isin(seasons)].reset_index(drop=True)


def save_pred(df, tag):
    df[["game_id", "exp_home", "exp_away"]].to_parquet(W / f"{tag}.parquet", index=False)


# ------------------------------------------------------------------------------------------------------------ T5
def t5_live_box():
    import duckdb
    from cbb_platform.prod import config as PC, state as ST
    db = ST.current(PC.STATE_ROOT)["increment_db"]
    c = duckdb.connect(str(db), read_only=True); c.execute("set threads=1")
    d = c.execute(f"""select canonical_game_id game_id, canonical_team_id team_id, canonical_player_id player_id, season,
                             coalesce(minutes,0)::float as mins, ({GS_OFF})::float as gs_off, ({GS_DEF})::float as gs_def
                      from flagship.player_game_outcomes where season = 2027 and canonical_player_id is not null""").df()
    c.close()
    d.rename(columns={"mins": "minutes"}).to_parquet(W / "t5_box_2027.parquet", index=False)
    print("t5_box_2027", len(d), d.game_id.nunique())


def t5_snaps():
    root = Path(os.environ["CBB_PROD_ROOT"]) / "ops" / "forecasts"
    parts = []
    for f in sorted(glob.glob(str(root / "2026-1*" / "*" / "forecast_players.parquet"))):
        p = pd.read_parquet(f, columns=["game_id", "team_id", "player_id", "availability_status", "prediction_as_of", "snapshot_id"])
        p["export_day"] = Path(f).parts[-3]
        parts.append(p)
    S = pd.concat(parts, ignore_index=True)
    S["prediction_as_of"] = pd.to_datetime(S.prediction_as_of, utc=True)
    S.to_parquet(W / "t5_snaps.parquet", index=False)
    print("t5_snaps", len(S), S.snapshot_id.nunique(), S.export_day.min(), S.export_day.max(),
          S.availability_status.value_counts().to_dict())


def shares_values(box, G):
    """For each (team, game) in G order: per-player share and per-40 GS off/def relative to team, over prior <= 10 games."""
    tg = pd.concat([G[["game_id", "season", "tip_utc", "home"]].rename(columns={"home": "team_id"}),
                    G[["game_id", "season", "tip_utc", "away"]].rename(columns={"away": "team_id"})]).sort_values("tip_utc")
    B = box[box.game_id.isin(G.game_id)]
    bx = dict(tuple(B.groupby(["season", "team_id"])))
    for (sn, t), gs in tg.groupby(["season", "team_id"], sort=False):
        b = bx.get((sn, t)); ids = gs.game_id.to_numpy()
        if b is None or not len(b):
            continue
        piv = {v: b.pivot_table(index="game_id", columns="player_id", values=v, aggfunc="sum").reindex(ids).fillna(0.0)
               for v in ("minutes", "gs_off", "gs_def")}
        cols = piv["minutes"].columns.to_numpy()
        Mv, Ov, Dv = (piv[v].reindex(columns=cols).to_numpy(float) for v in ("minutes", "gs_off", "gs_def"))
        has = b.groupby("game_id").size().reindex(ids).fillna(0).to_numpy() > 0
        done = np.flatnonzero(has)
        for k in range(len(ids)):
            prev = done[done < k][-NPREV:]
            if len(prev) < NMIN:
                continue
            m = Mv[prev].sum(0); tm = m.sum()
            if tm <= 0:
                continue
            share = m / tm
            vo = share * (np.where(m > 0, 40 * Ov[prev].sum(0) / np.maximum(m, 1e-9), 0.0) - 40 * Ov[prev].sum() / tm)
            vd = share * (np.where(m > 0, 40 * Dv[prev].sum(0) / np.maximum(m, 1e-9), 0.0) - 40 * Dv[prev].sum() / tm)
            yield ids[k], t, cols, share, vo, vd, Mv[prev[-1]] <= 0


def stacked_fit(P, VO, VD):
    """res_own = -b_o VO_own + b_d VD_opp, stacked home and away rows; returns (b_o, b_d, se_o, se_d, n_nonzero)."""
    h = P.merge(VO.rename(columns={"team_id": "home", "v": "vo_h"}), on=["game_id", "home"], how="left") \
         .merge(VO.rename(columns={"team_id": "away", "v": "vo_a"}), on=["game_id", "away"], how="left") \
         .merge(VD.rename(columns={"team_id": "home", "v": "vd_h"}), on=["game_id", "home"], how="left") \
         .merge(VD.rename(columns={"team_id": "away", "v": "vd_a"}), on=["game_id", "away"], how="left").fillna(
        {"vo_h": 0.0, "vo_a": 0.0, "vd_h": 0.0, "vd_a": 0.0})
    y = np.concatenate([h.home_pts - h.exp_home, h.away_pts - h.exp_away])
    X = np.column_stack([-np.concatenate([h.vo_h, h.vo_a]), np.concatenate([h.vd_a, h.vd_h])])
    nz = (X != 0).any(1)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ beta
    cov = np.linalg.inv(X.T @ X) * float(r @ r) / (len(y) - 2)
    return beta, np.sqrt(np.diag(cov)), int(nz.sum()), h


def t5():
    # estimation: 2022-2023, previous-game absence (S12 T2 rule) with off/def GS split
    box = pd.read_parquet(W / "t5_box_hist.parquet")
    Pe = base((2022, 2023))
    Ge = games(); Ge = Ge[Ge.season.isin([2022, 2023])]
    vo, vd = [], []
    for gid, t, cols, share, o, d, absent_prev in shares_values(box, Ge):
        ab = (share >= SHARE) & absent_prev
        if ab.any():
            vo.append((gid, t, float(o[ab].sum()))); vd.append((gid, t, float(d[ab].sum())))
    VO = pd.DataFrame(vo, columns=["game_id", "team_id", "v"]); VD = pd.DataFrame(vd, columns=["game_id", "team_id", "v"])
    (b_o, b_d), (se_o, se_d), nnz, _ = stacked_fit(Pe, VO, VD)
    # application: 2027, RotoWire statuses at the latest pre-tip snapshot (T5L) and at INITIAL (T5I)
    S = pd.read_parquet(W / "t5_snaps.parquet")
    S = S[S.export_day >= "2026-11-11"]          # protocol: RotoWire WEB acquisition window 2026-11-11 .. 2026-12-01
    P = base((2027,))
    G27 = games(); G27 = G27[G27.season == 2027]
    S = S.merge(G27[["game_id", "tip_utc"]], on="game_id")
    S = S[S.prediction_as_of < S.tip_utc]
    snap_t = S.groupby(["game_id", "snapshot_id"]).prediction_as_of.first().reset_index()
    last = snap_t.sort_values("prediction_as_of").groupby("game_id").tail(1)
    first = snap_t.sort_values("prediction_as_of").groupby("game_id").head(1)
    box27 = pd.read_parquet(W / "t5_box_2027.parquet")
    vals = {(gid, t): (cols, share, o, d) for gid, t, cols, share, o, d, _ in shares_values(box27, G27)}
    rep = {"estimation": {"b_o": float(b_o), "se_o": float(se_o), "b_d": float(b_d), "se_d": float(se_d),
                          "n_team_rows_nonzero": nnz, "seasons": [2022, 2023]}}
    for tag, pick in (("t5L" + SFX, last), ("t5I" + SFX, first)):
        X = S.merge(pick[["game_id", "snapshot_id"]], on=["game_id", "snapshot_id"])
        X = X[X.availability_status.isin(OUT_CLASS)]
        rows = []
        for (gid, t), grp in X.groupby(["game_id", "team_id"]):
            v = vals.get((gid, t))
            if v is None:
                continue
            cols, share, o, d = v
            m = np.isin(cols, grp.player_id.to_numpy()) & (share >= SHARE)
            if m.any():
                rows.append((gid, t, float(o[m].sum()), float(d[m].sum()), int(m.sum())))
        V = pd.DataFrame(rows, columns=["game_id", "team_id", "vo", "vd", "n"])
        Q = P.copy()
        for side, other in (("home", "away"), ("away", "home")):
            Q = Q.merge(V.rename(columns={"team_id": side, "vo": f"vo_{side}", "vd": f"vd_{side}", "n": f"n_{side}"}),
                        on=["game_id", side], how="left")
        Q = Q.fillna({"vo_home": 0.0, "vo_away": 0.0, "vd_home": 0.0, "vd_away": 0.0, "n_home": 0, "n_away": 0})
        Q["exp_home"] = Q.exp_home - b_o * Q.vo_home + b_d * Q.vd_away
        Q["exp_away"] = Q.exp_away - b_o * Q.vo_away + b_d * Q.vd_home
        save_pred(Q, tag)
        Q[["game_id"]].assign(affected=((Q.n_home + Q.n_away) > 0)).to_parquet(W / f"{tag}_affected.parquet", index=False)
        rep[tag] = {"games": int(len(Q)), "games_with_snapshot": int(Q.game_id.isin(pick.game_id).sum()),
                    "games_affected": int(((Q.n_home + Q.n_away) > 0).sum()), "valued_out_players": int(V.n.sum()) if len(V) else 0}
    json.dump(rep, open(RES / f"t5_fit{SFX}.json", "w"), indent=1)
    print(json.dumps(rep))


# ------------------------------------------------------------------------------------------------------------ T3
def t3():
    sh = pd.read_parquet(W / "t3_shots.parquet")
    G = games(); G = G[G.season.between(2021, 2025)][["game_id", "season", "game_date_et", "home", "away", "knowable_at", "poss_game"]]
    tg = sh.groupby(["game_id", "team_id", "shot_range"])[["att", "mk", "pts"]].sum().unstack("shot_range").fillna(0)
    tg.columns = [f"{a}_{b}" for a, b in tg.columns]; tg = tg.reset_index()
    tg = tg.merge(G[["game_id", "season", "knowable_at", "poss_game", "home", "away"]], on="game_id")
    tg = tg[(tg.team_id == tg.home) | (tg.team_id == tg.away)]
    tg["opp"] = np.where(tg.team_id == tg.home, tg.away, tg.home)
    R = ("rim", "jumper", "three_pointer")
    out = []
    for sn, gs in G.groupby("season"):
        hist = tg[tg.season == sn]
        for d, day in gs.groupby(gs.game_date_et.dt.date):
            cut = pd.Timestamp(WC.refit_cutoff(d))
            h = hist[hist.knowable_at < cut]
            if not len(h):
                continue
            ppa = {r: h[f"pts_{r}"].sum() / max(h[f"att_{r}"].sum(), 1) for r in R}
            h = h.assign(lk=sum(h[f"pts_{r}"] - h[f"att_{r}"] * ppa[r] for r in R))
            off = h.groupby("team_id").agg(lk=("lk", "sum"), poss=("poss_game", "sum"), n=("lk", "size"))
            dfn = h.groupby("opp").agg(lk=("lk", "sum"), poss=("poss_game", "sum"))
            L = (100 * off.lk / off.poss).sub(100 * dfn.lk / dfn.poss, fill_value=0.0).where(off.n >= 5, 0.0)
            out.append(pd.DataFrame({"game_id": day.game_id.to_numpy(),
                                     "Lh": day.home.map(L).fillna(0.0).to_numpy(), "La": day.away.map(L).fillna(0.0).to_numpy()}))
    F = pd.concat(out, ignore_index=True)
    P = base((2022, 2023, 2024, 2025)).merge(F, on="game_id", how="left").fillna({"Lh": 0.0, "La": 0.0})
    P["x"] = P.Lh - P.La; P["res"] = (P.home_pts - P.away_pts) - (P.exp_home - P.exp_away)
    e = P[P.season.isin([2022, 2023])]
    beta = float((e.x * e.res).sum() / (e.x ** 2).sum())
    se = float(np.sqrt(((e.res - beta * e.x) ** 2).sum() / (len(e) - 1) / (e.x ** 2).sum()))
    P["exp_home"], P["exp_away"] = P.exp_home + beta * P.x / 2, P.exp_away - beta * P.x / 2
    save_pred(P, "t3")
    rep = {"beta": beta, "se": se, "n_est": int(len(e)), "x_sd_by_season": P.groupby("season").x.std().round(3).to_dict(),
           "x_nonzero_share": P.assign(nz=P.x != 0).groupby("season").nz.mean().round(3).to_dict()}
    json.dump(rep, open(RES / "t3_fit.json", "w"), indent=1, default=str)
    print(json.dumps(rep, default=str))


# ------------------------------------------------------------------------------------------------------------ T2R
def t2r():
    F = pd.read_parquet(W / f"t2r_feat{SFX}.parquet")
    P = base((2024, 2025))
    for side in ("home", "away"):
        P = P.merge(F.rename(columns={"team_id": side, "O": f"O_{side}", "X": f"X_{side}", "n_abs": f"n_{side}"}), on=["game_id", side], how="left")
    P = P.fillna({"O_home": 0.0, "O_away": 0.0, "X_home": 0.0, "X_away": 0.0})
    def stack(Q):
        y = np.concatenate([Q.home_pts - Q.exp_home, Q.away_pts - Q.exp_away])
        X = np.column_stack([-np.concatenate([Q.O_home, Q.O_away]), -np.concatenate([Q.X_away, Q.X_home])])
        return y, X
    e = P[P.season == 2024]
    y, X = stack(e)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ beta; se = np.sqrt(np.diag(np.linalg.inv(X.T @ X) * float(r @ r) / (len(y) - 2)))
    a_o, a_d = beta
    P["exp_home"] = P.exp_home - a_o * P.O_home - a_d * P.X_away
    P["exp_away"] = P.exp_away - a_o * P.O_away - a_d * P.X_home
    save_pred(P, "t2r" + SFX)
    rep = {"a_o": float(a_o), "se_o": float(se[0]), "a_d": float(a_d), "se_d": float(se[1]), "n_est_games": int(len(e)),
           "team_rows_nonzero_2024": int((X != 0).any(1).sum()),
           "games_nonzero_by_season": P.assign(nz=(P.O_home != 0) | (P.O_away != 0) | (P.X_home != 0) | (P.X_away != 0)).groupby("season").nz.sum().to_dict()}
    json.dump(rep, open(RES / f"t2r_fit{SFX}.json", "w"), indent=1, default=str)
    print(json.dumps(rep, default=str))


# ------------------------------------------------------------------------------------------------------------ TR
def tr_walk(season):
    G = games()
    chain = T.BT.prior_chain(G[G.season <= 2026], T.RP["prior_chain_first_season"], 2026, T.rp)
    pri = T.GF.prior(2027) if season == 2027 else chain[season]
    p = T.walk(G[G.season == season], pri, lambda g, cut, pr: T.fit_robust(g, cut, pr, T.rp, 8.0))
    p.to_parquet(W / f"t1_nu8_{season}.parquet", index=False)
    print("t1_nu8", season, len(p))


def tr():
    rob = pd.concat([pd.read_parquet(f) for f in sorted(W.glob("t1_nu8_*.parquet"))], ignore_index=True)
    inc = T.inc_all()
    d = inc.merge(rob, on="game_id", suffixes=("_i", "_r"))
    tot = d.exp_home_r + d.exp_away_r; mar = d.exp_home_i - d.exp_away_i
    pd.DataFrame({"game_id": d.game_id, "exp_home": (tot + mar) / 2, "exp_away": (tot - mar) / 2}).to_parquet(W / "tr.parquet", index=False)
    print("tr", len(d))


# ------------------------------------------------------------------------------------------------------------ screen
def screen(tag, subset=None):
    G = games()[["game_id", "season", "game_date_et", "home_pts", "away_pts"]]
    a = T.inc_all().merge(G, on="game_id")
    b = pd.read_parquet(W / f"{tag}.parquet")
    d = a.merge(b, on="game_id", suffixes=("_i", "_c"))
    if subset is not None:
        d = d[d.game_id.isin(subset)]
    ym, yt = d.home_pts - d.away_pts, d.home_pts + d.away_pts
    dm = (ym - (d.exp_home_c - d.exp_away_c)) ** 2 - (ym - (d.exp_home_i - d.exp_away_i)) ** 2
    dt = (yt - (d.exp_home_c + d.exp_away_c)) ** 2 - (yt - (d.exp_home_i + d.exp_away_i)) ** 2
    out = {"tag": tag + ("_affected" if subset is not None else "")}
    for s in (2022, 2023, 2024, 2025, 2026, 2027):
        k = (d.season == s).to_numpy()
        if k.sum() < 30:
            continue
        days = d.loc[k, "game_date_et"].dt.date.astype(str).to_numpy()
        out[str(s)] = {"dseM": T.boot(days, dm[k].to_numpy()), "dseT": T.boot(days, dt[k].to_numpy())}
    json.dump(out, open(RES / f"screen_{out['tag']}.json", "w"), indent=1)
    print(json.dumps({s: {m: [round(v[m]["d"], 3), round(v[m]["lo"], 3), round(v[m]["hi"], 3), v[m]["n"]] for m in ("dseM", "dseT")}
                      for s, v in out.items() if s != "tag"}))


if __name__ == "__main__":
    c = sys.argv[1]
    if c == "tr_walk":
        tr_walk(int(sys.argv[2]))
    elif c == "screen":
        tag = sys.argv[2]
        screen(tag)
        if (W / f"{tag}_affected.parquet").exists():
            aff = pd.read_parquet(W / f"{tag}_affected.parquet")
            screen(tag, set(aff.game_id[aff.affected]))
    elif c.endswith("_a1"):
        SHARE, SFX = 0.075, "_a1"
        globals()[c[:-3]]()
    else:
        globals()[c]()
