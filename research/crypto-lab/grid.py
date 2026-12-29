"""Cuadrícula: entradas x filtro x stop x objetivo x tiempo. Todo se decide con velas cerradas; compra en la apertura siguiente."""
import numpy as np,pandas as pd,itertools
from numba import njit,prange
import eng,ind,gate
FILT=['ninguno','moneda>200d','BTC>200d','moneda>50d']
STOP=[1,2,4,8,12];TGT=[0,1.5,3,6];HOLD=[12,24,72,168,336,720]
FAM={ # familia: ejes de parámetros
 'ruptura':dict(n=[24,48,72,120,168,240,336,480,720,1440],vol=[0,1]),
 'medias':dict(par=[(6,24),(12,48),(20,50),(24,96),(24,168),(48,240),(72,336),(120,480),(168,720),(240,1200),(480,2400)],adx=[0,25]),
 'impulso':dict(n=[24,72,168,336,720,1440],z=[.5,1,1.5,2]),
 'rsi_bajo':dict(n=[4,14,24,72],u=[15,20,25,30,35]),
 'caida_z':dict(n=[24,72,168,336,720],k=[1,1.5,2,2.5,3]),
 'compresion':dict(n=[24,48,72,168],q=[.1,.2,.3]),
 'rebote':dict(n=[6,24,72,168],x=[.05,.10,.15,.20,.30]),
 'calendario':dict(dia=list(range(7)),hora=[0,6,12,18]),
 'sigue_btc':dict(n=[1,2,4,8,24],z=[1,2,3]),
}
CAT={'dia','vol','adx'}
OR=dict(r=[1,2,3,4,6,8,12],dir=['cualquiera','a favor','en contra'],stop=[.5,1,1.5,2],tgt=[0,1,2,3,5],sale=[16,20,24])
ENT=[(f,p) for f,a in FAM.items() for p in itertools.product(*a.values())]
def table():
    r=[]
    for e,(f,p) in enumerate(ENT):
        for a in itertools.product(range(4),STOP,TGT,HOLD): r.append((f,str(p),e,*a,-1))
    for e,(k,d) in enumerate(itertools.product(OR['r'],OR['dir'])):
        for fi in range(4):
            for s,t,x in itertools.product(OR['stop'],OR['tgt'],OR['sale']): r.append(('rango_apertura',str((k,d)),len(ENT)+e,fi,s,t,24,x%24))
    return pd.DataFrame(r,columns='familia param ent filt stop tgt hold sale'.split())
def neighbors(tab):
    """vecinos a un paso en cada parámetro ordenado (los de categoría no cuentan)"""
    key={};N=len(tab);nb=np.full((N,10),-1,np.int32)
    co=[]
    for i,(f,p,e,fi,s,t,h,x) in enumerate(tab.itertuples(index=False)):
        if f=='rango_apertura':
            k,d=eval(p);c=(f,d,fi,OR['r'].index(k),OR['stop'].index(s),OR['tgt'].index(t),OR['sale'].index(x or 24));fr=3
        else:
            ax=FAM[f];v=eval(p);cat=tuple(y for n,y in zip(ax,v) if n in CAT);od=tuple(ax[n].index(y) for n,y in zip(ax,v) if n not in CAT)
            c=(f,cat,fi,*od,STOP.index(s),TGT.index(t),HOLD.index(h));fr=3
        co.append((c,fr));key[c]=i
    for i,(c,fr) in enumerate(co):
        m=0
        for a in range(fr,len(c)):
            for d in(-1,1):
                j=key.get(c[:a]+(c[a]+d,)+c[a+1:])
                if j is not None: nb[i,m]=j;m+=1
    return nb
