"""S14 P5 arm on the unchanged S12 harness (research only). Run with cwd = qa/s12-20261201 (harness ROOT = "."), which is
read-only; all S14 outputs go to S14_WORK / S14_RES.

    s14_sim.py crncheck            25 games of R_RD re-simulated == eval_F2025_R_RD (max abs diff < 1e-6) else exit
    s14_sim.py sim K N             P5 on F2025 game chunk K of N -> WORK/eval_F2025_P5.partK.parquet
    s14_sim.py merge N             parts -> WORK/eval_F2025_P5.parquet (identical row order to a full sim)
    s14_sim.py report              S12 report(F2025, P5, R_RD) -> RES/cmp_F2025_P5_vs_R_RD.json
"""
import json, os, sys
from pathlib import Path
import numpy as np, pandas as pd
import s12_harness as S

S.WORK = Path(os.environ["S14_WORK"]); S.RES = Path(os.environ["S14_RES"])
SEASON = "F2025"
KEYS = ["game_id", "team_id", "player_id"]
_arm = S.arm_table


def arm_table(d, arm, fp):
    if arm != "P5":
        return _arm(d, arm, fp)
    T, mus = _arm(d, "R_RD", fp)
    f = d[KEYS].merge(pd.read_parquet(S.WORK / "p5_factor_F2025.parquet"), on=KEYS, how="left", validate="one_to_one")
    assert len(f) == len(d)
    mus["PTS"] = mus["PTS"] * f["p5_fP"].fillna(1.0).to_numpy()
    mus["FG3M"] = mus["FG3M"] * f["p5_f3"].fillna(1.0).to_numpy()
    return T, mus


S.arm_table = arm_table


def games():
    return sorted(pd.read_parquet(S.WORK / f"rows12_{SEASON}.parquet", columns=["game_id"])["game_id"].unique())


def crncheck():
    base = pd.read_parquet(S.WORK / f"eval_{SEASON}_R_RD.parquet")
    g = games(); g = g[::max(1, len(g) // 25)][:25]
    e = S.sim("R_RD", SEASON, set(g))
    b = e[KEYS].merge(base, on=KEYS, how="left")
    diff = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - b[c].to_numpy(float)))) for c in ["Ecm", "crps_c", "crps_u", "ll", "PTS", "PRA", "FG3M"]}
    res = {"season": SEASON, "baseline": "eval_F2025_R_RD", "games": len(g), "rows": int(len(e)), "max_abs_diff": diff}
    json.dump(res, open(S.RES / "crncheck_F2025_R_RD.json", "w"), indent=1)
    print(json.dumps(res), flush=True)
    if max(diff.values()) >= 1e-6:
        raise SystemExit("CRN_MISMATCH")


def sim(k, n):
    g = games(); part = set(np.array_split(np.array(g, dtype=object), n)[k])
    e = S.sim("P5", SEASON, part)
    e.to_parquet(S.WORK / f"eval_{SEASON}_P5.part{k}.parquet", index=False)
    print("part", k, len(e), flush=True)


def merge(n):
    e = pd.concat([pd.read_parquet(S.WORK / f"eval_{SEASON}_P5.part{k}.parquet") for k in range(n)], ignore_index=True)
    base = pd.read_parquet(S.WORK / f"eval_{SEASON}_R_RD.parquet", columns=KEYS)
    assert len(e) == len(base) and (e[KEYS].values == base[KEYS].values).all(), "row order differs from R_RD evaluation"
    unchanged = {c: float(np.nanmax(np.abs(e[c].to_numpy(float) - pd.read_parquet(S.WORK / f"eval_{SEASON}_R_RD.parquet", columns=[c])[c].to_numpy(float))))
                 for c in ["Ecm", "crps_c", "crps_u", "ll", "REB", "AST", "STL", "BLK", "TOV", "RA", "STOCKS"]}
    e.to_parquet(S.WORK / f"eval_{SEASON}_P5.parquet", index=False)
    json.dump({"rows": len(e), "unchanged_max_abs_diff": unchanged}, open(S.RES / "merge_F2025_P5.json", "w"), indent=1)
    print("merged", len(e), json.dumps(unchanged), flush=True)
    for k in range(n):
        (S.WORK / f"eval_{SEASON}_P5.part{k}.parquet").unlink()


if __name__ == "__main__":
    c = sys.argv[1]
    {"crncheck": crncheck, "sim": lambda: sim(int(sys.argv[2]), int(sys.argv[3])), "merge": lambda: merge(int(sys.argv[2])),
     "report": lambda: S.report(SEASON, "P5", "R_RD")}[c]()
