import json
R=json.load(open("mrd/mrd_p0_results.json"))
def f(d):
    return "%+.4f[%+.4f,%+.4f]"%(d["point"],d["lo"],d["hi"]) if isinstance(d,dict) and "point" in d else str(d)
P=R["player"]
print({k:P["authentication"][k] for k in ["prediction_after_quote","prediction_before_cutoff","close_missing","push_probability_nonzero"]})
print("official_actionable",P["official_actionable"]); print("cbb_performance rows",P["official_cbb_performance_rows"])
for pop in ["PRODUCTION_DAILY_FIT","CURRENT_SPEC_0f82c51_f6f0937","REFERENCE_FROZEN_OPENING_ARTIFACTS"]:
    for st,b in P[pop].items():
        if "same_time" not in b: continue
        a=b["attribution"]; e=a["encompassing"]
        print(pop[:8],st,b["same_time"]["n"],"dB",f(b["same_time"]["d_brier"]),"bias",f(a["mean_bias"]),"disp",f(a["dispersion_slope"]),"info",f(a["information_resolution"]),"wM %.2f%s wK %.2f%s"%(e["w_model"],[round(x,2) for x in e["w_model_ci"]],e["w_market"],[round(x,2) for x in e["w_market_ci"]]))
        if "closing" in b: print("   close",f(b["closing"]["d_brier"]),"n",b["closing"]["n"])
        d=b.get("distribution");
        if d: print("   dist pit_mean %.3f pit_var %.4f(0.0833) meanerr_pmf %+.2f proj %+.2f line %+.2f"%(d["pit_mean"],d["pit_var"],d["mean_error_pmf"],d["mean_error_projection"],d["line_error"]))
        mi=b["mean_information"]; print("   mean_info slope %.2f corr %.2f const %+.2f"%(mi["slope_projection_minus_line"],mi["corr"],mi["const"]))
        if "minutes_rate" in b:
            m=b["minutes_rate"]; print("   minutes: var_tot %.2f var_min %.2f var_rate %.2f mae_min %.2f err_tot %+.2f err_min %+.2f dB_smallmin %s dB_largemin %s"%(m["var_total"],m["var_minutes_part"],m["var_rate_part"],m["minutes_mae"],m["mean_err_total"],m["mean_err_minutes"],f(m["d_brier_small_minutes_err"]),f(m["d_brier_large_minutes_err"])))
        st_=b.get("staleness",{}); print("   close_toward_model",st_.get("close_moved_toward_model_rate"),st_.get("close_moved_rows"))
