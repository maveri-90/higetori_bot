"""研究ログ #5: 日足トレンドフォローに日中の損切り・保有上限を加えた場合の比較（1時間足で執行を再現）。

実行: python research/intraday_stop.py
"""
import sys; sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[1]))
import pandas as pd, numpy as np
from dataclasses import replace
from src.utils.market_data import load_csv
from src.strategy.trend_follow import TrendParams, to_daily, target_weights
h=load_csv(str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'data' / 'bitbank_BTCJPY_1h.csv')); h=h[h.index<'2025-01-01']
hj=h.copy(); hj.index=hj.index.tz_convert('Asia/Tokyo').tz_localize(None)
d=to_daily(h)
FEE,SLIP=0.0012,0.0005
def sim(p, stop=None, cap=1.0, start='2018-07-30'):
    w=target_weights(d,p).shift(1)*cap   # その日の始値で使う目標
    x=hj[hj.index>=start]; day=x.index.floor('D')
    o,hi,lo,c=(x[k].to_numpy() for k in ['open','high','low','close'])
    dayv=day.to_numpy(); prevc=d.close.shift(1).reindex(day).to_numpy(); tgt=w.reindex(day).fillna(0).to_numpy()
    money,btc=100000.0,0.0; eq=np.empty(len(x)); stopped_day=None; nstop=0; cur_day=None
    for i in range(len(x)):
        if dayv[i]!=cur_day:   # 日の最初の足: 目標に合わせる
            cur_day=dayv[i]; v=money+btc*o[i]; cw=btc*o[i]/v
            t=tgt[i]
            if abs(t-cw)>=0.2 or (t==0 and btc>0) or (t>0 and btc==0 and t>=0.05):
                dv=t*v-btc*o[i]
                if dv>0: px=o[i]*(1+SLIP); q=dv/(px*(1+FEE)); money-=q*px*(1+FEE); btc+=q
                else: px=o[i]*(1-SLIP); q=min(btc,-dv/o[i]); money+=q*px*(1-FEE); btc-=q
        if stop and btc>0 and lo[i]<=prevc[i]*(1-stop):
            sp=min(o[i],prevc[i]*(1-stop))*(1-SLIP*4)  # 急落時はスリッページを4倍で見積もる
            money+=btc*sp*(1-FEE); btc=0.0; nstop+=1
        eq[i]=money+btc*c[i]
    e=pd.Series(eq,index=x.index).resample('1D').last()
    r=e.pct_change().dropna(); yrs=(e.index[-1]-e.index[0]).days/365.25
    return {'年率':(e.iloc[-1]/1e5)**(1/yrs)-1,'最大DD':(e/e.cummax()-1).min(),'シャープ':r.mean()/r.std()*np.sqrt(365),'損切り発動':nstop,
            '最悪の1日':r.min()}
rows=[]
for p in [TrendParams(rule='donchian',entry_n=55,exit_n=20,vol_target=0.5),TrendParams(rule='sma',sma_n=50,vol_target=0.5)]:
    for name,kw in [('なし',{}),('日中-7%で損切り',{'stop':0.07}),('日中-10%で損切り',{'stop':0.10}),('日中-15%で損切り',{'stop':0.15}),
                    ('保有上限50%',{'cap':0.5}),('保有上限50% + 日中-10%',{'cap':0.5,'stop':0.10})]:
        m=sim(p,**kw); rows.append({'ルール':p.label,'対策':name,**{k:(f"{v*100:+.0f}%" if k in('年率','最大DD') else f"{v*100:+.1f}%" if k=='最悪の1日' else f"{v:.2f}" if k=='シャープ' else v) for k,v in m.items()}})
pd.set_option('display.width',200); print(pd.DataFrame(rows).to_string(index=False))
