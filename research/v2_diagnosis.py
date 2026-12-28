"""Matched counterfactuals at the same UTC slots selected by the frozen model."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .v2_portfolio import panel, SPLIT


def run(folder):
    (features, base, stress), _ = panel(folder, '2025-12')
    train = stress.time < SPLIT
    regressor = HistGradientBoostingRegressor(max_iter=90, max_leaf_nodes=15, min_samples_leaf=250,
                                             early_stopping=False, random_state=7)
    regressor.fit(features[train], stress.loc[train,'bps'])
    scored = stress.loc[~train,['time','side','symbol']].copy()
    scored['score'] = regressor.predict(features[~train])
    ranked = scored.sort_values(['time','score'], ascending=[True,False], kind='stable')
    first = ranked.groupby('time',sort=True).head(1)
    first = first.loc[first.score>0]
    opposite = scored.reset_index().set_index(['time','symbol','side'])['index']
    reverse = opposite.loc[pd.MultiIndex.from_arrays([first.time,first.symbol,-first.side])].to_numpy()
    second = ranked.groupby('time',sort=True).nth(1).set_index('time').loc[first.time].index
    runner = ranked.reset_index().groupby('time',sort=True).nth(1).set_index('time').loc[second,'index']
    out = {}
    for name, frame in [('base',base),('stress',stress)]:
        groups = [frame.loc[idx].reset_index(drop=True) for idx in (first.index, reverse, runner.to_numpy())]
        matched = np.logical_and.reduce([g.valid.to_numpy() for g in groups])
        result = {}
        for key, group in zip(('winner','opposite','runner_up'),groups, strict=True):
            g = group.loc[matched]
            result[key] = dict(count=len(g), net=g.net.sum(), gross=g.net.sum()+g.fees.sum(),
                               fees=g.fees.sum(), mean_bps=g.bps.mean())
        result['forecast_bps'] = first.score.to_numpy()[matched].mean()
        out[name] = result
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.folder),indent=2))