def signals(M,B):
    """devuelve lista de (señal, distancia base) por entrada y filtros; todo por moneda en velas seguidas"""
    T,S=M.C.shape;blank=lambda:np.zeros((T,S),bool)
    E=[blank() for _ in ENT];nor=len(OR['r'])*3;EO=[blank() for _ in range(nor)];SO=[np.full((T,S),np.nan) for _ in OR['r']]
    G=blank();sd=np.full((T,S),np.nan);F=np.zeros((4,T,S),bool);F[0]=True
    b=M.coins.index('BTC');ib=M.idx['BTC'];cb=M.C[ib,b]
    btc=np.zeros(T,bool)
    with np.errstate(all='ignore'):
        btc[ib]=cb>ind.sma(cb,4800);F[2]=btc[:,None]
        lb=np.log(cb);sb=ind.std(np.r_[np.nan,np.diff(lb)],720);BR={}
        for n in FAM['sigue_btc']['n']:
            x=np.full(T,np.nan);x[ib]=lb-np.r_[np.full(n,np.nan),lb[:-n]];y=np.full(T,np.nan);y[ib]=x[ib]/(sb*np.sqrt(n));BR[n]=(x,y)
        hr=M.clock.hour.values;wd=M.clock.weekday.values
        for j,c in enumerate(M.coins):
            i=M.idx[c];o,h,l,q,v=M.O[i,j],M.H[i,j],M.L[i,j],M.C[i,j],M.V[i,j]*M.C[i,j];lq=np.log(q);r=np.r_[np.nan,np.diff(lq)]
            G[i,j]=gate.gate(B[c]);sd[i,j]=ind.atr(h,l,q)
            F[1][i,j]=q>ind.sma(q,4800);F[3][i,j]=q>ind.sma(q,1200)
            HH={n:ind.hh(h,n) for n in {*FAM['ruptura']['n'],*FAM['compresion']['n']}}
            volok=ind.sma(v,24)>1.5*ind.sma(v,720)
            em={n:ind.ema(q,n) for p in FAM['medias']['par'] for n in p};ax,P,D=ind.adx(h,l,q);s720=ind.std(r,720)
            lag=lambda n:np.r_[np.full(n,np.nan),lq[:-n]]
            for e,(f,p) in enumerate(ENT):
                if f=='ruptura': s=q>HH[p[0]];s=s&volok if p[1] else s
                elif f=='medias': a,z=p[0];s=(em[a]>em[z])&(q>em[a]);s=s&(ax>=25)&(P>D) if p[1] else s
                elif f=='impulso': s=(lq-lag(p[0]))/(s720*np.sqrt(p[0]))>=p[1]
                elif f=='rsi_bajo': s=ind.rsi(q,p[0])<p[1]
                elif f=='caida_z': s=(q-ind.sma(q,p[0]))/ind.std(q,p[0])<=-p[1]
                elif f=='compresion':
                    w=4*ind.std(q,p[0])/ind.sma(q,p[0]);z=w<=pd.Series(w).rolling(2160).quantile(p[1]).values if p[1]==.1 else None
                    if z is None: z=w<=pd.Series(w).rolling(2160).quantile(p[1]).values
                    s=(q>HH[p[0]])&(pd.Series(z.astype(float)).rolling(24).max().shift(1).values>0)
                elif f=='rebote': s=np.exp(lq-lag(p[0]))-1<=-p[1]
                elif f=='calendario': s=(wd[i]==p[0])&(((hr[i]+1)%24)==p[1]) # vela que cierra a esa hora
                elif f=='sigue_btc': x,y=BR[p[0]];s=(y[i]>=p[1])&((lq-lag(p[0]))<.5*x[i])&(c!='BTC')
                E[e][i,j]=s
            # rango de apertura, día UTC
            day=np.arange(T)//24;oo,hh_,cc,ll=M.O[:,j],M.H[:,j],M.C[:,j],M.L[:,j];nd=T//24
            A=lambda x:x[:nd*24].reshape(nd,24)
            O_,H_,C_,L_=A(oo),A(hh_),A(cc),A(ll)
            for a,k in enumerate(OR['r']):
                ok=np.isfinite(C_[:,:k]).all(1);hi=H_[:,:k].max(1);lo=L_[:,:k].min(1);up=C_[:,k-1]>O_[:,0]
                x=(C_>hi[:,None])&ok[:,None];x[:,:k]=False;first=x&(np.cumsum(x,1)==1)
                SO[a][:nd*24,j]=np.repeat(np.where(hi>lo,hi-lo,np.nan),24)
                for d in range(3):
                    z=first if d==0 else first&(up if d==1 else ~up)[:,None];EO[a*3+d][:nd*24,j]=z.ravel()
    lead=np.zeros(T,bool);lead[max(0,M.t0-1):]=True
    G&=lead[:,None]
    return E,EO,sd,SO,F,G
@njit(parallel=True,cache=True)
def many(O,Hi,L,C,has,day,bi,nb,t0,t1,sig,nx,sd,DV,K,TP,HO,EX,rate,gw,cw,st,pc):
    for i in prange(len(K)):
        g,c,s,p,_=eng.sim(O,Hi,L,C,has,day,bi,nb,t0,t1,sig,nx,sd,DV,K[i],TP[i],HO[i],EX[i],rate,4,3,False)
        gw[i]=g;cw[i]=c;st[i]=s;pc[i]=p
def run(M,B,tab,rate=.0012):
    T,S=M.C.shape;assert M.clock[0].hour==0
    N=len(tab);gw=np.zeros((N,M.nw),np.float32);cw=np.zeros_like(gw);st=np.zeros((N,9));pc=np.zeros((N,S))
    E,EO,sd,SO,F,G=signals(M,B);hr=(M.clock.hour.values+1)[:,None]
    K,TP,HO,EX=(tab[k].values for k in('stop','tgt','hold','sale'));K=K.astype(float);TP=TP.astype(float)
    ent=tab.ent.values;fi=tab.filt.values
    lo=np.searchsorted(ent,np.arange(ent.max()+2))
    for e in range(ent.max()+1):
        orb=e>=len(ENT);base=(EO[e-len(ENT)] if orb else E[e])&G;d=SO[(e-len(ENT))//3] if orb else sd
        for f in range(4):
            ix=np.arange(lo[e],lo[e+1]);ix=ix[fi[ix]==f]
            groups=[ix[EX[ix]==x] for x in np.unique(EX[ix])] if orb else [ix]
            for g in groups:
                sig=base&F[f]
                if orb: sig=sig&(hr<(EX[g[0]] or 24))
                nx=eng.next_sig(sig);a,b,c_,p=(np.empty((len(g),x.shape[1]),x.dtype) for x in(gw,cw,st,pc))
                many(M.O,M.H,M.L,M.C,M.has,M.day,M.week,M.nw,M.t0,T,sig,nx,d,M.DV,K[g],TP[g],HO[g],EX[g],rate,a,b,c_,p)
                gw[g]=a;cw[g]=b;st[g]=c_;pc[g]=p
    return gw,cw,st,pc
