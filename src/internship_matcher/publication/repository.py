"""Atomic README + projection on fixed main; inherit Phase 7 scoped Git transport."""
import copy
import re
import time
import math
from uuid import UUID
from pathlib import Path
from ..operations.gitstore import GitStore,OpsError,canonical,decode,digest
from .contracts import validate_projection,policy
from .readme import replace,validate,section

STATE='.publication.json'

def empty():return {'schema_version':1,'rows':{},'versions':{},'as_of':None,'source_checked':None,'published':None,'health':'not_checked','render_version':'readme-1'}
def validate_state(s):
    if not isinstance(s,dict) or set(s)!=set(empty()) or s['schema_version']!=1 or len(s['rows'])>2000 or len(s['versions'])>10000:raise OpsError('invalid_publication_state')
    if s['health'] not in {'healthy','degraded','not_checked'} or s['render_version']!='readme-1':raise OpsError('invalid_publication_state')
    for i,p in s['rows'].items():
        validate_projection(p)
        if i!=p['listing_id'] or s['versions'].get(i,{}).get('sequence')!=p['sequence']:raise OpsError('invalid_publication_state')
    for k in ['as_of','source_checked','published']:
        if s[k] is not None and (type(s[k]) not in {int,float} or not math.isfinite(s[k]) or s[k]<0):raise OpsError('invalid_publication_time')
    for i,v in s['versions'].items():
        if set(v)!={'sequence','generation','posted_at','action'} or type(v['sequence']) is not int or v['sequence']<1 or v['action'] not in {'upsert','retire'}:raise OpsError('invalid_publication_version')
        if str(UUID(i))!=i or not re.fullmatch('[0-9a-f]{64}',v['generation']) or type(v['posted_at']) is not int or not 0<v['posted_at']<4102444800:raise OpsError('invalid_publication_version')

def source_view(store,*,failed=False):
    from ..operations.listener import validate_state as validate_listener
    _,doc,_=store.read();s=doc['data'];validate_listener(s)
    if not s:raise OpsError('verified_public_source_missing')
    from datetime import datetime
    return {'records':s['records'],'index':s['index']['index'],'checked_at':datetime.fromisoformat(s['checked_at']).timestamp(),'failed':failed,'blob':s['source']['blob']}

class PublicationRepository(GitStore):
    def __init__(self,remote,*,scratch,allow_network=False,token=None,authorized=False,open_response=None):
        if str(remote).startswith('https://'):
            import json
            gates=json.loads((Path(__file__).resolve().parents[3]/'operations.json').read_text())
            if not authorized or not all(gates.get(k) is True for k in ['production_enabled','remote_writes_authorized','cloud_execution_authorized']):raise OpsError('production_publication_not_approved')
        super().__init__(remote,'public',scratch=scratch,allow_network=allow_network,token=token,open_response=open_response)
        self.environment='production' if self.remote.startswith('https://') else 'synthetic'
    def _verify_visibility(self):
        if not self.remote.startswith('https://') or self._visibility_verified:return
        from urllib.request import Request,build_opener,HTTPRedirectHandler
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*a,**kw):return None
        headers={'Accept':'application/vnd.github+json'}
        if self.token:headers['Authorization']='Bearer '+self.token
        try:
            with (self.open_response or build_opener(NoRedirect).open)(Request('https://api.github.com/repos/'+self.repository,headers=headers),timeout=15) as response:raw=response.read(65537)
            v=decode(raw)
            if len(raw)>65536 or v.get('full_name')!=self.repository or v.get('private') is not False:raise ValueError
            self._visibility_verified=True
        except Exception:raise OpsError('public_repository_identity_unverified') from None
    def _load(self,repo):
        self._verify_visibility();refs=self._git(repo,['ls-remote',self.remote,'refs/heads/main']).stdout.split()
        if not refs:raise OpsError('publication_main_missing')
        head=refs[0].decode();self._git(repo,['fetch','--depth=1','--no-tags',self.remote,head]);entries={}
        for line in self._git(repo,['ls-tree',head]).stdout.splitlines():
            meta,name=line.split(b'\t');entries[name.decode()]=meta.decode()
        for name in ['README.md',STATE]:
            if name in entries and not entries[name].startswith('100644 blob '):raise OpsError('publication_path_not_regular')
        if 'README.md' not in entries:raise OpsError('publication_readme_missing')
        doc=self._git(repo,['show',head+':README.md']).stdout.decode()
        state=decode(self._git(repo,['show',head+':'+STATE]).stdout) if STATE in entries else empty()
        validate_state(state)
        if any(p['environment']!=self.environment for p in state['rows'].values()):raise OpsError('publication_environment_mismatch')
        return head,doc,state,entries
    def read(self):
        with self._replica() as repo:
            h,d,s,_=self._load(repo);return h,d,s
    def update(self,operation,*,dry_run=False,attempts=4):
        started=time.perf_counter()
        for attempt in range(attempts):
            with self._replica() as repo:
                head,document,state,entries=self._load(repo);before=canonical(state);new_document=operation(document,state);validate_state(state);validate(new_document)
                changed=new_document!=document or canonical(state)!=before
                if dry_run or not changed:return {'commit':head,'changed':changed,'dry_run':dry_run,'attempts':attempt+1,'elapsed_seconds':time.perf_counter()-started,'readme':new_document}
                for path,raw in [('README.md',new_document.encode()),(STATE,canonical(state))]:
                    if len(raw)>2000000:raise OpsError('publication_size_limit')
                    oid=self._git(repo,['hash-object','-w','--stdin'],raw).stdout.strip().decode();entries[path]='100644 blob '+oid
                tree=self._git(repo,['mktree'],''.join(meta+'\t'+name+'\n' for name,meta in sorted(entries.items())).encode()).stdout.strip().decode()
                commit=self._git(repo,['commit-tree',tree,'-p',head,'-m','Reconcile current internship opportunities']).stdout.strip().decode()
                names=set(self._git(repo,['diff-tree','--no-commit-id','--name-only','-r',head,commit]).stdout.decode().splitlines())
                if names-{'README.md',STATE}:raise OpsError('publication_file_not_allowlisted')
                result=self._git(repo,['push',self.remote,commit+':refs/heads/main'],check=False)
                # Re-read on success too: acceptance alone isn't final confirmation.
                if result.returncode==0:
                    verified,actual,stored,_=self._load(repo)
                    if verified==commit:return {'commit':commit,'changed':True,'dry_run':False,'attempts':attempt+1,'elapsed_seconds':time.perf_counter()-started,'readme':actual}
        raise OpsError('publication_conflict_or_ambiguous')

