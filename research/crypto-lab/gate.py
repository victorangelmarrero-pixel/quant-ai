"""Filtro de entrada del motor real (spread anormal y volumen mínimo), calculado por vela con su propio código."""
import sys;sys.path.insert(0,'/tmp/qa/quant-ai-servidor/src')
import numpy as np,pandas as pd
from quant_ai.risk.market import spread_statistics
from quant_ai.risk.engine import MIN_DOLLAR_VOLUME
from quant_ai.anomaly.base import bar_context
from quant_ai.data.models import AssetClass,Timeframe
def gate(b,half=5):
    c=bar_context(b,AssetClass.CRYPTO,Timeframe.H1);s=spread_statistics(b,c.contiguous&~c.session_first)
    p,q,m=(s[k].values.astype(float) for k in('proxy','baseline','mad'));f=np.isfinite(p)&np.isfinite(q)&np.isfinite(m)
    with np.errstate(invalid='ignore'): ok=f&(p<=np.maximum(2*half,q+4*m))&(p<=8*half)
    return ok&((b.close*b.volume).values>=MIN_DOLLAR_VOLUME)&(np.arange(len(b))>=29)
