"""Corre una candidata en el motor real de quant-ai, con la señal reescrita aparte en pandas puro."""
import sys;R='/tmp/qa/quant-ai-servidor/';sys.path[:0]=[R+'src',R+'scripts','.']
import numpy as np,pandas as pd,shadow_log as sl,shadow_candidates as sc,eng
from quant_ai import indicators as I
from quant_ai.backtest.engine import RAW,MarketSeries,run_backtest
from quant_ai.config import CapitalConfig,TradingMode
from quant_ai.data.models import AssetClass,Timeframe
from quant_ai.phase7 import engine
from quant_ai.risk.engine import RiskEngine
base={v.name:v.strategy for v in engine.variants()}['trend_following-1-fixed']
class St(sc.Modified):
    def __init__(s,which): super().__init__(base,1,None,False);s.w=which
    entry_indicators=()
    @property
    def warmup_bars(s): return 30
    def compute(s,f):
        o=s._base.compute(f);c=f.close
        if s.w=='A': sig=(c>f.high.shift(1).rolling(168).max())&(c>c.rolling(1200).mean());k,t=12,6
        else:
            m=c.rolling(72).mean();w=4*c.rolling(72).std(ddof=0)/m;low=(w<=w.rolling(2160).quantile(.2)).astype(float)
            sig=(c>f.high.shift(1).rolling(72).max())&(low.shift(1).rolling(24).max()>0)&(c>c.rolling(1200).mean());k,t=2,None
        d=k*I.atr(f.high,f.low,c)
        return o.assign(long_entry=sig,short_entry=False,exit_long=False,stop_dist=d,tp_dist=c*10 if t is None else d*t)
w=sys.argv[1];start,cut=eng.START,eng.CUT;ms=[]
for c in eng.SEVEN:
    b=eng.load(c).assign(dividend=np.nan,split_ratio=np.nan,venue='coinbase',symbol=c+'/USD',timeframe='1h',data_class='historical',ingested_at=pd.Timestamp('2026-12-24',tz='UTC'));b['ts']=b.ts.astype('datetime64[us, UTC]')
    ms.append(MarketSeries(c+'/USD',AssetClass.CRYPTO,Timeframe.H1,b,price_basis=RAW))
st=St(w)
r=run_backtest(ms,st,as_of=cut,trade_start=start,costs=sl.PROFILE.costs,capital=CapitalConfig(starting_capital_usd=10000,max_position_pct_of_equity=15),
  risk_engine=RiskEngine(None,config=engine.RISK_CONFIG,costs=sl.PROFILE.costs,mode=TradingMode.PAPER),position_usd=1500.,max_holding_bars=168,
  risk_candidate_assumptions={(st.name,m.symbol,m.timeframe):engine.ASSUMED_EDGE_BPS for m in ms})
row,T=sc.summarize(w,1,r,ms,start,cut);T.to_csv(f'motor-{w}.csv',index=False)
print({k:row[k] for k in('trades','halted','net','gross','costs','max_drawdown_usd','profit_factor','yearly_net')});print(r.rejections)
