from data import load
import pandas as pd
import numpy as np
from scipy.stats import norm
import json, hashlib, sys
from pathlib import Path

config=json.loads(Path('campaign.json').read_text())
df, periods, hashes=load(sys.argv[1])
if hashes!=config['hashes'] or hashlib.sha256(Path('protocol.md').read_bytes()).hexdigest()!=config['protocol_sha256']:
    raise ValueError('数据或协议已改变')
wide=df.pivot(index='datetime',columns='vt_symbol')
o,h,l,c,v,a=[wide[k] for k in 'open high low close volume turnover'.split()]
member=pd.DataFrame(False,index=c.index,columns=c.columns)
for sym,windows in periods.items():
    for start,end in windows:
        member.loc[start:end,sym]=True
valid=(v>0)&(l>0)&(h>=o)&(h>=c)&(l<=o)&(l<=c)
price=c.where(valid)
prev=price.shift()
g=(o/prev-1).where(valid)
r=price/o-1
amp=(h-l)/prev
lag=lambda x,n:x.shift().rolling(n).mean()
same=sum(((g*g.shift(k)>0)*1.).where(g.shift(k).notna()) for k in range(1,6))/5
pos=(price-l)/(h-l)
def factors():
    yield g
    yield g/g.shift().rolling(20).std()
    yield g-lag(g,20)
    yield g.rolling(3).sum()
    yield g.rolling(10).sum()
    yield np.sign(g).rolling(5).sum()
    yield g*same
    mom=prev/price.shift(6)-1
    yield (g*(g*mom>0)).where(mom.notna())
    yield g*(g*r>0)
    yield g*(((g>0)&(l>prev))|((g<0)&(h<prev)))
    yield g*((price-prev)/(o-prev)).clip(0,1).mask(g==0,0)
    yield g*(v/lag(v,20)).clip(0,3)
    yield g*(lag(amp,20)/lag(amp,5)).clip(upper=3)
    yield ((o-h.shift()).clip(lower=0)+(o-l.shift()).clip(upper=0))/prev
    yield g*pos.where(g>0,1-pos)
    yield (g-r).rolling(5).mean()

def hac(x):
    x=np.asarray(x.dropna())
    n=len(x)
    y=x-x.mean()
    var=y@y+2*sum((1-k/6)*(y[k:]@y[:-k]) for k in range(1,6))
    se=np.sqrt(max(var,0))/n
    return [float(x.mean()),float(x.mean()-1.96*se),float(x.mean()+1.96*se),float(norm.sf(x.mean()/se))]

segments=[('训练','2008','2016'),('验证','2017','2018'),('测试','2019','2020-08'),('复核','2020-09','2023')]
label=price.shift(-3)/price.shift(-1)-1
def evaluate(x,start,end):
    x=x.loc[start:end].iloc[:-3]
    y=label.loc[x.index].where(x.notna())
    x=x.where(y.notna())
    ic=x.rank(axis=1).corrwith(y.rank(axis=1),axis=1).where(x.count(axis=1)>=100).dropna()
    return dict(days=len(ic),n=int(x.count().sum()),rankIC=hac(ic),rankIR=float(ic.mean()/ic.std()),IC=float(x.corrwith(y,axis=1).loc[ic.index].mean()))

scores={}
ranks=[]
pairs=[]
best=-1
for i,x in enumerate(factors(),1):
    key=f'F{i:02}'
    x=x.where(member & g.notna() & np.isfinite(x))
    scores[key]={name:evaluate(x,s,e) for name,s,e in segments[:2]}
    t=x.loc['2008':'2016'].rank(axis=1).to_numpy(dtype='float32')
    t-=np.nanmean(t,axis=1,keepdims=True)
    t/=np.sqrt(np.nansum(t*t,axis=1,keepdims=True))
    for j,b in enumerate(ranks,1):
        common=np.isfinite(t)&np.isfinite(b)
        corr=np.nanmean(np.where(common.sum(1)>=100,np.nansum(t*b,axis=1),np.nan))
        if abs(corr)>.85:pairs.append([f'F{j:02}',key,float(corr)])
    ranks.append(t)
    value=scores[key]['训练']['rankIC'][0]
    if i==1 or value>max(best,0):
        pick,signal,best=key,x,value
    print(key,round(value,4),flush=True)
for name,s,e in segments[2:]:
    scores[pick][name]=evaluate(signal,s,e)
print('selected',pick,flush=True)

def simulate(extra):
    w=np.zeros(len(c.columns))
    nav=1.
    history=[]
    cap=lag(a,20).to_numpy()*.001/1e6
    limit=np.array([.20 if sym.startswith('688') else .10 for sym in c])
    growth=c.columns.str.startswith('300')
    returns=c.ffill().pct_change(fill_method=None).fillna(0).to_numpy()
    for name,s,e in segments[1:]:
        ids=c.index.get_indexer(c.loc[s:e].index)
        rows=[]
        for j,k in enumerate(ids):
            day=c.index[k]
            ret=returns[k]
            gross=w@ret
            nav*=1+gross
            w=w*(1+ret)/(1+gross)
            fee=turn=0.
            if j%2==1:
                ranks=signal.iloc[k-1].rank(method='first',ascending=False)
                target=(ranks<=int(ranks.count()/10)).to_numpy(dtype=float)
                if target.sum():
                    target/=target.sum()
                    band=np.where(growth & (day>=pd.Timestamp('2020-08-24')),.20,limit)
                    ok=(valid.iloc[k]&(h.iloc[k]>l.iloc[k])&(a.iloc[k]>0)).to_numpy()
                    delta=target-w
                    allowed=ok & (np.sign(delta)*ret<band-.001)
                    delta=np.where(allowed,np.sign(delta)*np.minimum(abs(delta),np.nan_to_num(cap[k])/nav),0)
                    sell=-delta.clip(max=0).sum()
                    buy=delta.clip(min=0).sum()
                    rate=(8+extra)/10000
                    cash=1-w.sum()+sell*(1-rate-.001)
                    if buy:delta[delta>0]*=np.clip(cash/(buy*(1+rate)),0,1)
                    turn=abs(delta).sum()
                    fee=rate*turn+.001*sell
                    w=(w+delta)/(1-fee)
                    nav*=1-fee
            benchmark=ret[member.iloc[k-1].to_numpy()].mean()
            rows.append([gross,(1+gross)*(1-fee)-1,benchmark,turn])
        table=pd.DataFrame(rows,columns=['gross','net','benchmark','turn'])
        result={}
        for col in table.columns[:3]:
            equity=np.r_[1,(1+table[col]).cumprod()]
            result[col]=[float(equity[-1]-1),float((equity/np.maximum.accumulate(equity)-1).min())]
        result.update(turn=float(table.turn.mean()),net_daily=hac(table.net))
        history.append([name,result])
    return dict(history)

output=dict(selected=pick,scores=scores,redundant=pairs,base=simulate(0),stress=simulate(5))
Path(sys.argv[2] if len(sys.argv)>2 else 'metrics.json').write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
