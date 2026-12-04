import json
R=json.load(open("mrd/mrd_p0_results.json"))
def f(d):
    return "%+.4f[%+.4f,%+.4f]"%(d["point"],d["lo"],d["hi"]) if isinstance(d,dict) and "point" in d else str(d)
C=R["counterfactual"]
for mt,v in C.items():
    if not isinstance(v,dict): print(mt,str(v)[:300]); continue
    for arm,b in v.items():
        if isinstance(b,dict) and "vs_incumbent" in b:
            print(mt,arm,"n",b["vs_incumbent"]["n"],"vsInc",f(b["vs_incumbent"]["d_brier"]),"vsMkt",f(b["vs_market"]["d_brier"]))
        else: print(mt,arm,str(b)[:300])
M=R["margin_total"]
for tgt in M:
    if not isinstance(M[tgt],dict): print(tgt,str(M[tgt])[:200]); continue
    x=M[tgt]
    print("==",tgt,{k:(round(x[k]["beta"],3),round(x[k]["alpha"],2),round(x[k]["rmse"],2)) for k in ["model","market_sametime","market_close"] if k in x})
    if "d_sq_error_model_minus_market" in x: print("  dSE",f(x["d_sq_error_model_minus_market"]),"enc",{k:x["encompassing"][k] for k in ["w_model","w_market"]},"std",x.get("standardized"))
    for s,b in x.get("strata",{}).items():
        print("  ",s,b["n"],"bM %.2f bK %.2f zvar %.2f gap %.2f fav %s"%(b["mz_model"]["beta"],b["mz_market"]["beta"],b["z_var_model"],b["rmse_gap"],round(b.get("fav_overrating") or 0,2)))
