# Estimation-season-only (2022-23) diagnostic: is the incumbent margin over-separated at neutral sites?
import pandas as pd, numpy as np, pyarrow.parquet as pq
W="/var/lib/sports-models/cbb-originator/qa/s12-20261201/gsp/work/"
g=pd.read_parquet(W+"games_hist.parquet"); print(g.columns.tolist()[:40], len(g))
i=pd.read_parquet(W+"inc_hist.parquet")
d=i.merge(g,on="game_id"); d=d[d.season.isin([2022,2023])].copy()
d["mu"]=d.exp_home-d.exp_away; d["M"]=d.home_pts-d.away_pts
print("n est",len(d), d.groupby("season").size().to_dict())
def mz(x):
    X=np.column_stack([np.ones(len(x)),x.mu]); c=np.linalg.lstsq(X,x.M,rcond=None)[0]
    r=x.M-x.mu; return dict(n=len(x),alpha=round(c[0],2),beta=round(c[1],3),bias=round(r.mean(),2),rmse=round(np.sqrt((r**2).mean()),2))
for s in [2022,2023]:
    x=d[d.season==s]
    print(s,"neutral",mz(x[x.neutral==True]),"home",mz(x[x.neutral!=True]))
    # neutral: mismatch terciles
    xn=x[x.neutral==True]; q=xn.mu.abs().quantile([1/3,2/3]).to_numpy()
    for lab,m in {"low":xn.mu.abs()<=q[0],"mid":(xn.mu.abs()>q[0])&(xn.mu.abs()<=q[1]),"high":xn.mu.abs()>q[1]}.items():
        print("   neutral",lab,mz(xn[m]))
# early season (first 30 days of season) vs later
d["day"]=(pd.to_datetime(d.game_date_et)-d.groupby("season").game_date_et.transform(lambda s:pd.to_datetime(s).min())).dt.days
for s in [2022,2023]:
    x=d[d.season==s]; print(s,"early<=21d",mz(x[x.day<=21]),"later",mz(x[x.day>21]))
    print(s,"early neutral",mz(x[(x.day<=21)&(x.neutral==True)]),"early home",mz(x[(x.day<=21)&(x.neutral!=True)]))
