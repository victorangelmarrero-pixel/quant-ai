"""Simulador rápido de cartera, mismas reglas de ejecución que quant_ai.backtest.engine (una posición por moneda)."""
import os,numpy as np,pandas as pd
from numba import njit,prange
H=os.path.expanduser('~')
SEVEN=['ADA','BTC','DOGE','ETH','LINK','SOL','XRP']   # orden alfabético, como el motor
PART=0.01   # máximo 1% del volumen de la vela de la señal
START=pd.Timestamp('2015-07-10',tz='UTC');CUT=pd.Timestamp('2024-07-01',tz='UTC')

def load(coin,cut=CUT,folder=H+'/cb/1h'):
    b=pd.read_parquet(f'{folder}/{coin}-USD.parquet');b=b[b.ts<cut].sort_values('ts').drop_duplicates('ts').reset_index(drop=True)
    a=pd.concat([b.close.shift(),b.open.shift(-1)],axis=1);lo,hi=a.min(axis=1,skipna=False),a.max(axis=1,skipna=False)
    return b[~((b.open<lo/2)|(b.open>hi*2))].reset_index(drop=True)   # velas imposibles, regla ya usada

class Market:
    def __init__(s,bars,start=START,cut=CUT):
        """bars: {moneda: df ts,open,high,low,close,volume}"""
        s.coins=list(bars);s.start=start
        s.clock=pd.date_range(min(b.ts.iloc[0] for b in bars.values()),cut-pd.Timedelta(hours=1),freq='h')
        T,S=len(s.clock),len(s.coins);s.idx={};s.O,s.H,s.L,s.C,s.V=(np.full((T,S),np.nan) for _ in range(5))
        for j,c in enumerate(s.coins):
            b=bars[c];i=s.clock.get_indexer(b.ts);assert (i>=0).all();s.idx[c]=i
            for A,k in ((s.O,'open'),(s.H,'high'),(s.L,'low'),(s.C,'close'),(s.V,'volume')): A[i,j]=b[k].values
        s.has=~np.isnan(s.C);s.DV=np.nan_to_num(s.C*s.V)*PART
        s.day=(s.clock.tz_convert('America/New_York').tz_localize(None).normalize()-pd.Timestamp('2010-01-01')).days.values.astype(np.int64)
        s.t0=int(s.clock.searchsorted(start))
        d=(s.clock.tz_localize(None).normalize()-start.tz_localize(None)).days.values
        s.dayi=np.maximum(d,-1).astype(np.int64);s.week=np.where(d<0,-1,d//7).astype(np.int64);s.nw=int(s.week.max())+1;s.nd=int(d.max())+1
        ret=np.full((T,S),np.nan)
        for j,c in enumerate(s.coins):
            i=s.idx[c];x=s.C[i,j];r=np.r_[np.nan,x[1:]/x[:-1]-1];g=np.r_[False,np.diff(i)==1];ret[i[g],j]=r[g]
        with np.errstate(all='ignore'):
            n=np.isfinite(ret).sum(1);s.basket=np.where(n>0,np.nansum(ret,1)/np.maximum(n,1),0)
        s.bweek=np.bincount(s.week[s.t0:],s.basket[s.t0:],s.nw);s.bday=np.bincount(s.dayi[s.t0:],s.basket[s.t0:],s.nd)

@njit(cache=True)
def next_sig(sig):
    T=sig.shape[0];nx=np.empty(T+1,np.int64);nx[T]=T
    for t in range(T-1,-1,-1): nx[t]=t if sig[t].any() else nx[t+1]
    return nx

@njit(cache=True)
def sim(O,Hi,L,C,has,day,bin_,nb,t0,t1,sig,nx,sd,dv,k,tp,hold,exh,rate,maxpos,perday,log,minn=5.0):
    """sd: distancia base del stop; k: múltiplo; tp: objetivo en R (0=no); hold: velas máximas; exh: hora UTC de salida forzada por índice (-1 no)
    Devuelve ganancia bruta y costos por bloque de tiempo, estadísticas y operaciones."""
    S=O.shape[1];gw=np.zeros(nb);cw=np.zeros(nb);st=np.zeros(9);percoin=np.zeros(S)
    pos=np.zeros(S,np.bool_);ep=np.zeros(S);qty=np.zeros(S);stop=np.zeros(S);tgt=np.zeros(S);bars=np.zeros(S,np.int64);sch=np.zeros(S,np.bool_)
    ent=np.zeros(S,np.int64);pend=np.full(S,-1,np.int64);ps=np.zeros(S);pt=np.zeros(S);last=np.zeros(S)
    tr=np.zeros((60000 if log else 1,7));nt=0
    gross=0.0;cost=0.0;peak=10000.0;dd=0.0;np_=0;cd=-1;dn=0;npend=0;b=bin_[t0];g0=0.0;c0=0.0;mg=0.0
    t=t0
    while t<t1:
        if np_==0 and npend==0:
            t2=nx[t]
            if t2>=t1: break
            t=t2
        if bin_[t]!=b:
            gw[b]+=mg-g0;cw[b]+=cost-c0;g0=mg;c0=cost;b=bin_[t]
        h=has[t]
        # aperturas: salidas
        eq=10000.0+gross-cost
        for s in range(S):
            if pos[s]:
                if h[s]:
                    o=O[t,s];x=0.0
                    if o<=stop[s]: x=o;r=1
                    elif tp>0 and o>=tgt[s]: x=tgt[s];r=2
                    elif sch[s]: x=o;r=3
                    if x>0:
                        p=qty[s]*(x-ep[s]);c=rate*qty[s]*x;gross+=p;cost+=c;net=p-c-rate*qty[s]*ep[s]
                        pos[s]=False;np_-=1;st[0]+=1;percoin[s]+=net;st[5]+=qty[s]*ep[s]*(t-ent[s])
                        if net>0: st[1]+=net;st[2]+=1
                        else: st[3]-=net
                        if log: tr[nt,0]=s;tr[nt,1]=ent[s];tr[nt,2]=t;tr[nt,3]=ep[s];tr[nt,4]=x;tr[nt,5]=r;tr[nt,6]=qty[s];nt+=1
                    else: last[s]=o
        if npend>0:
            eq=10000.0+gross-cost
            for s in range(S):
                if pos[s]: eq+=qty[s]*(last[s]-ep[s])
            for s in range(S):
                if pend[s]>=0 and h[s]:
                    ok=pend[s]==t-1;pend[s]=-1;npend-=1;o=O[t,s]
                    if day[t]!=cd: cd=day[t];dn=0
                    if ok and o>ps[s] and (tp==0 or o<pt[s]) and np_<maxpos and dn<perday:
                        n=min(1500.0,0.15*eq,dv[t-1,s])
                        if n<minn: continue
                        qty[s]=n/o;ep[s]=o;stop[s]=ps[s];tgt[s]=pt[s];pos[s]=True;bars[s]=0;sch[s]=False;ent[s]=t;np_+=1;dn+=1;last[s]=o
                        cost+=rate*n;st[4]+=n
        # dentro de la vela y cierre
        mg=gross;lo=10000.0+gross-cost
        for s in range(S):
            if pos[s]: lo+=qty[s]*((max(L[t,s],stop[s]) if h[s] else last[s])-ep[s])
        if peak-lo>dd: dd=peak-lo
        for s in range(S):
            if not h[s]:
                if pos[s]: mg+=qty[s]*(last[s]-ep[s])
                continue
            if pos[s]:
                x=0.0
                if L[t,s]<=stop[s]: x=stop[s];r=4
                elif tp>0 and Hi[t,s]>=tgt[s]: x=tgt[s];r=5
                if x>0:
                    p=qty[s]*(x-ep[s]);c=rate*qty[s]*x;gross+=p;mg+=p;cost+=c;net=p-c-rate*qty[s]*ep[s]
                    pos[s]=False;np_-=1;st[0]+=1;percoin[s]+=net;st[5]+=qty[s]*ep[s]*(t+1-ent[s])
                    if net>0: st[1]+=net;st[2]+=1
                    else: st[3]-=net
                    if log: tr[nt,0]=s;tr[nt,1]=ent[s];tr[nt,2]=t+1;tr[nt,3]=ep[s];tr[nt,4]=x;tr[nt,5]=r;tr[nt,6]=qty[s];nt+=1
            if pos[s]:
                bars[s]+=1;last[s]=C[t,s];mg+=qty[s]*(last[s]-ep[s])
                if bars[s]>=hold or (exh>=0 and (t+1-exh)%24==0): sch[s]=True
            elif sig[t,s] and pend[s]<0:
                d=k*sd[t,s];q=C[t,s]-d
                if d>0 and q>0: pend[s]=t;ps[s]=q;pt[s]=C[t,s]+tp*d;npend+=1
        eq=10000.0+mg-cost
        if eq>peak: peak=eq
        if peak-eq>dd: dd=peak-eq
        t+=1
    gw[b]+=mg-g0;cw[b]+=cost-c0
    st[6]=dd;st[7]=np_;st[8]=mg-cost
    return gw,cw,st,percoin,tr[:nt]