def reconcile(repository,source,*,now,updates=(),configuration=None,dry_run=False):
    from ..identity import content_fingerprint
    config=policy(configuration);at=now.timestamp()
    if now.tzinfo is None:raise OpsError('publication_clock_requires_timezone')
    updates=list(updates)
    if len(updates)>20:raise OpsError('publication_batch_limit')
    for p in updates:
        validate_projection(p)
        if p['environment']!=repository.environment:raise OpsError('publication_environment_mismatch')
    def apply(document,s):
        previous=copy.deepcopy(s);rows=s['rows'];versions=s['versions'];available={r['id']:r for r in source['records']}
        def current(p):
            age=at-p['source_posted_at']
            if not 0<=age<config['max_age_hours']*3600:return False
            if source['failed']:
                known=available.get(p['listing_id'])
                return not known or (known['active'] is True and known['is_visible'] is True)  # don't infer removal on failure
            row=available.get(p['listing_id'])
            return bool(row and row['active'] is True and row['is_visible'] is True and config['target_term'] in row['terms'] and content_fingerprint(row)==p['listing_fingerprint'])
        for p in updates:
            i=p['listing_id'];prior=versions.get(i)
            if prior and p['sequence']<prior['sequence']:continue
            if prior and p['sequence']==prior['sequence']:
                if p['generation']!=prior['generation'] or p['action']!=prior['action']:raise OpsError('publication_generation_conflict')
                continue
            if p['action']=='upsert':
                if source['failed']:raise OpsError('new_publication_requires_current_source')
                row=available.get(i)
                if p['source_blob']!=source['blob'] or not current(p) or not row or (p['company'],p['role'],p['locations'],p['application_url'])!=(row['company_name'],row['title'],row['locations'],row['url']):raise OpsError('publication_source_mismatch')
                original=source['index'].get(i,{}).get('posted_at',row['date_posted'])
                if p['source_posted_at']!=min(original,row['date_posted']):raise OpsError('publication_posting_time_changed')
                rows[i]=p
            else:rows.pop(i,None)
            versions[i]={'sequence':p['sequence'],'generation':p['generation'],'posted_at':p['source_posted_at'],'action':p['action']}
        for i,p in list(rows.items()):
            if not current(p):rows.pop(i)
        # Keep a bounded seven-day tombstone window, preserving ordering against old publishers.
        s['versions']={i:v for i,v in versions.items() if at-v['posted_at']<config['max_age_hours']*3600+7*86400}
        health='degraded' if source['failed'] else 'healthy';bucket=int(at//config['age_refresh_seconds'])
        material=rows!=previous['rows'] or s['versions']!=previous['versions'] or health!=s['health'] or s['as_of'] is None or int(s['as_of']//config['age_refresh_seconds'])!=bucket
        if material:
            s.update(as_of=at,source_checked=previous['source_checked'] if source['failed'] else source['checked_at'],published=at,health=health)
        generated=section(list(rows.values()),target_term=config['target_term'],as_of=s['as_of'],source_checked=s['source_checked'],published=s['published'],health=s['health'],environment=repository.environment)
        return replace(document,generated)
    return repository.update(apply,dry_run=dry_run)
