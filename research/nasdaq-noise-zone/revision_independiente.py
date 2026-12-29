# reimplementación independiente de V1 (sin usar probar.py), con retraso opcional de ejecución
import pandas as pd,numpy as np,sys
d=pd.read_pickle('/root/m/QQQ-sip-1min.pkl');d=d[d.t<'2026-11-28'];m=d.t.dt.hour*60+d.t.dt.minute;d=d.assign(m=m,day=d.t.dt.normalize().dt.tz_localize(None))
import pandas_market_calendars as mc
cal=mc.get_calendar('NYSE').schedule('2016-01-01','2026-11-27',tz='America/New_York');end=(cal.market_close.dt.hour*60+cal.market_close.dt.minute);end.index=end.index.tz_localize(None)
d['end']=d.day.map(end);d=d[(d.m>=570)&(d.m<d.end)]
O,H,L,C,V=[d.pivot(index='day',columns='m',values=k) for k in 'ohlcv'];V=V.fillna(0);Cf=C.ffill(axis=1)
vw=(((H+L+C)/3).fillna(0)*V).cumsum(axis=1)/V.cumsum(axis=1);op=O.bfill(axis=1).iloc[:,0];cl=pd.Series({k:C.loc[k].dropna().iloc[-1] for k in C.index});pc=cl.shift()
D=list(range(600,931,30));mv=pd.DataFrame({t:(Cf[t-1]/op-1).abs().where(t<end.reindex(op.index)) for t in D});nz=mv.rolling(14,min_periods=5).mean().shift()
def go(delay=0):
    R=[]
    for i,day in enumerate(op.index):
        if i<14:continue
        hi0,lo0=max(op[day],pc[day]),min(op[day],pc[day]);p=0;E=end[day];oo=O.loc[day].bfill()
        for t in D:
            if t>=E:break
            x=Cf.at[day,t-1];w=vw.at[day,t-1];u=max(hi0*(1+nz.at[day,t]),w);b=min(lo0*(1-nz.at[day,t]),w);tgt=1 if x>u else -1 if x<b else 0
            if tgt!=p:
                f=oo[t+delay]
                if p:R.append((day,p,pe,f))
                p,pe=tgt,f
        if p:R.append((day,p,pe,cl[day]))
    r=pd.DataFrame(R,columns='day s a b'.split());r['g']=1500*r.s*(r.b/r.a-1);r['n']=r.g-1500*np.maximum(2e-4,.02/r.a);return r
r=go();x=pd.read_csv('/mnt/project-files/nasdaq-minuto/resultados/QQQ-operaciones.csv',parse_dates=['dia']);x=x[x.version=='V1']
a=r.groupby('day').n.sum();b=x.groupby('dia').neto.sum();df=a.sub(b,fill_value=0);df=df[df.abs()>.01];print(df)
for y in df.index:print(r[r.day==y].to_string(),'\n',x[x.dia==y][['entrada','salida','lado','precio_entrada','precio_salida','neto']].to_string(),C.loc[y].notna().sum())
