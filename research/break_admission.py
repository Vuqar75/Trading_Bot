"""Local replay of frozen failed-break decisions. No network or order interface."""
from pathlib import Path
import json
import hashlib

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def ceiling(values, minimum=40):
    a = sorted(values, reverse=True)
    if len(a) < minimum:
        return None
    return sum(a[:minimum])+sum(max(0, x) for x in a[minimum:])


def features(d):
    return np.column_stack([d.side, 10000*abs(d.open1-d.entry)/d.entry,
                            10000*abs(d.tp-d.entry)/d.entry,d.pred_bp])


def predict(train, test):
    assert train.utc.max()+pd.Timedelta(minutes=12)<test.utc.min()
    y = train.stress.lt(0)
    fit = make_pipeline(StandardScaler(), LogisticRegression(C=1,max_iter=1000))
    fit.fit(features(train),y)
    return fit.predict_proba(features(test))[:,1], float(y.mean())


def ledger(d):
    fills = d[d.minute>0]
    report = {'signals':len(d),'fills':len(fills)}
    for key in ['base','stress']:
        v = fills[key]
        curve = np.r_[1000,1000+v.cumsum()]
        peak = np.maximum.accumulate(curve)
        report[key] = dict(net=v.sum(),dd_pct=100*max((peak-curve)/peak),
                           without_best=v.sum()-v.max() if len(v) else 0.,
                           wins=int((v>0).sum()),ceiling40=ceiling(v),
                           quarter=[v[fills.utc.dt.quarter==q].sum() for q in [3,4]],
                           side={s:[len(v[fills.side==i]),v[fills.side==i].sum()]
                                 for s,i in [('LONG',1),('SHORT',-1)]})
    return report


def run(folder):
    source = folder/'break_events.csv'
    d = pd.read_csv(source,parse_dates=['utc'])
    assert d.utc.dt.year.eq(2025).all() and len(d)==416
    assert d.utc.diff().dropna().min()>=pd.Timedelta(minutes=15)
    assert d.utc.dt.minute.mod(15).eq(0).all()
    assert d.loc[d.minute.eq(0),['base','stress']].eq(0).all().all()
    eligible = ((d.open1-d.entry)*d.side)>0
    assert eligible.eq(d.reason.ne('CROSSED')).all()
    train = d[eligible & d.utc.dt.month.le(6)]
    test = d[eligible & d.utc.dt.month.ge(7)]
    p,rate = predict(train,test)
    loss = test.stress.lt(0)
    test[['utc','side']].assign(p_loss=p,admit=p<rate).to_csv(folder/'break_admission.csv',index=False)
    return dict(source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                train=len(train),rate=rate,loss_rate=loss.mean(),
                auc=roc_auc_score(loss,p),brier=brier_score_loss(loss,p),
                constant_brier=brier_score_loss(loss,np.full(len(p),rate)),
                model=ledger(test[p<rate]),control=ledger(test),
                wait=ledger(test.iloc[:0]),year=ledger(d[eligible]))


if __name__=='__main__':
    folder=Path(__file__).parent
    result=run(folder)
    (folder/'break_admission.json').write_text(json.dumps(result,indent=2)+'\n')
