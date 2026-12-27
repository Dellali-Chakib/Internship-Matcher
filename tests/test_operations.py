"""Public-only durability/dispatch tests. Synthetic local Git remotes, no credentials."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from datetime import UTC,datetime,timedelta
from uuid import UUID
from urllib.error import HTTPError,URLError
from io import BytesIO
from internship_matcher.operations.gitstore import GitStore,OpsError,canonical,digest
from internship_matcher.operations.listener import Listener,validate_state
from internship_matcher.operations.contracts import validate_dispatch,validate_receipt
from internship_matcher.operations.dispatch import WorkflowDispatch
from internship_matcher.upstream import Revision,git_blob_sha
from scripts.public_listener import daily_dispatch_limit
NOW=datetime(2026,12,9,20,tzinfo=UTC)

def row(n=1,**kw):
    return {**dict(id=str(UUID(int=n)),source='test',category='Software',company_name='Example Employer',title='Backend Intern',active=True,is_visible=True,date_posted=int(NOW.timestamp())-60,date_updated=int(NOW.timestamp())-30,url='https://example.invalid/jobs/'+str(n),company_url='',locations=['Example City'],terms=['Summer 2027'],degrees=[],sponsorship='Other'),**kw}

class Upstream:
    def __init__(self,rows):self.rows=rows;self.request_count=0;self.downloads=0
    def revision(self):self.request_count+=2;raw=canonical(self.rows);return Revision(digest(self.rows)[:40],git_blob_sha(raw),len(raw))
    def fetch(self,rev):self.request_count+=1;self.downloads+=1;return canonical(self.rows)

class Fixture(unittest.TestCase):
    def setUp(self):
        Path('.tmp').mkdir(exist_ok=True);self.tmp=tempfile.TemporaryDirectory(dir='.tmp');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.now=NOW
        self.remote=self.root/'public.git';subprocess.run(['git','init','--bare',str(self.remote)],capture_output=True,check=True);(self.remote/'.phase7-synthetic').write_text(json.dumps({'repository':'Dellali-Chakib/Internship-Matcher','scope':'public'}));self.store=self.backend();self.source=Upstream([row()]);self.listener=Listener(self.store,self.source,clock=lambda:self.now)
    def backend(self):return GitStore(self.remote,'public',scratch=self.root/'scratch',initialize=True,validator=validate_state)
    def payload(self):self.listener.check();return self.listener.due()[0]

class ListenerTests(Fixture):
    def test_hosted_budget_survives_refresh_and_ambiguous_attempts(self):
        class Transport:
            def send(self,p):raise OpsError('dispatch_ambiguous_timeout')
        self.listener.check()
        for count in (1,1,0):
            other=Listener(self.backend(),self.source,clock=lambda:self.now)
            other.check()
            self.assertEqual(len(other.deliver(Transport())),count)
            self.now+=timedelta(minutes=6)
        with self.assertRaises(OpsError):other.deliver(Transport(),daily_runs=0)

    def test_initial_fresh_queue(self):self.assertEqual(self.listener.check()['queued'],1)
    def test_independent_runner_restore(self):self.listener.check();self.assertEqual(len(self.backend().read()[1]['data']['queue']),1)
    def test_unchanged_no_full_download(self):self.listener.check();self.listener.check();self.assertEqual(self.source.downloads,1)
    def test_changed_blob(self):self.listener.check();self.source.rows.append(row(2));self.assertEqual(self.listener.check()['queued'],2);self.assertEqual(self.source.downloads,2)
    def test_invalid_snapshot_preserves_checkpoint(self):
        self.listener.check();head=self.store.read()[0];self.source.rows=[{'bad':True}]
        with self.assertRaises(Exception):self.listener.check()
        self.assertEqual(self.store.read()[0],head)
    def test_expiry_unchanged(self):self.listener.check();self.now+=timedelta(days=1);self.assertEqual(self.listener.check()['queued'],0);self.assertFalse(self.listener.due())
    def test_closed_retirement(self):self.listener.check();self.source.rows=[row(active=False)];self.assertEqual(self.listener.check()['queued'],0)
    def test_hidden_retirement(self):self.listener.check();self.source.rows=[row(is_visible=False)];self.assertEqual(self.listener.check()['queued'],0)
    def test_no_backfill(self):self.source.rows=[row(date_posted=int(NOW.timestamp())-90000)];self.assertEqual(self.listener.check()['queued'],0)
    def test_review_queue_preserved(self):self.source.rows=[row(terms=['N/A'])];self.listener.check();self.assertEqual(self.store.read()[1]['data']['queue'][0]['classification'],'review')
    def test_repeated_no_duplicate_batch(self):self.listener.check();self.listener.check();self.assertEqual(len(self.store.read()[1]['data']['outbox']),1)
    def test_dispatch_failure_survives_restart(self):
        self.listener.check()
        class Failure:
            def send(self,p):raise OpsError('dispatch_ambiguous_timeout')
        self.listener.deliver(Failure());self.now+=timedelta(seconds=301);other=Listener(self.backend(),self.source,clock=lambda:self.now);other.check();self.assertTrue(other.due())
    def test_accepted_not_completion(self):
        self.listener.check()
        class Accepted:
            def send(self,p):return 'accepted'
        self.listener.deliver(Accepted());self.now+=timedelta(seconds=301);self.assertTrue(self.listener.due())
    def test_receipt_wake_unchanged(self):
        payload=self.payload();self.listener.receipt({'schema_version':1,'batch_id':payload['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':self.now.timestamp()+600});self.assertFalse(self.listener.due());self.now+=timedelta(seconds=601);self.listener.check();self.assertTrue(self.listener.due())
    def test_due_wake_respects_new_rate_limit(self):
        p=self.payload()
        self.listener.receipt({'schema_version':1,'batch_id':p['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':self.now.timestamp()})
        class Limited:
            retry_after=1200
            def send(self,payload):raise OpsError('dispatch_rate_limited')
        self.listener.deliver(Limited())
        self.now+=timedelta(seconds=600)
        self.assertFalse(self.listener.due())
        self.now+=timedelta(seconds=601)
        self.assertTrue(self.listener.due())

    def test_receipt_completion_no_empty_wake(self):
        p=self.payload();self.listener.receipt({'schema_version':1,'batch_id':p['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':None});self.now+=timedelta(seconds=600);self.assertFalse(self.listener.due())
    def test_empty_source_queue_no_dispatch(self):self.source.rows=[row(active=False)];self.listener.check();self.assertEqual(self.listener.deliver(None),[])
    def test_snapshot_not_in_git(self):self.listener.check();self.assertEqual(self.store.read()[2],{})
    def test_public_field_leak_rejected(self):
        self.listener.check()
        with self.assertRaises(OpsError):self.store.transact(lambda s,_:s.update(private_resume='forbidden'))

class ContractTests(Fixture):
    def test_valid(self):p=self.payload();self.assertEqual(validate_dispatch(p,self.now),p)
    def test_maximum_batch_size(self):
        self.source.rows=[row(n) for n in range(1,45)];self.listener.check();self.assertTrue(all(len(p['candidate_ids'])<=20 for p in self.listener.due()))

for name,change in [('version',lambda p:p.update(schema_version=2)),('uuid',lambda p:p.update(candidate_ids=['bad'])),('duplicate',lambda p:p.update(candidate_ids=p['candidate_ids']*2)),('oversized',lambda p:p.update(candidate_ids=[str(UUID(int=n)) for n in range(21)])),('source',lambda p:p.update(source_repository='attacker/repo')),('upstream',lambda p:p.update(upstream_branch='main')),('shell',lambda p:p.update(workflow='$(secret)')),('private',lambda p:p.update(gpa=4)),('bad_time',lambda p:p.update(created_at='not-time')),('future',lambda p:p.update(created_at=(NOW+timedelta(hours=1)).isoformat()))]:
    def test(self,change=change):
        p=self.payload();change(p)
        with self.assertRaises(OpsError):validate_dispatch(p,self.now)
    setattr(ContractTests,'test_reject_'+name,test)

class DispatchTests(Fixture):
    def test_default_off(self):
        with self.assertRaises(OpsError):WorkflowDispatch(clock=lambda:self.now).send(self.payload())
    def test_missing_credentials(self):
        with self.assertRaises(OpsError):WorkflowDispatch(clock=lambda:self.now,enabled=True,authorized=True).send(self.payload())
    def test_fixed_target_and_redaction(self):
        calls=[]
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def read(self,n):return b'{}'
        def request(req,timeout):calls.append(req);return Response()
        result=WorkflowDispatch(clock=lambda:self.now,enabled=True,authorized=True,token='synthetic-token',open_response=request).send(self.payload());self.assertEqual(result,'accepted');self.assertNotIn('synthetic-token',calls[0].data.decode());self.assertEqual(json.loads(calls[0].data)['ref'],'main')

for status,code in [(401,'dispatch_authentication_failure'),(429,'dispatch_rate_limited'),(503,'dispatch_temporary_failure')]:
    def test(self,status=status,code=code):
        def fail(req,timeout):raise HTTPError(req.full_url,status,'mock',{'Retry-After':'720'},BytesIO())
        obj=WorkflowDispatch(clock=lambda:self.now,enabled=True,authorized=True,token='synthetic',open_response=fail)
        with self.assertRaises(OpsError) as caught:obj.send(self.payload())
        self.assertEqual(caught.exception.code,code);self.assertEqual(obj.retry_after,720)
    setattr(DispatchTests,'test_http_'+str(status),test)

class AdditionalSafetyTests(Fixture):
    def test_nested_index_private_field_rejected(self):
        self.listener.check()
        def bad(s,_):s['index']['private_profile']='forbidden'
        with self.assertRaises(OpsError):self.store.transact(bad)
    def test_transaction_result_private_field_rejected(self):
        self.listener.check()
        def bad(s,_):s['checked_at']=self.now.isoformat();s['outbox'].clear();return {'resume_phone':'forbidden'}
        with self.assertRaises(OpsError):self.store.transact(bad)
    def test_successful_receipt_resets_delivery_retry_budget(self):
        p=self.payload()
        class Accepted:
            def send(self,p):return 'accepted'
        self.listener.deliver(Accepted());self.listener.receipt({'schema_version':1,'batch_id':p['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':self.now.timestamp()+300});self.assertEqual(self.store.read()[1]['data']['outbox'][p['batch_id']]['attempts'],0)
    def test_stale_receipt_cannot_replace_newer_wake(self):
        p=self.payload();r={'schema_version':1,'batch_id':p['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':self.now.timestamp()+600};self.listener.receipt(r);self.now+=timedelta(seconds=1);self.listener.receipt({**r,'received_at':self.now.isoformat()})
        with self.assertRaises(OpsError):self.listener.receipt(r)
    def test_api_error_never_exposes_token(self):
        def fail(req,timeout):raise URLError('synthetic-secret-token')
        client=WorkflowDispatch(clock=lambda:self.now,enabled=True,authorized=True,token='synthetic-secret-token',open_response=fail)
        with self.assertRaises(OpsError) as caught:client.send(self.payload())
        self.assertNotIn('synthetic-secret-token',str(caught.exception))
    def test_dispatch_is_newest_first(self):
        self.source.rows=[row(1,date_posted=int(NOW.timestamp())-100),row(2,date_posted=int(NOW.timestamp())-5)];self.listener.check();self.assertEqual(self.listener.due()[0]['candidate_ids'][0],row(2)['id'])
    def test_source_checkpoint_and_candidate_queue_commit_together(self):
        self.listener.check();old=self.store.read()[0];self.source.rows.append(row(2))
        original=self.store._git
        def failing(repo,args,raw=None,check=True):
            if args[0]=='push':raise OpsError('synthetic_persistence_failure')
            return original(repo,args,raw,check)
        from unittest.mock import patch
        with patch.object(self.store,'_git',side_effect=failing):
            with self.assertRaises(OpsError):self.listener.check()
        self.assertEqual(self.store.read()[0],old);self.assertEqual(len(self.store.read()[1]['data']['queue']),1)

class AppCredentialTests(unittest.TestCase):
    def exchange(self,permissions=None):
        from internship_matcher.operations.app_token import AppToken
        captures=[]
        class Response:
            status=201
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self,n):return canonical({'token':'synthetic-installation-token','expires_at':(NOW+timedelta(hours=1)).isoformat(),'permissions':permissions or {'actions':'write','metadata':'read'}})
        def request(req,timeout):captures.append(req);return Response()
        return AppToken('123','456','synthetic-key',clock=lambda:NOW,signer=lambda _:b'synthetic-signature',open_response=request),captures
    def test_least_privilege_exchange(self):
        token,calls=self.exchange();self.assertEqual(token.mint(),'synthetic-installation-token');self.assertEqual(json.loads(calls[0].data),{'repositories':['Internship-Resumes-Private'],'permissions':{'actions':'write'}});self.assertNotIn('synthetic-key',calls[0].data.decode())
    def test_broader_permission_refused(self):
        token,_=self.exchange({'actions':'write','contents':'write'})
        with self.assertRaises(OpsError):token.mint()
    def test_credentials_not_in_error(self):
        token,_=self.exchange();token.open=lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('synthetic-key'))
        with self.assertRaises(OpsError) as caught:token.mint()
        self.assertNotIn('synthetic-key',str(caught.exception))
    def test_missing_configuration(self):
        from internship_matcher.operations.app_token import AppToken
        with self.assertRaises(OpsError):AppToken(None,None,None,clock=lambda:NOW)

class NetworkEfficiencyTests(Fixture):
    def test_per_check_request_counts(self):self.assertEqual(self.listener.check()['request_count'],3);self.assertEqual(self.listener.check()['request_count'],2)
    def test_canonical_uuid_case(self):self.source.rows=[row(id='ABCDEFAB-1234-4234-8234-123456789ABC')];self.listener.check();self.assertEqual(self.listener.due()[0]['candidate_ids'],['abcdefab-1234-4234-8234-123456789abc'])

class MixedBatchExpiryTests(Fixture):
    def test_partial_expiry_does_not_recreate_already_acknowledged_work(self):
        self.source.rows=[row(1,date_posted=int(NOW.timestamp())-86300),row(2)]
        p=self.payload();self.listener.receipt({'schema_version':1,'batch_id':p['batch_id'],'received_at':self.now.isoformat(),'next_wake_at':None});self.now+=timedelta(seconds=200);self.listener.check();self.assertFalse(self.listener.due());self.assertEqual(len(self.store.read()[1]['data']['outbox']),1)

class DispatchCapacityTests(Fixture):
    def test_default_policy_has_no_daily_dispatch_ceiling(self):
        self.source.rows=[row(i) for i in range(1,121)]
        self.listener.check()
        class Accepted:
            def send(self,p):return 'accepted'
        for _ in range(5):self.assertEqual(len(self.listener.deliver(Accepted())),1)
        self.assertEqual(self.store.read()[1]['data']['dispatch_budget']['attempts'],5)
    def test_four_dispatches_reserve_monthly_minutes(self):
        self.source.rows=[row(i) for i in range(1,81)]
        self.listener.check()
        class Accepted:
            def send(self,p):return 'accepted'
        for _ in range(4):
            self.listener.deliver(Accepted(),daily_runs=4,monthly_minutes=60)
        state=self.store.read()[1]['data']
        self.assertEqual(state['dispatch_budget']['attempts'],4)
        self.assertEqual(state['monthly_dispatch_budget']['reserved_minutes'],60)
        self.assertFalse(self.listener.deliver(Accepted(),daily_runs=4,monthly_minutes=60))
    def test_second_dispatch_is_allowed_before_noon_when_budget_remains(self):
        self.now=NOW.replace(hour=11)
        config=json.loads(Path('operations.json').read_text())
        self.source.rows=[row(i,date_posted=int(self.now.timestamp())-60,date_updated=int(self.now.timestamp())-30) for i in range(1,24)]
        self.listener.check()
        calls=[]
        class Accepted:
            def send(self,p):
                calls.append(p['batch_id'])
                return 'accepted'
        daily_runs=daily_dispatch_limit(config)
        self.assertEqual(self.now.hour,11)
        self.assertEqual(daily_runs,config['max_daily_private_runs'])
        self.listener.deliver(Accepted(),daily_runs=daily_runs)
        self.assertTrue(self.listener.due())
        self.listener.deliver(Accepted(),daily_runs=daily_runs)
        self.assertEqual(len(set(calls)),2)
        self.assertEqual(self.store.read()[1]['data']['dispatch_budget']['attempts'],2)
        self.assertEqual(self.store.read()[1]['data']['monthly_dispatch_budget']['reserved_minutes'],30)
