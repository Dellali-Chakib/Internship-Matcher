"""Public source reconciliation and bounded private dispatch."""
import json
import os
import sys
from datetime import UTC,datetime
from pathlib import Path
from internship_matcher.operations.gitstore import GitStore,OpsError
from internship_matcher.operations.listener import Listener,validate_state
from internship_matcher.operations.dispatch import WorkflowDispatch
from internship_matcher.operations.workflow_guard import validate_event
from internship_matcher.upstream import UpstreamClient

def daily_dispatch_limit(config):
    """Return the configured daily cap; dispatch timing must not reduce it."""
    return config['max_daily_private_runs']

def main():
    upgrade=os.getenv('CAPACITY_UPGRADE_ENABLED')=='true'
    if upgrade and os.getenv('ACCOUNT_SPENDING_STOP_CONFIRMED')!='true':
        print(json.dumps({'status':'capacity_upgrade_requires_spending_stop_confirmation'}));return 6
    config=json.loads(Path('capacity-optimized.json' if upgrade else 'operations.json').read_text())
    if os.getenv('PHASE11_PRODUCTION_ENABLED')!='true' or not all(config.get(k) is True for k in ['production_enabled','cloud_execution_authorized','remote_writes_authorized','free_allowances_verified','account_spending_stop_verified']):print(json.dumps({'status':'production_disabled','remote_calls':0}));return 6
    try:
        now=datetime.now(UTC);event=json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text());validate_event(event,os.environ,now,'public',allow_production=True)
        token=os.environ.get('GITHUB_TOKEN')
        if not token:raise OpsError('state_credentials_missing')
        store=GitStore('https://github.com/Dellali-Chakib/Internship-Matcher.git','public',scratch=Path('.tmp/cloud-public'),initialize=True,allow_network=True,token=token,validator=validate_state)
        from internship_matcher.freshness import FilterPolicy
        listener=Listener(store,UpstreamClient(token=token),policy=FilterPolicy(us_software_only=True),clock=lambda:datetime.now(UTC))
        from internship_matcher.publication.repository import PublicationRepository,reconcile,source_view
        target=PublicationRepository('https://github.com/Dellali-Chakib/Internship-Matcher.git',scratch=Path('.tmp/cloud-publication'),allow_network=True,authorized=True,token=token)
        publication_policy=json.loads(Path('publication.json').read_text())
        try:result=listener.check()
        except Exception:
            # A source failure isn't closure; locally provable expiry remains safe.
            reconcile(target,source_view(store,failed=True),now=datetime.now(UTC),configuration=publication_policy)
            raise
        publication=reconcile(target,source_view(store),now=datetime.now(UTC),configuration=publication_policy)
        result['publication']={k:v for k,v in publication.items() if k!='readme'}
        if config.get('cross_repository_risk_accepted') is True:
            dispatch_token=None
            if config.get('dispatch_authentication','app')=='app':
                from internship_matcher.operations.app_token import AppToken
                dispatch_token=AppToken(os.environ.get('DISPATCH_APP_ID'),os.environ.get('DISPATCH_INSTALLATION_ID'),os.environ.get('DISPATCH_APP_PRIVATE_KEY'),clock=lambda:datetime.now(UTC)).mint()
            elif config.get('dispatch_authentication')=='fine_grained_pat':dispatch_token=os.environ.get('PRIVATE_DISPATCH_TOKEN')
            transport=WorkflowDispatch(clock=lambda:datetime.now(UTC),enabled=True,authorized=True,token=dispatch_token)
            result['deliveries']=listener.deliver(transport,daily_runs=daily_dispatch_limit(config),
                monthly_minutes=config['max_private_minutes_per_month'] if upgrade else None,
                reserved_minutes_per_run=config['estimated_minutes_per_run'])
        else:result['dispatch']='disabled_pending_risk_acceptance'
        print(json.dumps(result))
        return 4 if any(item['status']=='blocked' for item in result.get('deliveries',[])) else 0
    except Exception as exc:print(json.dumps({'status':'blocked','code':getattr(exc,'code','listener_runner_failure')}));return 4
if __name__=='__main__':raise SystemExit(main())
