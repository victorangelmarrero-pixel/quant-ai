"""Confirmación única de la candidata escrita en elegida.md. Se niega a correr dos veces."""
import os,sys,re,numpy as np,pandas as pd,eng,ind,gate
OUT='/mnt/project-files/laboratorio-monedas/';F=OUT+'confirmacion.csv'
assert not os.path.exists(F),'ya se usó';assert 'Elegida: B, 57027' in open(OUT+'elegida.md').read()
CUT=pd.Timestamp('2026-11-28',tz='UTC');S0=pd.Timestamp('2024-07-01',tz='UTC')
B={}
for c in eng.SEVEN:
    a=pd.read_parquet(f'/root/cb/1h/{c}-USD.parquet');n=pd.read_parquet(f'/root/cb/1h_new/{c}-USD.parquet');b=pd.concat([a,n]).drop_duplicates('ts').sort_values('ts')
    os.makedirs('/root/cb/1h_all',exist_ok=True);b[b.ts>=S0-pd.Timedelta(days=200)].to_parquet(f'/root/cb/1h_all/{c}-USD.parquet');B[c]=eng.load(c,CUT,'/root/cb/1h_all')
    print(c,len(n),n.ts.min(),n.ts.max())
M=eng.Market(B,S0,CUT);T,S=M.C.shape;sig=np.zeros((T,S),bool);sd=np.full((T,S),np.nan)
with np.errstate(all='ignore'):
    for j,c in enumerate(M.coins):
        i=M.idx[c];h,l,q=M.H[i,j],M.L[i,j],M.C[i,j];z=4*ind.std(q,72)/ind.sma(q,72);k=(z<=pd.Series(z).rolling(2160).quantile(.2).values).astype(float)
        sig[i,j]=(q>ind.hh(h,72))&(pd.Series(k).rolling(24).max().shift(1).values>0)&(q>ind.sma(q,1200))&gate.gate(B[c]);sd[i,j]=ind.atr(h,l,q)
sig[:M.t0-1]=False;nx=eng.next_sig(sig)
def go(r,b=M.week,n=M.nw): return eng.sim(M.O,M.H,M.L,M.C,M.has,M.day,b,n,M.t0,T,sig,nx,sd,M.DV,2.,0.,168,-1,r,4,3,True)
for r in(.0012,.00775,.011):
    g,c,s,p,tr=go(r);n=s[0];X=g-c;hold=s[5]/(T-M.t0)*M.bweek.sum()
    yr=pd.Series(X,index=S0+pd.to_timedelta(np.arange(len(X))*7,unit='D')).groupby(lambda d:d.year).sum().round().to_dict()
    print('costo %.2f%%'%(200*r),dict(ops=int(n),bruto=round(g.sum()),costos=round(c.sum()),neto=round(X.sum()),pf=round(s[1]/s[3],2),caida=round(s[6]),gan=round(s[1]/max(s[2],1)),perd=round(s[3]/(n-s[2])),acierto=round(100*s[2]/n),mismo_dinero=round(hold),anos=yr,monedas=dict(zip(M.coins,p.round().tolist())),abiertas=int(s[7])))
    if r==.0012: t0=pd.DataFrame(tr,columns='s e x compra venta r cantidad'.split());sh=X.mean()/X.std()*52**.5;print('sharpe',sh)
t=t0;t['moneda']=[M.coins[int(k)] for k in t.s];t['entra']=[M.clock[int(k)] for k in t.e];t['sale']=[M.clock[0]+pd.Timedelta(hours=int(k)) for k in t.x];t['motivo']=t.r.map({1:'stop (salto)',3:'7 días',4:'stop'})
t['neto']=t.cantidad*(t.venta-t.compra)-.0012*t.cantidad*(t.compra+t.venta)
o=t.sort_values(['moneda','entra']);assert not (o.entra<o.groupby('moneda').sale.shift()).any();t.drop(columns=['s','e','x','r']).to_csv(F,index=False);print('sin encimadas',len(t));print(t.sort_values('neto').iloc[[0,-1]].drop(columns=['s','e','x','r']).to_string())
