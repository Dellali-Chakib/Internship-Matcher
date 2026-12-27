"""Compact durable listener and at-least-once outbox; no private computation."""
import copy
from datetime import datetime
from uuid import UUID
import re
import math
from time import perf_counter
from .gitstore import OpsError,digest,canonical
from .contracts import validate_dispatch,validate_receipt,stamp,SOURCE,UPSTREAM
from ..schemas import validate_dataset
from ..upstream import git_blob_sha,valid_sha
from ..queue import reconcile_records
from ..freshness import FilterPolicy

FIELDS={'id','source','category','company_name','title','active','is_visible','date_posted','date_updated','url','company_url','locations','terms','degrees','sponsorship'}
ROOT_KEYS={'schema_version','source','records','index','queue','outbox','checked_at'}

def validate_state(s):
    if not s:return
    if not isinstance(s,dict) or set(s)-{'dispatch_budget','monthly_dispatch_budget'}!=ROOT_KEYS or type(s['schema_version']) is not int or s['schema_version']!=1:raise OpsError('invalid_public_state')
    if 'monthly_dispatch_budget' in s:
        month=s['monthly_dispatch_budget']
        if (not isinstance(month,dict) or set(month)!={'month','reserved_minutes'}
                or not re.fullmatch(r'[0-9]{4}-[0-9]{2}',str(month['month']))
                or type(month['reserved_minutes']) is not int or not 0<=month['reserved_minutes']<=1800):
            raise OpsError('invalid_monthly_dispatch_budget')
    if 'dispatch_budget' in s:
        budget=s['dispatch_budget']
        if (not isinstance(budget,dict) or set(budget)!={'day','attempts'}
                or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',str(budget['day']))
                or type(budget['attempts']) is not int or not 0<=budget['attempts']<=4):
            raise OpsError('invalid_dispatch_budget')
    if set(s['source'])!={'commit','blob'} or not all(valid_sha(v) for v in s['source'].values()):raise OpsError('invalid_source_identity')
    for row in s['records']:
        if set(row)-FIELDS:raise OpsError('public_field_not_allowed')
    if s['records']:validate_dataset(canonical(s['records']),now=datetime.fromisoformat(s['checked_at']))
    # Queue rows are a strict projection of validated PUBLIC source/filter output.
    permitted={'id','company','role','locations','application_url','source_posted_at','original_posted_at','normalized_category','classification','reason_codes','content_fingerprint','active','is_visible','terms','degrees','sponsorship','first_seen_at'}
    if len(s['queue'])>10000 or len(s['outbox'])>1000 or any(set(row)!=permitted for row in s['queue']):raise OpsError('public_queue_not_allowlisted')
    index=s['index']
    if set(index)!={'schema_version','reconciled_at','policy_fingerprint','index','pending_ids','review_ids'}:raise OpsError('public_index_not_allowlisted')
    for identifier,entry in index['index'].items():
        if str(UUID(identifier))!=identifier or set(entry)!={'fingerprint','posted_at','first_seen_at','last_seen_at','active','visible','present'} or not re.fullmatch('[0-9a-f]{64}',entry['fingerprint']):raise OpsError('invalid_public_index')
        if any(type(entry[k]) is not bool for k in ['active','visible','present']) or any(type(entry[k]) not in {int,float} or not math.isfinite(entry[k]) for k in ['posted_at','first_seen_at','last_seen_at']):raise OpsError('invalid_public_index_types')
    if set(index['pending_ids']+index['review_ids'])-set(index['index']):raise OpsError('invalid_queue_index')
    if any(not re.fullmatch('[0-9a-f]{64}',batch) for batch in s['outbox']):raise OpsError('invalid_batch_id')
    for batch in s['outbox'].values():
        if set(batch)!={'ids','inputs','created_at','expires_at','attempts','status','next_attempt_at','receipt','last_error','timestamps'}:raise OpsError('invalid_outbox')
        if not isinstance(batch['ids'],list) or not 1<=len(batch['ids'])<=20 or len(set(batch['ids']))!=len(batch['ids']) or any(str(UUID(i))!=i for i in batch['ids']) or set(batch['inputs'])!=set(batch['ids']) or any(not re.fullmatch('[0-9a-f]{64}',v) for v in batch['inputs'].values()):raise OpsError('invalid_outbox_ids')
        if set(batch['timestamps'])!={'dispatch_requested_at','dispatch_accepted_at'}:raise OpsError('public_timestamps_not_allowlisted')
        for value in batch['timestamps'].values():
            if value is not None:stamp(value)
        if batch['receipt'] and set(batch['receipt'])!={'schema_version','batch_id','received_at','next_wake_at'}:raise OpsError('receipt_not_allowlisted')
        if batch['last_error'] not in {None,'dispatch_disabled','dispatch_credentials_missing','dispatch_authentication_failure','dispatch_rate_limited','dispatch_temporary_failure','dispatch_ambiguous_timeout','dispatch_unexpected_response'}:raise OpsError('public_error_not_allowlisted')
        if batch['status'] not in {'pending','accepted','received','ambiguous','expired','blocked'} or not 0<=batch['attempts']<=6:raise OpsError('invalid_outbox_status')

