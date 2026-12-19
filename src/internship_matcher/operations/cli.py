"""Local/offline operations commands. Actual remote writes require future approval."""
from pathlib import Path
from datetime import UTC,datetime
import json
import subprocess
from .gitstore import GitStore,OpsError,REPOSITORIES,canonical,digest
from .listener import Listener,validate_state
from ..upstream import Revision,git_blob_sha

def configure(commands):
    ops=commands.add_parser('ops',help='Phase 7 local durable state; remote production disabled')
    ops.add_argument('operation',choices=['init','restore','validate','status','health','listener','outbox','prepare','dispatch','receipt','cloud'])
    ops.add_argument('--remote',type=Path);ops.add_argument('--fixture',type=Path);ops.add_argument('--at');ops.add_argument('--receipt',type=Path);ops.add_argument('--simulate',choices=['accepted','timeout','authentication'],default='accepted')

class FixtureClient:
    def __init__(self,path):
        from ..schemas import MAX_DATASET_BYTES
        with path.open('rb') as stream:self.raw=stream.read(MAX_DATASET_BYTES+1)
        if len(self.raw)>MAX_DATASET_BYTES:raise OpsError('fixture_size_limit')
        self.request_count=0
    def revision(self):self.request_count+=2;return Revision(digest({'raw':git_blob_sha(self.raw)})[:40],git_blob_sha(self.raw),len(self.raw))
    def fetch(self,revision):self.request_count+=1;return self.raw

def synthetic_remote(path,scope):
    path=Path(path).resolve()
    if '.tmp' not in path.parts or path.exists():raise OpsError('new_synthetic_tmp_remote_required')
    path.parent.mkdir(parents=True,exist_ok=True);subprocess.run(['git','init','--bare',str(path)],capture_output=True,check=True)
    (path/'.phase7-synthetic').write_bytes(canonical({'repository':REPOSITORIES[scope],'scope':scope}))

def run(args):
    try:
        if args.operation=='cloud':return {'status':'ops_success','production_enabled':False,'remote_execution':'not_approved'},0
        if args.remote is None:raise OpsError('synthetic_remote_argument_required')
        if args.operation=='init':synthetic_remote(args.remote,'public');return {'status':'ops_success','synthetic_remote_created':True},0
        now=datetime.fromisoformat(args.at) if args.at else datetime.now(UTC)
        if now.tzinfo is None:raise OpsError('utc_clock_required')
        now=now.astimezone(UTC);store=GitStore(args.remote,'public',scratch=Path('.tmp/ops-replica'),initialize=True,validator=validate_state)
        if args.operation=='prepare':return {'status':'ops_success','batches':Listener(store,None,clock=lambda:now).due(),'actual_dispatches':0},0
        if args.operation in {'listener','dispatch','receipt'}:
            client=FixtureClient(args.fixture) if args.fixture else None
            listener=Listener(store,client,clock=lambda:now)
            if args.operation=='listener':
                if client is None:raise OpsError('offline_fixture_required')
                return {'status':'ops_success',**listener.check()},0
            if args.operation=='receipt':
                if not args.receipt:raise OpsError('receipt_file_required')
                listener.receipt(json.loads(args.receipt.read_text()));return {'status':'ops_success','receipt_stored':True},0
            class Transport:
                def send(self,p):
                    if args.simulate=='timeout':raise OpsError('dispatch_ambiguous_timeout')
                    if args.simulate=='authentication':raise OpsError('dispatch_authentication_failure')
                    return 'accepted'
            return {'status':'ops_success','simulated_deliveries':listener.deliver(Transport()),'actual_remote_calls':0},0
        head,doc,_=store.read();s=doc['data']
        return {'status':'ops_success','state_commit':head,'generation':doc['generation'],'fresh_candidates':len(s.get('queue',[])),'outbox_counts':{name:sum(b['status']==name for b in s.get('outbox',{}).values()) for name in ['pending','accepted','received','ambiguous','blocked','expired']},'dispatch_error_count':sum(b['last_error'] is not None for b in s.get('outbox',{}).values()),'last_successful_dispatch':max((b['timestamps']['dispatch_accepted_at'] for b in s.get('outbox',{}).values() if b['timestamps']['dispatch_accepted_at']),default=None),'last_successful_check':s.get('checked_at'),'upstream':s.get('source'),'end_to_end_health':'not_verified'},0
    except OpsError as exc:return {'status':'ops_failure','code':exc.code},4
    except (OSError,ValueError,KeyError,TypeError):return {'status':'ops_failure','code':'invalid_operations_input'},4
