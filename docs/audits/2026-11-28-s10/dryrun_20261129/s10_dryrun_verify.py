"""Read-only comparison of the sandboxed 25b3a72-lineage replay (486dc34) with live 7d160b1 outputs of 2026-11-29."""
import glob, json, os, re, sys, zipfile
import pandas as pd

B = "/var/lib/sports-models/cbb-originator"; Q = f"{B}/qa/s10-dryrun-20261129"
D = "2026-11-29"; MD = "11_29_2026"
ROOTS = {"live": (f"{B}/prod", f"{B}/exports"), "dry": (f"{Q}/prod", f"{Q}/exports")}
out = {}


def xlsx_sheets(p):
    with zipfile.ZipFile(p) as z:
        wb = z.read("xl/workbook.xml").decode()
        return re.findall(r'<sheet [^>]*name="([^"]+)"', wb)


def xlsx_header(p, sheet_idx=1):
    with zipfile.ZipFile(p) as z:
        ss = re.findall(r"<si>(.*?)</si>", z.read("xl/sharedStrings.xml").decode(), re.S) if "xl/sharedStrings.xml" in z.namelist() else []
        ss = [re.sub(r"<[^>]+>", "", s) for s in ss]
        x = z.read(f"xl/worksheets/sheet{sheet_idx}.xml").decode()
        row = re.search(r"<row [^>]*>(.*?)</row>", x, re.S).group(1)
        cells = re.findall(r'<c [^>]*?(?:t="(\w+)")?[^>]*>(?:<v>([^<]*)</v>|<is><t>([^<]*)</t></is>)', row)
        return [ss[int(v)] if t == "s" else (v or s2) for t, v, s2 in cells]


for k, (prod, exp) in ROOTS.items():
    r = {}
    idx = [json.loads(l) for l in open(f"{prod}/ops/forecasts/index.jsonl") if l.strip()]
    ini = [x for x in idx if x.get("slate_date") == D and x.get("window") == "INITIAL_0700"]
    i0 = ini[0]
    r["initial"] = {kk: i0.get(kk) for kk in ("snapshot_id", "model_version", "availability_source", "rotowire_refresh",
                                               "model_source_status", "pmfs_persisted", "status")}
    r["initial"]["games"] = len(i0.get("games") or [])
    snap = f"{prod}/ops/forecasts/{D}/{i0['snapshot_id']}"
    sj = json.load(open(f"{snap}/snapshot.json"))
    flat = json.dumps(sj)
    r["engine_ids"] = sorted(set(re.findall(r"JM1_FINAL[^\"]*#[0-9a-f]{12}", flat)))
    r["game_model"] = sorted(set(re.findall(r"cbb-game-model-[0-9.]+", flat + open(f"{snap}/game_forecast.json").read())))
    pm = pd.read_parquet(f"{snap}/pmfs.parquet")
    r["player_pmfs"] = {"rows": len(pm), "cols": len(pm.columns)}
    gp = pd.read_parquet(f"{snap}/game_pmfs.parquet")
    r["game_pmfs"] = {"rows": len(gp), "cols": sorted(gp.columns)[:40]}
    gf = json.load(open(f"{snap}/game_forecast.json"))
    rows = gf.get("rows") or gf.get("games") or []
    r["game_forecast_keys"] = sorted(rows[0].keys()) if rows and isinstance(rows[0], dict) else sorted(gf.keys())
    fp = pd.read_parquet(f"{snap}/forecast_players.parquet")
    r["forecast_players"] = {"rows": len(fp), "games": int(fp["game_id"].nunique()) if "game_id" in fp else None,
                             "avail_cols": [c for c in fp.columns if re.search(r"avail|rotowire|p_play|status", c, re.I)][:20]}
    for c in ("p_play_shadow_s10", "p_play"):
        if c in fp:
            r["forecast_players"][c + "_mean"] = round(float(fp[c].mean()), 4)
    e = f"{exp}/{D}"
    files = sorted(os.listdir(e))
    r["export_files"] = files
    wb = {}
    for f in files:
        if f.endswith(".xlsx"):
            p = f"{e}/{f}"
            wb[f] = {"sheets": xlsx_sheets(p), "header1": xlsx_header(p, 1)[:60]}
    r["workbooks"] = wb
    rec = {}
    for f in files:
        if f.endswith("_receipt.json"):
            j = json.load(open(f"{e}/{f}"))
            rec[f] = {kk: j.get(kk) for kk in ("status", "rows", "GRADE_STATUS", "graded_slate_date", "PERFORMANCE_STATUS",
                                                "rows_with_valid_market", "duplicate_keys") if kk in j}
    r["receipts"] = rec
    pub = f"{e}/public"
    if os.path.isdir(pub):
        pj = json.load(open(f"{pub}/cbb_public_v1.json")); qa = json.load(open(f"{pub}/qa_receipt.json"))
        r["public"] = {"contract": pj.get("contract"), "actionability_validated": pj.get("actionability_validated"),
                       "tabs": {t: len(v) for t, v in pj["tabs"].items()},
                       "game_fields": sorted(pj["tabs"]["Game Lines & Totals"][0].keys()) if pj["tabs"]["Game Lines & Totals"] else [],
                       "prop_fields": sorted(pj["tabs"]["Player Props"][0].keys()) if pj["tabs"]["Player Props"] else [],
                       "qa": qa.get("WIZARDOFODDS_ROW_QA"), "mismatches": len(qa.get("mismatches") or [])}
    pr = json.load(open(f"{prod}/ops/morning/{D}/progress.json"))
    r["morning"] = {s: (pr[s]["STATUS"], pr[s].get("ATTEMPTS"), pr[s].get("SYSTEMD_MEMORY_PEAK_BYTES"))
                    for s in ("PREP", "FEATURE_WARMUP", "WALK_FORWARD", "INITIAL_FORECAST", "EXPORTS", "HEALTH")}
    r["morning"]["MORNING_COMPLETE"] = pr.get("MORNING_COMPLETE")
    out[k] = r

L, Dd = out["live"], out["dry"]
cmp = {"same_export_files": L["export_files"] == Dd["export_files"],
       "same_workbook_sheets": {f: L["workbooks"].get(f, {}).get("sheets") == v["sheets"] for f, v in Dd["workbooks"].items()},
       "same_workbook_headers": {f: L["workbooks"].get(f, {}).get("header1") == v["header1"] for f, v in Dd["workbooks"].items()},
       "same_public_fields": (L.get("public", {}).get("game_fields") == Dd.get("public", {}).get("game_fields")
                              and L.get("public", {}).get("prop_fields") == Dd.get("public", {}).get("prop_fields")),
       "same_initial_games": L["initial"]["games"] == Dd["initial"]["games"]}
print(json.dumps({"live": L, "dry": Dd, "compare": cmp}, indent=1, default=str))