def project(row,source):
    keys=['id','company','role','locations','application_url','source_posted_at','original_posted_at','normalized_category','classification','reason_codes','content_fingerprint','first_seen_at']
    return {**{k:row[k] for k in keys},'active':source['active'],'is_visible':source['is_visible'],'terms':source['terms'],'degrees':source.get('degrees',[]),'sponsorship':source['sponsorship']}

class Listener:
    def __init__(self,store,client,*,clock,policy=None):self.store=store;self.client=client;self.clock=clock;self.policy=policy or FilterPolicy()
    def check(self):
        began=perf_counter();request_start=self.client.request_count;now=self.clock();head,doc,_=self.store.read();old=doc['data'];revision=self.client.revision()
        changed=not old or old['source']['blob']!=revision.blob_sha
        if changed:
            raw=self.client.fetch(revision)
            if git_blob_sha(raw)!=revision.blob_sha:raise OpsError('upstream_blob_mismatch')
            records=validate_dataset(raw,now=now)
            records=[{k:v for k,v in r.items() if k in FIELDS} for r in records if now.timestamp()-self.policy.max_age_hours*3600<r['date_posted']<=now.timestamp()+300]
        else:records=[r for r in old['records'] if now.timestamp()-self.policy.max_age_hours*3600<r['date_posted']<=now.timestamp()+300]
        def update(s,files):
            if s and s['source']!=old['source']:raise OpsError('source_changed_concurrently_retry_listener')
            previous=s.get('index');report,index=reconcile_records(records,now=now,policy=self.policy,previous=previous)
            sources={str(UUID(r['id'])):r for r in records};queue=[project(r,sources[r['id']]) for r in sorted(report['candidates']+report['review_candidates'],key=lambda r:(-r['original_posted_at'],r['id']))]
            outbox=copy.deepcopy(s.get('outbox',{}));active={r['id']:r for r in queue}
            outbox={k:b for k,b in outbox.items() if b['expires_at']>now.timestamp()-86400}
            for b in outbox.values():
                if not any(i in active and active[i]['content_fingerprint']==b['inputs'].get(i) for i in b['ids']) or b['expires_at']<=now.timestamp():b['status']='expired'
            covered={(i,b['inputs'][i]) for b in outbox.values() if b['status']!='expired' for i in b['ids']}
            new=[r for r in queue if (r['id'],r['content_fingerprint']) not in covered]
            for offset in range(0,len(new),20):
                rows=new[offset:offset+20];inputs={r['id']:r['content_fingerprint'] for r in rows};batch=digest(inputs)
                outbox[batch]={'ids':[r['id'] for r in rows],'inputs':inputs,'created_at':now.isoformat(),'expires_at':max(r['original_posted_at']+self.policy.max_age_hours*3600 for r in rows),'attempts':0,'status':'pending','next_attempt_at':now.timestamp(),'receipt':None,'last_error':None,'timestamps':{'dispatch_requested_at':None,'dispatch_accepted_at':None}}
            # Only compact recent identities survive; unchanged checks do not churn last_seen.
            index['index']={i:v for i,v in index['index'].items() if v['posted_at']>now.timestamp()-7*86400}
            if not changed and previous:
                for i,v in index['index'].items():
                    if i in previous['index']:v['last_seen_at']=previous['index'][i]['last_seen_at']
                index['reconciled_at']=previous['reconciled_at']
            checked=now.isoformat() if changed or not s or now.timestamp()-datetime.fromisoformat(s['checked_at']).timestamp()>=3600 else s['checked_at']
            source_commit=revision.commit_sha if changed or checked!=s.get('checked_at') else s['source']['commit']
            s.update(schema_version=1,source={'commit':source_commit,'blob':revision.blob_sha},records=records,index=index,queue=queue,outbox=outbox,checked_at=checked)
            return {'source_changed':changed,'queued':len(queue),'outbox_pending':sum(b['status'] in {'pending','accepted','ambiguous'} for b in outbox.values())}
        commit,result=self.store.transact(update);return {**result,'state_commit':commit,'request_count':self.client.request_count-request_start,'elapsed_seconds':perf_counter()-began,'detector_started_at':now.isoformat()}
    def due(self):
        head,doc,_=self.store.read();s=doc['data'];now=self.clock();payloads=[]
        if not s:return []
        for batch,b in sorted(s['outbox'].items(),key=lambda pair:(-max((r['original_posted_at'] for r in s['queue'] if r['id'] in pair[1]['ids']),default=0),pair[0])):
            receipt=b['receipt'];deadline=receipt['next_wake_at'] if receipt else b['next_attempt_at']
            if receipt and deadline is not None:
                deadline=max(deadline,b['next_attempt_at'] or 0)
            ids=[r['id'] for r in s['queue'] if r['id'] in b['ids'] and r['content_fingerprint']==b['inputs'][r['id']] and 0<=now.timestamp()-r['original_posted_at']<self.policy.max_age_hours*3600 and r['active'] and r['is_visible']]
            if not ids or b['status'] in {'expired','blocked'} or deadline is None or deadline>now.timestamp() or b['attempts']>=6:continue
            p={'schema_version':1,'batch_id':batch,'source_repository':SOURCE,'upstream_repository':UPSTREAM,'upstream_branch':'dev','source_commit':s['source']['commit'],'source_blob':s['source']['blob'],'queue_commit':head,'candidate_ids':ids,'created_at':now.isoformat(),'trigger_reason':'due_recovery' if receipt else 'retry' if b['attempts'] else 'new_candidates'}
            payloads.append(validate_dispatch(p,now))
        return payloads[:2]
    def deliver(self,transport,*,daily_runs=2,monthly_minutes=None,reserved_minutes_per_run=15):
        # Reserve worst-case 15 minutes for each dispatch before any request.
        if type(daily_runs) is not int or not 1<=daily_runs<=4:
            raise OpsError('invalid_dispatch_limit')
        if monthly_minutes is not None and (type(monthly_minutes) is not int or not 15<=monthly_minutes<=1800 or type(reserved_minutes_per_run) is not int or not 1<=reserved_minutes_per_run<=15):
            raise OpsError('invalid_dispatch_minute_limit')
        results=[]
        for p in self.due()[:1]:
            # Persist intent BEFORE transport. An interrupted request remains due again.
            def reserve(s,_):
                b=s['outbox'][p['batch_id']]
                if (b['status'] in {'blocked','expired'} or b['next_attempt_at'] is None
                        or b['next_attempt_at']>self.clock().timestamp() or b['attempts']>=6):return False
                day=self.clock().date().isoformat()
                budget=s.get('dispatch_budget')
                if budget and budget['day']>day:return False
                if not budget or budget['day']!=day:
                    budget=s['dispatch_budget']={'day':day,'attempts':0}
                if budget['attempts']>=daily_runs:return False
                if monthly_minutes is not None:
                    month=day[:7];monthly=s.get('monthly_dispatch_budget')
                    if monthly and monthly['month']>month:return False
                    if not monthly or monthly['month']!=month:
                        prior=budget['attempts']*reserved_minutes_per_run if budget['day']==day else 0
                        monthly=s['monthly_dispatch_budget']={'month':month,'reserved_minutes':prior}
                    if monthly['reserved_minutes']+reserved_minutes_per_run>monthly_minutes:return False
                budget['attempts']+=1
                if monthly_minutes is not None:monthly['reserved_minutes']+=reserved_minutes_per_run
                b['attempts']+=1;b['timestamps']['dispatch_requested_at']=self.clock().isoformat();b['status']='ambiguous';b['next_attempt_at']=self.clock().timestamp()+300;return True
            _,admitted=self.store.transact(reserve)
            if not admitted:continue
            try:outcome=transport.send(p);status='accepted' if outcome=='accepted' else 'ambiguous';code=None
            except OpsError as exc:status='blocked' if exc.code=='dispatch_authentication_failure' else 'ambiguous';code=exc.code
            def finish(s,_):
                b=s['outbox'][p['batch_id']]
                if status=='accepted':b['timestamps']['dispatch_accepted_at']=self.clock().isoformat()
                if b['status']!='received':
                    delay=max(300*2**(b['attempts']-1),getattr(transport,'retry_after',0))
                    b.update(status=status,last_error=code,next_attempt_at=self.clock().timestamp()+delay)
            self.store.transact(finish);results.append({'batch_id':p['batch_id'],'status':status})
        return results
    def receipt(self,value):
        validate_receipt(value,self.clock())
        def accept(s,_):
            b=s['outbox'].get(value['batch_id'])
            if b is None:raise OpsError('unknown_receipt_batch')
            if b['receipt'] and b['receipt']['received_at']>value['received_at']:raise OpsError('stale_receipt')
            b.update(status='received',receipt=value,next_attempt_at=value['next_wake_at'],attempts=0);return {'received':True}
        return self.store.transact(accept)
