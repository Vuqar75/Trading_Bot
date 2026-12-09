"""Separate blinded GPT decision packets from outcome scoring on historical books."""
import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from random import Random

import numpy as np

from .eth_micro_scalp import SEC, simulate
from .scalp_spot_lead import MARKETS, MODES, check_sources, read_quotes

DAYS = ('2026-04-01', '2026-05-01', '2026-06-01')
STEPS = np.array([0,1,5,15,60,120])*SEC
ACTIONS = {'LONG': 1, 'SHORT': -1, 'WAIT': 0}


def lookup(quotes, stamps):
    t,bid,ask,bid_size,ask_size = quotes
    if not len(t):
        raise ValueError('no_usable_bbo')
    i = np.searchsorted(t,stamps,side='right')-1
    usable = (i>=0)&(stamps-t[i]<=SEC)
    return usable, (bid[i]+ask[i])/2, (ask[i]-bid[i]), (bid_size[i]-ask_size[i])/(bid_size[i]+ask_size[i])


def appearances(spot, futures, day):
    midnight = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())*SEC
    grid = np.arange(midnight+121*SEC, midnight+(86400-126)*SEC, SEC, dtype=np.int64)
    ok_s, s, _, _ = lookup(spot,grid[:,None]-STEPS)
    ok_f, f, spreads, _ = lookup(futures,grid[:,None]-STEPS)
    rspot = (s[:, :1]/s[:,1:]-1)*10000
    rfut = (f[:, :1]/f[:,1:]-1)*10000
    spreads = spreads[:,0]/f[:,0]*10000
    funding_safe = ((grid-2*SEC)//(8*3600*SEC) == (grid+126*SEC)//(8*3600*SEC))
    eligible = np.all(ok_s & ok_f,axis=1)&(abs(rfut[:,2])>=12)&(spreads<=2)&funding_safe
    used = set()
    t,bid,ask,*_ = futures
    for i in np.flatnonzero(eligible):
        stamp = int(grid[i])
        block = (stamp-midnight)//(6*3600*SEC)
        if block in used:
            continue
        at_imb = stamp - np.arange(4,-1,-1)*SEC
        usable, _, _, imbalance = lookup(futures,at_imb)
        if not usable.all():
            continue
        a,b = np.searchsorted(t,[stamp-60*SEC,stamp],side='right')
        recent = (bid[a:b]+ask[a:b])/2
        width=recent.max()-recent.min()
        loc = (f[i,0]-recent.min())/width if width else .5
        basis_change = (f[i,0]/s[i,0]-f[i,3]/s[i,3])*10000
        used.add(block)
        yield stamp,1 if rfut[i,2]>0 else -1, {
            'futures_mids_bps':[round(float(x),2) for x in rfut[i]],
            'spot_mids_bps':[round(float(x),2) for x in rspot[i]],
            'spread_bps':round(float(spreads[i]),3), 'basis_change_15s_bps':round(float(basis_change),2),
            'position_in_last_60s_range':round(float(loc),3),
            'order_book_imbalance_last_5s':[round(float(x),2) for x in imbalance]
        }


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(folder, output, withheld):
    check_sources(folder, ('sources.json',))
    available = []
    for day in DAYS:
        for symbol in MARKETS:
            spot,_ = read_quotes(folder,day,symbol,'binance')
            futures,_ = read_quotes(folder,day,symbol,'binance-futures')
            for timestamp, trend, context in appearances(spot,futures,day):
                available.append(({'day':day,'symbol':symbol,'signal_us':timestamp,'trend':trend},context))
    Random(1419).shuffle(available)
    mapping = {}
    packets = []
    for i,(key,snapshot) in enumerate(available,1):
        label = f'S{i:02d}'
        mapping[label] = key
        packets.append({'id':label,**snapshot})
    write(output, {'lookback_columns_s':[1,5,15,60,120], 'cases':packets})
    write(withheld, {'packet_sha256':sha(output), 'source_manifest_sha256':sha(folder/'sources.json'),
                     'mapping':mapping})


def verify_decisions(packet, submitted, withheld):
    digest = sha(packet)
    if submitted['packet_sha256']!=digest or withheld['packet_sha256']!=digest:
        raise ValueError('decision_packet_mismatch')
    expected = {c['id'] for c in json.loads(packet.read_text())['cases']}
    rows = submitted['decisions']
    got = {row['id']:row['action'] for row in rows}
    if len(rows)!=len(got) or set(got)!=expected or set(withheld['mapping'])!=expected:
        raise ValueError('decision_coverage')
    if any(action not in ACTIONS for action in got.values()):
        raise ValueError('decision_action')
    return got


def score(folder, packet, decision_path, withheld_path, output):
    check_sources(folder, ('sources.json',))
    decisions = json.loads(decision_path.read_text())
    withheld = json.loads(withheld_path.read_text())
    if withheld['source_manifest_sha256']!=sha(folder/'sources.json'):
        raise ValueError('outcome_source_mismatch')
    actions = verify_decisions(packet, decisions, withheld)
    groups = defaultdict(list)
    for i,event in withheld['mapping'].items():
        groups[event['day'],event['symbol']].append((i,event))
    results = []
    for (day,symbol),events in groups.items():
        futures,_ = read_quotes(folder,day,symbol,'binance-futures')
        rules = replace(MARKETS[symbol], leverage=2, hold=120*SEC, stop_pct=.0025, target_pct=.004)
        for code,event in events:
            stamp = event['signal_us']
            rows = {'id':code,**event, 'decision':actions[code]}
            routes = {'GPT':ACTIONS[actions[code]],'direction':event['trend'],'reverse':-event['trend'],'WAIT':0}
            for mode,delay,slip in MODES:
                outcomes = {}
                for policy,side in routes.items():
                    outcomes[policy] = (simulate(futures,[(stamp,side)],1,delay,slip,rules=rules) if side
                                        else {'fills':[], 'skips':{'WAIT':1}})
                rows[mode] = outcomes
            results.append(rows)
    write(output, {'packet_sha256':sha(packet), 'decisions_sha256':sha(decision_path), 'results':results})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    prep=commands.add_parser('prepare')
    for name in ('archive','packet','withheld'):
        prep.add_argument(name,type=Path)
    grade=commands.add_parser('score')
    for name in ('archive','packet','decisions','withheld','output'):
        grade.add_argument(name,type=Path)
    args=parser.parse_args()
    if args.command=='prepare':
        prepare(args.archive,args.packet,args.withheld)
    else:
        score(args.archive,args.packet,args.decisions,args.withheld,args.output)


if __name__ == '__main__':
    main()
