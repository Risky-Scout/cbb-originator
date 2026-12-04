import json
R=json.load(open("mrd/mrd_p0_results.json"))
def f(d):
    return "%+.4f[%+.4f,%+.4f]"%(d["point"],d["lo"],d["hi"]) if isinstance(d,dict) and "point" in d else str(d)
G=R["game"]; print("AUTH",{k:v for k,v in G["authentication"].items() if k!="books"})
for k,b in G["full_population"].items():
    s=b["same_time"]; c=b["model"]["calibration"]; ck=b["market"]["calibration"]
    line="FULL %-22s n=%6d dB=%s calM=%.2f calK=%.2f"%(k,s["n"],f(s["d_brier"]),c["slope"],ck["slope"])
    if "attribution" in b:
        a=b["attribution"]; e=a["encompassing"]
        line+=" bias=%+.4f disp=%+.4f info=%s wM=%.2f%s wK=%.2f"%(a["mean_bias"]["point"],a["dispersion_slope"]["point"],f(a["information_resolution"]),e["w_model"],[round(x,2) for x in e["w_model_ci"]],e["w_market"])
    print(line)
for lab,sub in G["by_release"].items():
    for k,b in sub.items(): print("REL",lab[:12],k,b["same_time"]["n"],f(b["same_time"]["d_brier"]),"spread",round(b["dispersion"]["logit_model_on_market_slope"],2),"calM",round(b["dispersion"]["model_cal_slope"],2))
for k,b in G.get("official_best_per_market",{}).items(): print("OFF",k,b["n"],f(b["d_brier"]))
for k,b in G.get("closing_population",{}).items(): print("CLOSE",k,b["n"],f(b["d_brier"]))
for k,b in G.get("same_contract_closing",{}).items(): print("SAMECLOSE",k,b["model_vs_close"]["n"],f(b["model_vs_close"]["d_brier"]),"mkt_vs_close",f(b["sametime_vs_close"]["d_brier"]))
print(json.dumps(R["margin_total"],default=str)[:3500])
print(json.dumps(R["counterfactual"],default=str)[:2500])
