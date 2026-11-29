"""S10 Checkpoint B / Gate 5 D5_PHI (PROTOCOL_CHECKPOINT_B.json gate5): per-stat NB dispersion multiplier on the M1_RAW
champion. Reuses s10_harness.sim unchanged except stat_block (replaced to score every multiplier in one pass; the base
multiplier 1.0 reproduces the harness stat CRPS exactly).
    ckb_gate5.py sim F2025            -> CKB/g5_F2025.parquet   (base stats x multipliers)
    ckb_gate5.py sim F2026 ADOPT_JSON -> CKB/g5_F2026.parquet   (+ combos at base and at the selected vector, P0 PTS)
    ckb_gate5.py select               -> results/ckb_gate5_select.json  (argmin F2025)
    ckb_gate5.py report               -> results/ckb_gate5.json (accept per stat, combo protection, PTS zero mass)
"""
import importlib.util, json, sys
from pathlib import Path
import numpy as np, pandas as pd

spec = importlib.util.spec_from_file_location("H", "docs/audits/2026-11-28-s10/scripts/s10_harness.py")
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
CKB = H.WORK / "ckb"; RES = H.RES
MULTS = (0.5, 0.7, 0.85, 1.0, 1.2, 1.5, 2.0)
SEL = None                                     # {stat: multiplier} for the F2026 pass


def stat_block(M, mu, anchor, yst):
    n = M.shape[1]
    idx = np.clip(np.round(M / 0.5).astype(int), 0, len(H.GRID) - 1)
    W = np.stack([np.bincount(idx[:, j], minlength=len(H.GRID)) for j in range(n)]).astype(float)
    W /= W.sum(1, keepdims=True)
    used = W.sum(0) > 0
    g, Wu = H.GRID[used], W[:, used]
    ratio = np.maximum(g, 1.0)[None, :] / np.maximum(anchor, 1e-6)[:, None]
    out, pm_base, pm_sel = {}, {}, {}
    for si, s in enumerate(H.ST):
        lam = mu[:, si, None] * ratio ** H.BETA[si]
        for m in MULTS:
            pm = H.nb_pmf(lam, H.PHI[si] * m)
            mix = np.einsum("ng,ngk->nk", Wu, pm)
            out[f"{s}@{m}"] = H.crps_pmf(mix, yst[s])
            if m == 1.0:
                pm_base[s] = pm; out[f"{s}_P0@1.0"] = mix[:, 0]
            if SEL is not None and m == SEL[s]:
                pm_sel[s] = pm; out[f"{s}_P0@sel"] = mix[:, 0]
    for tag, pmd in (("base", pm_base), ("sel", pm_sel)):
        if len(pmd) < len(H.ST):
            continue
        fft = {s: np.fft.rfft(pmd[s], H.NFFT, axis=-1) for s in H.ST}
        for c, parts in H.COMBOS.items():
            f = fft[parts[0]]
            for p_ in parts[1:]:
                f = f * fft[p_]
            out[f"{c}@{tag}"] = H.crps_pmf(np.einsum("ng,ngk->nk", Wu, np.clip(np.fft.irfft(f, H.NFFT, axis=-1), 0, None)), yst[c])
    out["y_PTS0"] = (yst["PTS"] == 0).astype(float)
    out["PTS_mu_proj"] = mu[:, 0]
    return out


def boot(v, gid):
    g = pd.factorize(gid)[0]; G = g.max() + 1
    W = np.random.default_rng(H.SEED).multinomial(G, np.full(G, 1 / G), size=H.B).astype(float)
    bb = (W @ np.bincount(g, v, G)) / (W @ np.bincount(g, minlength=G))
    return [float(v.mean()), float(np.quantile(bb, .025)), float(np.quantile(bb, .975))]


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "sim":
        season = sys.argv[2]
        if len(sys.argv) > 3:
            SEL = json.load(open(sys.argv[3]))["selected"]
        H.stat_block = stat_block
        G5 = CKB / "g5"; G5.mkdir(parents=True, exist_ok=True)   # never write into s10_work (Checkpoint A evidence)
        if not (G5 / "rows.parquet").exists():
            (G5 / "rows.parquet").symlink_to((H.WORK / "rows.parquet").resolve())
        H.WORK = G5
        H.sim("M1_RAW", season)
        (G5 / f"eval_{season}_M1_RAW.parquet").rename(CKB / f"g5_{season}.parquet")
        raise SystemExit(0)
    if cmd == "select":
        e = pd.read_parquet(CKB / "g5_F2025.parquet")
        sel, tab = {}, {}
        for s in H.ST:
            v = {m: float(e[f"{s}@{m}"].mean()) for m in MULTS}
            sel[s] = min(v, key=v.get); tab[s] = v
        json.dump({"selected": sel, "F2025_mean_crps": tab, "phi_sealed": dict(zip(H.ST, H.PHI.tolist()))}, open(RES / "ckb_gate5_select.json", "w"), indent=1)
        print(sel)
    if cmd == "report":
        selp = Path(sys.argv[2]) if len(sys.argv) > 2 else RES / "ckb_gate5_select.json"
        sel = json.load(open(selp))["selected"]
        e = pd.read_parquet(CKB / "g5_F2026.parquet"); e = e[e["PTS@1.0"].notna()]
        gid = e["game_id"].to_numpy(); r = {"selected_F2025": sel, "rows_played_F2026": int(len(e)), "per_stat": {}, "combos": {}}
        adopt = {}
        for s in H.ST:
            d = boot((e[f"{s}@{sel[s]}"] - e[f"{s}@1.0"]).to_numpy(), gid)
            ok = sel[s] != 1.0 and d[2] < 0
            adopt[s] = sel[s] if ok else 1.0
            r["per_stat"][s] = {"m": sel[s], "base": float(e[f"{s}@1.0"].mean()), "delta": d, "ADOPT": bool(ok)}
        for c in H.COMBOS:
            base = float(e[f"{c}@base"].mean()); d = boot((e[f"{c}@sel"] - e[f"{c}@base"]).to_numpy(), gid)
            r["combos"][c] = {"base": base, "delta_sel_vs_base": d, "protect_ok": bool(d[2] <= 0.005 * base)}
        r["adopted"] = adopt
        r["combo_protection_note"] = "combos scored at the full F2025-selected vector; if a stat is not adopted the combo check is conservative for that stat"
        b = pd.cut(e["PTS_mu_proj"], [0, 2, 4, 6, 9, 13, 99])
        r["PTS_zero_mass_by_projected_PTS"] = e.groupby(b, observed=True).agg(n=("y_PTS0", "size"), realized_P0=("y_PTS0", "mean"),
            forecast_P0_base=("PTS_P0@1.0", "mean"), forecast_P0_sel=("PTS_P0@sel", "mean")).reset_index().astype({"PTS_mu_proj": str}).to_dict("records")
        r["ACCEPT_GATE5"] = any(v["ADOPT"] for v in r["per_stat"].values()) and all(v["protect_ok"] for v in r["combos"].values())
        json.dump(r, open(RES / ("ckb_gate5.json" if len(sys.argv) <= 2 else f"ckb_gate5_report_{selp.stem.split('_')[-1]}.json"), "w"), indent=1)
        print(json.dumps({k: r[k] for k in ("adopted", "ACCEPT_GATE5")}), {s: (v["m"], [round(x, 5) for x in v["delta"]]) for s, v in r["per_stat"].items()})
        print({c: [round(x, 5) for x in v["delta_sel_vs_base"]] + [v["protect_ok"]] for c, v in r["combos"].items()})
        print(pd.DataFrame(r["PTS_zero_mass_by_projected_PTS"]).to_string())
