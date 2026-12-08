"""Isolated, transactional paper limit/bracket lifecycle. No network or API keys."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import sqlite3
import time
from decimal import Decimal, ROUND_DOWN

from trading_bot.paper_wallet_ledger import PaperWalletLedger
from .ai_limit_phase_probe import TimedConnection
from trading_bot.ai_bracket_cancellation import describe as describe_cancellation
from .ai_limit_plan import canonical,digest,dec,positive,text,integer,quote,fresh,filters,validate,context,VERSION

APP_ID=0x41494252
CUSTOM={'bracket_meta','bracket_plans','bracket_inputs','bracket_fills','bracket_funding','bracket_messages','bracket_sources'}
BASE={'ledger_meta','wallet_state','ledger_events','ledger_postings','transfer_proposals'}
B='ai_bracket:'


class Book:
    def __init__(self,directory,*,clock=lambda:int(time.time()*1000),fault=lambda stage:None):
        self.root=Path(directory);self.clock=clock;self.fault=fault
        if self.root.is_symlink():raise ValueError('private_directory_required')
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.root.stat().st_uid!=os.geteuid() or self.root.stat().st_mode&0o077:raise ValueError('private_directory_required')
        path=self.root/'paper.sqlite'
        if path.is_symlink():raise ValueError('private_database_required')
        if path.exists():
            self.db=sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True,isolation_level=None,timeout=15,factory=TimedConnection)
            try:
                if self.db.execute('PRAGMA application_id').fetchone()[0]!=APP_ID:raise ValueError('wrong_paper_database')
                names={r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                if names!=BASE|CUSTOM:raise ValueError('paper_schema_changed')
                self.ledger=object.__new__(PaperWalletLedger);self.ledger.db=self.db;self.ledger.fault=lambda stage:None
                self.db.row_factory=sqlite3.Row
                if self.get('version')!=VERSION:raise ValueError('paper_policy_changed')
            except BaseException:self.db.close();raise
        else:
            self.ledger=PaperWalletLedger(path);self.db=self.ledger.db
            os.chmod(path,0o600)
            with self.ledger.transaction():
                self.db.execute('PRAGMA application_id='+str(APP_ID))
                self.db.execute('CREATE TABLE bracket_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_plans(id TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_inputs(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,payload TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_fills(id TEXT PRIMARY KEY,plan_id TEXT NOT NULL REFERENCES bracket_plans(id),kind TEXT NOT NULL,stamp INTEGER NOT NULL,qty TEXT NOT NULL,price TEXT NOT NULL,fee TEXT NOT NULL,reason TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_funding(id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,payload TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_sources(id TEXT PRIMARY KEY,capture TEXT NOT NULL)')
                self.db.execute('CREATE TABLE bracket_messages(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')
                self.db.execute("CREATE TRIGGER immutable_bracket_plan_payload BEFORE UPDATE OF id,payload ON bracket_plans BEGIN SELECT RAISE(ABORT,'immutable plan'); END")
                self.db.execute("CREATE TRIGGER immutable_bracket_plan_delete BEFORE DELETE ON bracket_plans BEGIN SELECT RAISE(ABORT,'immutable plan'); END")
                for table in ('bracket_inputs','bracket_fills','bracket_funding','bracket_messages','bracket_sources'):
                    for verb in ('UPDATE','DELETE'):
                        self.db.execute(f"CREATE TRIGGER immutable_{table}_{verb.lower()} BEFORE {verb} ON {table} BEGIN SELECT RAISE(ABORT,'immutable bracket evidence'); END")
                now=integer(clock());self.set('version',VERSION);self.set('paused',True);self.set('blocked',None);self.set('started_ms',now)
                self.set('funding_through',now-1);self.set('last_market',{})
                self.ledger._post('bracket:opening','RESEARCH_OPENING',{'virtual_only':True,'version':VERSION},
                    [(B+'free','USDT',Decimal(1000)),('external:research_capital','USDT',Decimal(-1000))],created=now/1000)
        self.db.execute('PRAGMA foreign_keys=ON');self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA busy_timeout=15000')
        self.verify()

    def close(self):self.db.close()
    def get(self,key,default=None):
        row=self.db.execute('SELECT value FROM bracket_meta WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def set(self,key,value):self.db.execute('INSERT OR REPLACE INTO bracket_meta VALUES(?,?)',(key,canonical(value)))
    def balance(self,name):return self.ledger.balance(B+name)
    def plans(self):return [(json.loads(r['payload']),json.loads(r['state'])) for r in self.db.execute('SELECT * FROM bracket_plans ORDER BY rowid')]
    def active(self):
        rows = self.db.execute("""
            SELECT payload, state FROM bracket_plans
            WHERE COALESCE(json_extract(state, '$.status'), '') NOT IN ('CLOSED', 'CANCELED')
            ORDER BY rowid LIMIT 2
        """).fetchall()
        if len(rows) > 1:
            raise ValueError('multiple_active_plans')
        if not rows:
            return None
        row = rows[0]
        state = json.loads(row['state'])
        if not isinstance(state, dict) or 'status' not in state:
            raise ValueError('missing_plan_status')
        return json.loads(row['payload']), state
    def save(self,p,s):self.db.execute('UPDATE bracket_plans SET state=? WHERE id=?',(canonical(s),p['plan_id']))
    def message(self,id,value):self.db.execute('INSERT OR IGNORE INTO bracket_messages VALUES(?,?)',(id,canonical(value)))

    @contextmanager
    def transaction(self):
        with self.ledger.transaction():
            yield
            if not getattr(self,'_grouped',False):
                if self.balance('free')<0:self.set('blocked','negative_paper_equity')
                self.verify();self.fault('before_commit')
        if not getattr(self,'_grouped',False):self.fault('after_commit')

    @contextmanager
    def grouped_transaction(self):
        if getattr(self,'_grouped',False):raise ValueError('nested_group_not_allowed')
        with self.transaction():
            self._grouped=True
            try:yield
            finally:self._grouped=False

    def post(self,id,kind,details,changes,now):
        entries=[(account if account.startswith('external:') else B+account,'USDT',v) for account,v in changes if v]
        if entries:self.ledger._post(id,kind,details,entries,created=now/1000)

    def verify(self):
        probe=getattr(self.db,'probe',None)
        with probe.phase('book_verify') if probe else nullcontext():return self._verify()

    def _verify(self):
        if not self.ledger.reconcile()['balanced']:raise ValueError('ledger_reconciliation_failed')
        expected=Decimal(1000)
        for row in self.db.execute('SELECT state FROM bracket_plans ORDER BY rowid'):
            state=json.loads(row['state']);expected+=dec(state['gross'])-dec(state['fees'])+dec(state['funding'])
        actual=sum((self.balance(k) for k in ('free','reserved','margin','funding_buffer')),Decimal(0))
        if actual!=expected:raise ValueError('paper_capital_mismatch')
        if any(self.balance(k)<0 for k in ('reserved','margin','funding_buffer')):raise ValueError('negative_reserve_or_margin')
        self.active()
        return {'balanced':True,'equity_before_unrealized':text(actual)}

    def pause(self,enabled=True):
        if type(enabled) is not bool:raise ValueError('invalid_pause')
        with self.transaction():
            self.set('paused',enabled);self.set('operator_pause_recorded',enabled)
            active=self.active()
            if enabled and active:
                p,s=active;self.cancel_entry(p,s,'PAUSE',self.clock());self.finalize(p,s,self.clock());self.save(p,s)

    def register_source(self,snapshot,capture):
        expected=context(capture,snapshot['quote'],snapshot['filters'],snapshot['news'],snapshot['as_of_ms'],candidate_policy=snapshot.get('candidate_policy','distance-rr-v1'))
        if expected!=snapshot:raise ValueError('source_context_recomputation_failed')
        with self.transaction():
            prior=self.db.execute('SELECT capture FROM bracket_sources WHERE id=?',(snapshot['snapshot_id'],)).fetchone()
            if prior:
                if json.loads(prior[0])!=capture:raise ValueError('source_capture_conflict')
            else:self.db.execute('INSERT INTO bracket_sources VALUES(?,?)',(snapshot['snapshot_id'],canonical(capture)))

    def accept(self,snapshot,decision,*,provenance,execution_quote=None):
        if not isinstance(provenance,dict) or set(provenance)!={'kind','response_id','model'} or provenance['kind'] not in ('fixture','budget_response'):raise ValueError('analyst_provenance_required')
        if not all(isinstance(provenance[k],str) and 1<=len(provenance[k])<=150 for k in ('response_id','model')):raise ValueError('analyst_provenance_required')
        with self.transaction():
            now=self.clock();ident=digest([snapshot.get('snapshot_id'),decision])
            prior=self.db.execute('SELECT payload,state FROM bracket_plans WHERE id=?',(ident,)).fetchone()
            if prior:
                oldplan=json.loads(prior[0])
                if oldplan['provenance']!=provenance or oldplan['snapshot']!=snapshot or oldplan['decision']!=decision:raise ValueError('plan_provenance_conflict')
                return json.loads(prior[1])
            p=validate(snapshot,decision,now)
            if provenance['kind']=='budget_response' and not self.db.execute('SELECT 1 FROM bracket_sources WHERE id=?',(snapshot['snapshot_id'],)).fetchone():raise ValueError('source_capture_not_registered')
            if p['direction']=='WAIT':
                self.set('analyst_last',{'status':'WAIT','symbol':p['symbol'],'thesis':decision['thesis'],'as_of_ms':now,'provenance':provenance})
                self.message(ident,{'status':'WAIT','thesis':decision['thesis'],'symbol':p['symbol']})
                return {'status':'WAIT','plan_id':ident}
            current=execution_quote or self.get('quote:'+p['symbol']) or snapshot['quote']
            quote(current,p['symbol'],now,entry=True);filters(snapshot['filters'],now)
            if not (dec(p['entry'])<dec(current['ask']) if p['direction']=='LONG' else dec(p['entry'])>dec(current['bid'])):raise ValueError('limit_would_take_now')
            if self.get('paused') or self.get('blocked') or self.active():raise ValueError('entry_paused_blocked_or_busy')
            due=self.get('next_due:'+p['symbol'])
            if now-self.get('funding_through')>120000 or (due is not None and due<=now and due>self.get('funding_through')) or (provenance['kind']=='budget_response' and due is None):raise ValueError('funding_coverage_missing')
            if self.balance('free')<dec(p['reserve']):raise ValueError('insufficient_paper_cash')
            p['provenance']=provenance
            self.set('analyst_last',{'status':'PLAN','symbol':p['symbol'],'thesis':decision['thesis'],'as_of_ms':now,'provenance':provenance})
            return self._reserve_plan(p, now, current)

    def _reserve_plan(self,p,now,current):
        ident=p['plan_id'];snapshot=p['snapshot']
        s={'status':'WORKING','armed_ms':now,'remaining':p['quantity'],'open_qty':'0','reserved':p['reserve'],
            'buffer':'0','gross':'0','fees':'0','funding':'0','opened_ms':None,'last_fill_ms':None,'close_reason':None}
        self.db.execute('INSERT INTO bracket_plans VALUES(?,?,?)',(ident,canonical(p),canonical(s)))
        self.post(ident+':reserve','LIMIT_RESERVE',{'plan_id':ident},[('free',-dec(p['reserve'])),('reserved',dec(p['reserve']))],now)
        self.set('quote:'+p['symbol'],current);self.set('filters:'+p['symbol'],snapshot['filters']);self.message(ident,{'status':'WORKING','plan_id':ident,'symbol':p['symbol']})
        return s

    def exit_slippage(self,p,reason):
        return dec(p['stop_slippage'])

    def retain_market_input(self,kind):
        return True

    def apply_trade(self,event,active):
        self.market('trade',event)

    def cancel_entry(self,p,s,reason,now,*,detail=None):
        value=dec(s['reserved'])
        if (value>0 or dec(s['remaining'])>0) and s.get('entry_cancellation') is None:
            causes=[reason]
            if reason=='EXPIRED_OR_PAUSED':
                causes=[]
                if now>=p['expires_ms']:causes.append('EXPIRED')
                if self.get('paused'):causes.append('PAUSE')
                if self.get('blocked'):causes.append('BLOCKED')
                if not causes:causes=[reason]
            record={'reason':reason,'causes':causes,'at_ms':now,'quantity':s['remaining'],
                'reserve_released_usdt':s['reserved'],'evidence':'recorded_at_cancellation','precise':causes!=['EXPIRED_OR_PAUSED']}
            if reason=='EXPIRED_OR_PAUSED':record['guards']={'expires_ms':p['expires_ms'],'paused':self.get('paused'),'blocked':self.get('blocked')}
            if detail is None and 'BLOCKED' in causes:detail=self.get('blocked')
            if detail is not None:record['detail']=detail
            if detail in ('quote_http_unconfirmed','quote_stream_unconfirmed'):
                diagnostic=self.get('last_quote_unconfirmed:'+p['symbol'])
                if diagnostic is not None and 0<=now-diagnostic.get('at_ms',0)<=2000:
                    record['quote_diagnostic']=diagnostic
            s['entry_cancellation']=record
            self.message(p['plan_id']+':entry-canceled',{'kind':'ENTRY_CANCELED','plan_id':p['plan_id'],'symbol':p['symbol'],**record})
        if value:
            self.post(p['plan_id']+':cancel-entry','CANCEL_REMAINDER',{'reason':reason},[('reserved',-value),('free',value)],now)
        s['remaining']='0';s['reserved']='0'
        if dec(s['open_qty'])==0 and s['opened_ms'] is None:s['status']='CANCELED'

    def finalize(self,p,s,now):
        if dec(s['remaining']) or dec(s['open_qty']):return
        if s['opened_ms'] is None:s['status']='CANCELED';return
        if self.get('blocked') or self.get('funding_through')<s['last_fill_ms']:
            s['status']='RECONCILING';return
        buffer=dec(s['buffer'])
        if buffer:self.post(p['plan_id']+':release-buffer','FUNDING_FINALIZED',{'through_ms':self.get('funding_through')},[('funding_buffer',-buffer),('free',buffer)],now)
        s['buffer']='0';s['status']='CLOSED';s['closed_ms']=now
        self.message(p['plan_id']+':closed',{'status':'CLOSED','plan_id':p['plan_id'],'net':text(dec(s['gross'])-dec(s['fees'])+dec(s['funding']))})

    def fill(self,p,s,kind,qty,price,stamp,key,reason):
        entry=dec(p['entry']);fee=qty*price*dec(p['fee']);side=1 if p['direction']=='LONG' else -1
        if kind=='ENTRY':
            value=qty*entry;buffer=value*dec(p['funding_buffer_rate']);reserved=value+fee+buffer
            s['remaining']=text(dec(s['remaining'])-qty);s['reserved']=text(dec(s['reserved'])-reserved)
            s['open_qty']=text(dec(s['open_qty'])+qty);s['buffer']=text(dec(s['buffer'])+buffer)
            if s['opened_ms'] is None:s['opened_ms']=stamp
            changes=[('reserved',-reserved),('margin',value),('fees',fee),('funding_buffer',buffer)]
            s['status']='PARTIAL' if dec(s['remaining']) else 'OPEN'
        else:
            self.cancel_entry(p,s,reason,stamp)
            value=qty*entry;gross=side*qty*(price-entry)
            s['open_qty']=text(dec(s['open_qty'])-qty);s['gross']=text(dec(s['gross'])+gross)
            changes=[('margin',-value),('free',value+gross-fee),('fees',fee),('external:price_pnl',-gross)]
        s['fees']=text(dec(s['fees'])+fee);s['last_fill_ms']=stamp
        self.db.execute('INSERT INTO bracket_fills VALUES(?,?,?,?,?,?,?,?)',(key,p['plan_id'],kind,stamp,text(qty),text(price),text(fee),reason))
        self.post(key,'PAPER_'+kind,{'plan_id':p['plan_id'],'reason':reason,'stamp':stamp,'qty':text(qty),'price':text(price)},changes,stamp)
        self.message(key,{'kind':kind,'reason':reason,'symbol':p['symbol'],'qty':text(qty),'price':text(price),'paper_only':True})
        if kind!='ENTRY':self.finalize(p,s,stamp)

    def protection_evidence(self,p,s,now,book,confirmed,checkpoint=None):
        value={'observed_ms':now,'observed_mono_ns':time.monotonic_ns(),'quote_confirmed':confirmed,
               'time_due_ms':s['opened_ms']+p['hold_ms'] if s['opened_ms'] is not None else None,
               'quote':{k:book.get(k) for k in ('id','event_ms','received_ms','bid','ask','mark','bid_qty','ask_qty')} if isinstance(book,dict) else None}
        if isinstance(book,dict) and type(book.get('event_ms')) is int:value['quote_age_ms']=now-book['event_ms']
        phase=getattr(self,'protection_phase_context',None)
        # Keep heavy phase history out of each public plan: the Telegram
        # reader has a bounded snapshot size. One private metadata ring is
        # sufficient for attribution; compact timestamps stay with the plan.
        if checkpoint is not None and phase is not None:
            history=self.get('protection_phase_history',[])
            self.set('protection_phase_history',(history+[{'plan_id':p['plan_id'],'kind':checkpoint,
                     'reason':s.get('close_reason'),**value,'phase_context':phase}])[-8:])
        return value

    def observe_protection_components(self,symbol,updates):
        """Latch fresh SL evidence even when the other component is missing.

        Only the existing writer calls this. No fill uses an incomplete pair.
        Event/source time is evidence, never a retrospective execution time.
        """
        if not updates:return
        with self.transaction():
            active=self.active()
            if not active or active[0]['symbol']!=symbol or not dec(active[1]['open_qty']):return
            p,s=active;now=self.clock();side=1 if p['direction']=='LONG' else -1
            for component in updates:
                stamps=[component['source_ms'],component['event_ms']]
                if (not all(0<=now-t<=5000 for t in stamps)
                        or not max(stamps)<=component['received_ms']<=now
                        or min(stamps)<s['opened_ms']):continue
                raw=component['source']
                value=raw['p'] if component['kind']=='mark' else raw['b' if side==1 else 'a']
                if side*(dec(value)-dec(p['stop']))>0:continue
                s['close_reason']='SL';s['status']='EXIT_PENDING';self.cancel_entry(p,s,'SL',now)
                if not s.get('sl_observation'):
                    s['sl_observation']={'observed_ms':now,'component':component}
                if not s.get('protection_trigger'):
                    s['protection_trigger']={'reason':'SL','component':component,
                        **self.protection_evidence(p,s,now,self.get('quote:'+symbol),False,'trigger')}
                self.save(p,s)
                break

    def protect(self,p,s,now):
        if not dec(s['open_qty']):return
        book=self.get('quote:'+p['symbol'])
        try:
            if self.get('quote_execution_unconfirmed:'+p['symbol']):raise ValueError('public_quote_stream_unconfirmed')
            quote(book,p['symbol'],now)
        except (ValueError,TypeError,KeyError):
            # Diagnose an unavailable protective quote, never execute it.
            if not s.get('protection_wait'):
                s['protection_wait']=self.protection_evidence(p,s,now,book,False,'quote_wait')
            if s.get('close_reason') and not s.get('protection_trigger'):
                s['protection_trigger']={'reason':s['close_reason'],**self.protection_evidence(p,s,now,book,False,'trigger')}
            return
        wait=s.pop('protection_wait',None)
        if wait is not None:
            recovered=self.protection_evidence(p,s,now,book,True,'quote_recovered')
            interval={'from_ms':wait['observed_ms'],'through_ms':now,
                      'from_mono_ns':wait['observed_mono_ns'],'through_mono_ns':recovered['observed_mono_ns'],
                      'previous_quote_id':(wait.get('quote') or {}).get('id'),
                      'recovered_quote_id':book.get('id')}
            s['protection_wait_history']=(s.get('protection_wait_history',[])+[interval])[-4:]
        side=1 if p['direction']=='LONG' else -1;mark=dec(book['mark'])
        if side*(mark-dec(p['stop']))<=0 or side*(dec(book['bid' if side==1 else 'ask'])-dec(p['stop']))<=0:s['close_reason']='SL'
        if s['opened_ms'] is not None and now>=s['opened_ms']+p['hold_ms'] and not s['close_reason']:s['close_reason']='TIME'
        if not s['close_reason']:return
        if not s.get('protection_trigger'):
            s['protection_trigger']={'reason':s['close_reason'],**self.protection_evidence(p,s,now,book,True,'trigger')}
        s['status']='EXIT_PENDING';self.cancel_entry(p,s,s['close_reason'],now)
        sidekey='bid' if side==1 else 'ask';liquidity=book.get('liquidity_id',book['id'])
        if liquidity.startswith('ws-partial-depth:'):
            # Exact visible exit-side price/quantity is not replenished by
            # deeper/opposite-side updates, mark-only updates or restart.
            liquidity=digest(['ws-partial-side',p['symbol'],sidekey,book[sidekey],book[sidekey+'_qty']])
        consumed=self.get('used-quote:'+p['symbol']+':'+liquidity+':'+sidekey,'0')
        available=max(Decimal(0),dec(book[sidekey+'_qty'])-dec(consumed));step=dec(p['snapshot']['filters']['step_size'])
        qty=(min(dec(s['open_qty']),available)/step).to_integral_value(rounding=ROUND_DOWN)*step
        if qty<=0:return
        price=dec(book[sidekey])*(1-side*self.exit_slippage(p,s['close_reason']))
        key='market:'+p['plan_id']+':'+book['id']+':'+s['open_qty']
        s['last_protective_execution']={'reason':s['close_reason'],'quantity':text(qty),'price':text(price),
                                        **self.protection_evidence(p,s,now,book,True,'execution')}
        self.fill(p,s,'EXIT',qty,price,now,key,s['close_reason'])
        self.set('used-quote:'+p['symbol']+':'+liquidity+':'+sidekey,text(dec(consumed)+qty))

    def trade_gap(self,symbol,detail,*,evidence=None,phase_evidence=None,held_plan_id=None):
        with self.transaction():
            now=self.clock();record={'kind':'DATA_GAP','symbol':symbol,'detail':str(detail)[:160],'at_ms':now}
            if evidence is not None:record['source']=evidence
            if phase_evidence is not None:self.set('last_gap_phase_diagnostics',{'symbol':symbol,'at_ms':now,'diagnostics':phase_evidence})
            active=self.active()
            at_risk=active and active[0]['symbol']==symbol and (
                dec(active[1]['open_qty']) or dec(active[1]['remaining']))
            idle_key='idle_trade_gap_logged_ms:'+symbol
            last_idle=self.get(idle_key)
            if at_risk or last_idle is None or now-last_idle>=60000:
                self.message('trade-gap:'+symbol+':'+str(now),record)
                if not at_risk:self.set(idle_key,now)
            self.set('last_trade_gap',record)
            if active and active[0]['symbol']==symbol:
                p,s=active
                if (held_plan_id==p['plan_id'] and s['opened_ms'] is None
                    and not dec(s['open_qty']) and now<p['expires_ms']
                    and not self.get('paused') and not self.get('blocked')):
                    return
                self.cancel_entry(p,s,'TRADE_GAP',now);self.protect(p,s,now)
                self.finalize(p,s,now);self.save(p,s)

    def hold_unconfirmed_backlog(self,symbol,*,detail='trade_backlog_unconfirmed'):
        # A full page cannot prove the cursor has reached the live stream.
        # Cancel unfilled entry only; open exposure remains protected.
        with self.transaction():
            active=self.active()
            if active and active[0]['symbol']==symbol:
                p,s=active;now=self.clock()
                self.cancel_entry(p,s,'ENTRY_EVIDENCE_STALE',now,detail=detail)
                self.protect(p,s,now);self.finalize(p,s,now);self.save(p,s)

    def hold_unconfirmed_filters(self,symbol):
        # Never leave an entry executable after its filter refresh deadline.
        # Open exposure and its quote-based protection remain in force.
        with self.transaction():
            active=self.active()
            if active and active[0]['symbol']==symbol:
                p,s=active;now=self.clock()
                self.cancel_entry(p,s,'ENTRY_EVIDENCE_STALE',now,detail='filters_refresh_unconfirmed')
                self.protect(p,s,now);self.finalize(p,s,now);self.save(p,s)

    def refresh_filters(self,symbol,value):
        with self.transaction():
            filters(value,self.clock())
            old=self.get('filters:'+symbol)
            changed=old and {k:v for k,v in old.items() if k!='as_of_ms'}!={k:v for k,v in value.items() if k!='as_of_ms'}
            self.set('filters:'+symbol,value)
            active=self.active()
            if changed and active and active[0]['symbol']==symbol:
                p,s=active;self.cancel_entry(p,s,'FILTERS_CHANGED',self.clock());self.finalize(p,s,self.clock());self.save(p,s)

    def pulse(self):
        with self.transaction():
            now=self.clock();active=self.active()
            if not active:return
            p,s=active
            if now>=p['expires_ms'] or self.get('paused') or self.get('blocked'):self.cancel_entry(p,s,'EXPIRED_OR_PAUSED',now)
            if dec(s['open_qty']) and s['opened_ms'] is not None and now>=s['opened_ms']+p['hold_ms']:
                s['close_reason']=s['close_reason'] or 'TIME';s['status']='EXIT_PENDING';self.cancel_entry(p,s,s['close_reason'],now)
            self.protect(p,s,now);self.finalize(p,s,now);self.save(p,s)

    def request_close(self,plan_id):
        with self.transaction():
            active=self.active()
            if not active or active[0]['plan_id']!=plan_id:raise ValueError('active_plan_missing')
            p,s=active;now=self.clock();self.cancel_entry(p,s,'MANUAL',now)
            if dec(s['open_qty']):s['close_reason']='MANUAL';s['status']='EXIT_PENDING';self.protect(p,s,now)
            self.finalize(p,s,now);self.save(p,s)

    def market(self,kind,event):
        if kind not in ('quote','trade'):raise ValueError('market_kind')
        symbol=event.get('symbol')
        if symbol not in ('BTCUSDT','ETHUSDT','SOLUSDT') or not isinstance(event.get('id'),str) or not 1<=len(event['id'])<=120:raise ValueError('market_identity')
        key=kind+':'+symbol+':'+event['id'];fingerprint=digest({k:v for k,v in event.items() if k!='received_ms'})
        with self.transaction():
            old=self.db.execute('SELECT fingerprint FROM bracket_inputs WHERE id=?',(key,)).fetchone()
            if old:
                if old[0]!=fingerprint:raise ValueError('market_event_revision')
                return {'status':'duplicate'}
            now=self.clock();fresh(event,now)
            if kind=='quote':quote(event,symbol,now)
            else:
                if set(event)!={'id','symbol','event_ms','received_ms','price','qty','buyer_maker'} or type(event['buyer_maker']) is not bool:raise ValueError('trade_shape')
                positive(event['price']);positive(event['qty'])
            times=self.get('last_market');stream=kind+':'+symbol
            if event['event_ms']<times.get(stream,0):raise ValueError('market_out_of_order')
            times[stream]=event['event_ms'];self.set('last_market',times)
            if kind=='quote':self.set('quote:'+symbol,event)
            active=self.active()
            # When no position or entry exists, there is no financial action to
            # replay. Keep the latest quote, monotonic timestamp and feed cursor,
            # but do not accumulate an unbounded archive of idle market ticks.
            # Once a plan exists every relevant tick is durably recorded before
            # any execution/protection, preserving revision and replay checks.
            if not active or active[0]['symbol']!=symbol:return {'status':'recorded'}
            if self.retain_market_input(kind):
                self.db.execute('INSERT INTO bracket_inputs VALUES(?,?,?)',(key,fingerprint,canonical(event)))
            p,s=active
            if now>=p['expires_ms'] or self.get('paused') or self.get('blocked'):self.cancel_entry(p,s,'EXPIRED_OR_PAUSED',now)
            # Protection has priority over discretionary TP and new entry.
            self.protect(p,s,now)
            if kind=='trade' and event['event_ms']>s['armed_ms'] and not s['close_reason']:
                side=1 if p['direction']=='LONG' else -1;price=dec(event['price']);step=dec(p['snapshot']['filters']['step_size'])
                volume=(dec(event['qty'])/step).to_integral_value(rounding=ROUND_DOWN)*step
                entry_cross=price<dec(p['entry']) if side==1 else price>dec(p['entry'])
                target_cross=price>dec(p['target']) if side==1 else price<dec(p['target'])
                if dec(s['open_qty']) and target_cross and event['buyer_maker']==(side==-1):
                    qty=min(dec(s['open_qty']),volume)
                    if qty>0:self.fill(p,s,'EXIT',qty,dec(p['target']),event['event_ms'],key+':target','TP')
                elif dec(s['remaining']) and entry_cross and event['buyer_maker']==(side==1) and event['event_ms']<p['expires_ms']:
                    try:
                        if self.get('quote_execution_unconfirmed:'+symbol):raise ValueError('public_quote_stream_unconfirmed')
                        quote(self.get('quote:'+symbol),symbol,now,entry=True);filters(self.get('filters:'+symbol),now)
                        due=self.get('next_due:'+symbol)
                        if now-self.get('funding_through')>120000 or (due is not None and due<=now and due>self.get('funding_through')):raise ValueError('funding_coverage_stale')
                    except (ValueError,TypeError,KeyError) as error:
                        detail=str(error) if str(error) in ('stale_or_future_market_data','stale_filters','funding_coverage_stale','mark_price_divergence','entry_book_liquidity_missing') else 'entry_evidence_invalid'
                        self.cancel_entry(p,s,'ENTRY_EVIDENCE_STALE',now,detail=detail);volume=Decimal(0)
                    qty=min(dec(s['remaining']),volume)
                    if qty>0:self.fill(p,s,'ENTRY',qty,dec(p['entry']),event['event_ms'],key+':entry','LIMIT_TRADE_THROUGH')
                    self.protect(p,s,now)
            self.finalize(p,s,now);self.save(p,s)
            return {'status':s['status']}

    def quantity_at(self,plan_id,stamp):
        fills=self.db.execute('SELECT * FROM bracket_fills WHERE plan_id=? AND stamp<=? ORDER BY rowid',(plan_id,stamp)).fetchall()
        qty=sum((dec(f['qty'])*(1 if f['kind']=='ENTRY' else -1) for f in fills if f['kind']=='ENTRY' or f['stamp']<stamp),Decimal(0))
        return qty,any(f['stamp']==stamp for f in fills)

    def funding(self,start_ms,through_ms,events):
        with self.transaction():
            now=self.clock();integer(start_ms);integer(through_ms)
            if not start_ms<=self.get('funding_through')+1<=through_ms+1 or through_ms>now:raise ValueError('funding_coverage_gap_or_future')
            if not isinstance(events,list) or len(events)>100:raise ValueError('funding_shape')
            seen=set()
            for event in events:
                if set(event)!={'symbol','event_ms','rate','mark'} or event['symbol'] not in ('BTCUSDT','ETHUSDT','SOLUSDT'):raise ValueError('funding_shape')
                stamp=integer(event['event_ms']);rate=dec(event['rate']);positive(event['mark'])
                if not start_ms<=stamp<=through_ms or abs(rate)>1:raise ValueError('funding_window')
                key=event['symbol']+':'+str(stamp)
                if key in seen:raise ValueError('duplicate_funding')
                seen.add(key);old=self.db.execute('SELECT fingerprint FROM bracket_funding WHERE id=?',(key,)).fetchone()
                if old and old[0]!=digest(event):
                    self.set('blocked','funding_history_conflict');self.message('funding-conflict:'+digest(event),{'status':'BLOCKED','reason':'funding_history_conflict'})
                    return {'status':'funding_history_conflict'}
                if old:continue
                if stamp<=self.get('funding_through') and any(p['symbol']==event['symbol'] and self.quantity_at(p['plan_id'],stamp)[0]>0 for p,s in self.plans()):
                    self.set('blocked','late_missing_funding_event');return {'status':'late_missing_funding_event'}
                self.db.execute('INSERT INTO bracket_funding VALUES(?,?,?)',(key,digest(event),canonical(event)))
                for p,s in self.plans():
                    if p['symbol']!=event['symbol']:continue
                    qty,ambiguous=self.quantity_at(p['plan_id'],stamp)
                    if qty<=0:continue
                    side=1 if p['direction']=='LONG' else -1;value=-side*qty*dec(event['mark'])*rate
                    if ambiguous:value=min(value,Decimal(0))
                    if value:self.post('funding:'+key+':'+p['plan_id'],'FUNDING',event,[('free',value),('external:funding',-value)],now)
                    s['funding']=text(dec(s['funding'])+value);self.save(p,s)
            self.set('funding_through',max(through_ms,self.get('funding_through')))
            for p,s in self.plans():
                if s['status']=='RECONCILING':self.finalize(p,s,now);self.save(p,s)
            if self.balance('free')<0:self.set('blocked','negative_paper_equity')
            return {'status':'covered','through_ms':self.get('funding_through')}

    def snapshot(self):
        probe=getattr(self.db,'probe',None)
        with probe.phase('book_snapshot') if probe else nullcontext():return self._snapshot()

    def _snapshot(self):
        with self.ledger.transaction():
            self.verify();now=self.clock();items=[]
            for p,s in self.plans():
                items.append({'plan_id':p['plan_id'],'symbol':p['symbol'],'direction':p['direction'],'entry':p['entry'],'stop':p['stop'],'target':p['target'],
                    'provenance':p['provenance'],'thesis':p['decision']['thesis'],'expires_ms':p['expires_ms'],**s,'entry_cancellation':describe_cancellation(self.db,p,s),
                    'net_provisional':text(dec(s['gross'])-dec(s['fees'])+dec(s['funding']))})
            return {'version':VERSION,'paper_only':True,'as_of_ms':now,'paused':self.get('paused'),'blocked':self.get('blocked'),
                'quote_asof_ms':{sym:(self.get('quote:'+sym) or {}).get('event_ms') for sym in ('BTCUSDT','ETHUSDT','SOLUSDT')},'api_summary':self.get('last_api_summary'),'funding_through_ms':self.get('funding_through'),'analyst_last':self.get('analyst_last'),'balances':{k:text(self.balance(k)) for k in ('free','reserved','margin','funding_buffer')},
                'plans':items[-30:],'fills':self.db.execute('SELECT count(*) FROM bracket_fills').fetchone()[0],'ledger_balanced':True,
                'execution_model':'strict_trade_through_and_book_market_not_exchange_fills'}

    def backup(self,target):
        target=Path(target)
        if target.exists():raise ValueError('backup_target_exists')
        with sqlite3.connect(target) as dst:self.db.backup(dst)
        with sqlite3.connect(target) as check:
            if check.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('backup_integrity')
        os.chmod(target,0o600)
        return target
