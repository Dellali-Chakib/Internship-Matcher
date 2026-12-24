"""Parse untrusted event data without shell interpolation or secret-bearing output."""
import argparse
import json
import os
import re
from datetime import UTC,datetime
from pathlib import Path
from .contracts import validate_dispatch
from .gitstore import OpsError,REPOSITORIES

def validate_event(event,environment,now,scope,*,allow_production=False):
    if environment.get('GITHUB_EVENT_NAME')=='schedule':
        trusted=(scope=='public' and allow_production and event.get('schedule')=='2-59/5 * * * *'
                 and not event.get('inputs') and environment.get('GITHUB_REF')=='refs/heads/main'
                 and environment.get('GITHUB_REPOSITORY')==REPOSITORIES['public']
                 and environment.get('GITHUB_ACTOR')=='Dellali-Chakib'
                 and environment.get('GITHUB_RUN_ATTEMPT')=='1'
                 and environment.get('GITHUB_WORKFLOW_REF')==REPOSITORIES['public']+'/.github/workflows/listener.yml@refs/heads/main')
        if not trusted:raise OpsError('untrusted_schedule')
        return {'mode':'production'}
    if environment.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or environment.get('GITHUB_REF')!='refs/heads/main' or environment.get('GITHUB_REPOSITORY')!=REPOSITORIES[scope]:raise OpsError('untrusted_workflow_context')
    approved=environment.get('APPROVED_DISPATCH_ACTOR','')
    if approved and not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,98}\[bot\]',approved):raise OpsError('invalid_approved_app_actor')
    if environment.get('GITHUB_ACTOR') not in {'Dellali-Chakib',approved} or not environment.get('GITHUB_ACTOR'):raise OpsError('actor_not_approved')
    inputs=event.get('inputs',{})
    if set(inputs)-{'mode','batch'} or inputs.get('mode') not in {'dry-run','synthetic','production'}:raise OpsError('invalid_workflow_inputs')
    if inputs.get('batch'):validate_dispatch(json.loads(inputs['batch']),now)
    if inputs['mode']=='production' and allow_production and scope=='private' and not inputs.get('batch'):raise OpsError('private_dispatch_batch_required')
    if inputs['mode']=='production' and not allow_production:raise OpsError('production_disabled_in_phase7')
    return {'mode':inputs['mode'],'production_enabled':False,'external_requests_authorized':False}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--scope',choices=['public','private'],required=True);args=parser.parse_args()
    try:
        raw=Path(os.environ['GITHUB_EVENT_PATH']).read_bytes()
        if len(raw)>262144:raise OpsError('event_size_limit')
        result=validate_event(json.loads(raw),os.environ,datetime.now(UTC),args.scope);print(json.dumps(result));return 0
    except (OpsError,ValueError,OSError,KeyError) as exc:
        print(json.dumps({'status':'blocked','code':getattr(exc,'code','invalid_event')}));return 6
if __name__=='__main__':raise SystemExit(main())
