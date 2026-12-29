import numpy as np,pandas as pd
from numba import njit
def F(x): return pd.Series(x)
@njit(cache=True)
def wilder(x,n):
    out=np.full(len(x),np.nan);c=0;t=0.0;a=np.nan
    for i in range(len(x)):
        v=x[i]
        if not np.isfinite(v): c=0;t=0.0;a=np.nan;continue
        if c<n:
            c+=1;t+=v
            if c==n:a=t/n
        else:a+=(v-a)/n
        out[i]=a
    return out
def ema(c,n): return F(c).ewm(span=n,adjust=False,min_periods=n).mean().values
def tr(h,l,c):
    p=np.r_[np.nan,c[:-1]];return np.fmax(h-l,np.fmax(abs(h-p),abs(l-p)))
def atr(h,l,c,n=14): return wilder(tr(h,l,c),n)
def adx(h,l,c,n=14):
    up=np.r_[np.nan,np.diff(h)];dn=np.r_[np.nan,-np.diff(l)]
    p=np.where((up>dn)&(up>0),up,0.);m=np.where((dn>up)&(dn>0),dn,0.);t=tr(h,l,c)
    p[0]=m[0]=np.nan;t=t.copy();t[0]=np.nan
    a,p,m=wilder(t,n),wilder(p,n),wilder(m,n)
    with np.errstate(all='ignore'):
        P=np.where(a>0,100*p/a,0.);M=np.where(a>0,100*m/a,0.);P[np.isnan(a)]=M[np.isnan(a)]=np.nan
        d=np.where(P+M>0,100*abs(P-M)/(P+M),0.);d[np.isnan(P)]=np.nan
    return wilder(d,n),P,M
def rsi(c,n):
    d=np.r_[np.nan,np.diff(c)];g=wilder(np.where(np.isnan(d),d,np.maximum(d,0)),n);l=wilder(np.where(np.isnan(d),d,np.maximum(-d,0)),n)
    with np.errstate(all='ignore'): o=100-100/(1+g/l)
    return np.where((l==0)&(g==0),50.,np.where((l==0)&(g>0),100.,o))
def sma(c,n): return F(c).rolling(n).mean().values
def std(c,n): return F(c).rolling(n).std(ddof=0).values
def hh(h,n): return F(h).rolling(n).max().shift(1).values
