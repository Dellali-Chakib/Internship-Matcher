"""Git plumbing transactions. No checkout, broad staging, force push or implicit remote use."""
import copy
import configparser
import stat
import fcntl
from contextlib import contextmanager
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

REPOSITORIES={'public':'Dellali-Chakib/Internship-Matcher','private':'Dellali-Chakib/Internship-Resumes-Private'}
BRANCH='ops-state'
MAX_BYTES=64*1024*1024

class OpsError(Exception):
    def __init__(self,code):super().__init__(code);self.code=code

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
def sha(value):return hashlib.sha256(value).hexdigest()
def digest(value):return sha(canonical(value))
def decode(raw):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise OpsError('duplicate_state_key')
            out[k]=v
        return out
    try:return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(OpsError('nonfinite_state')))
    except (ValueError,UnicodeError,RecursionError):raise OpsError('invalid_state_json') from None

def public_result(value):
    if value is None or type(value) in {bool,int}:return True
    return isinstance(value,dict) and set(value)<={'source_changed','queued','outbox_pending','received'} and all(type(v) in {bool,int} for v in value.values())

def object_ref(raw,suffix='json'):
    if suffix not in {'json','pdf'}:raise OpsError('unsupported_object_type')
    return sha(raw)+'.'+suffix

class GitStore:
    _ref = BRANCH
    def __init__(self,remote,scope,*,scratch,validator=None,initialize=False,allow_network=False,token=None,branch=BRANCH,open_response=None):
        if scope not in REPOSITORIES or branch!=BRANCH:raise OpsError('state_identity_rejected')
        self.scope=scope;self.repository=REPOSITORIES[scope];self.remote=str(remote);self.scratch=Path(scratch);self.validator=validator or (lambda _:None);self.initialize=initialize;self.token=token;self.open_response=open_response;self._visibility_verified=False
        self._safe_scratch();self.scratch.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.remote.startswith('https://'):
            if self.remote!='https://github.com/'+self.repository+'.git' or not allow_network:raise OpsError('remote_transport_disabled')
        else:
            path=Path(remote).resolve()
            if '.tmp' not in path.parts or not path.is_dir():raise OpsError('synthetic_remote_required')
            try:identity=decode((path/'.phase7-synthetic').read_bytes())
            except OSError:raise OpsError('synthetic_remote_required') from None
            if identity!={'repository':self.repository,'scope':scope}:raise OpsError('remote_scope_mismatch')
            self.remote=str(path)
    def _safe_scratch(self):
        if any(p.is_symlink() for p in [self.scratch,*self.scratch.absolute().parents]):raise OpsError('unsafe_git_scratch')
    def _safe_config(self,repo):
        if Path(repo).is_symlink():raise OpsError('unsafe_git_scratch')
        config=Path(repo)/'config'
        if not config.exists():return
        if config.is_symlink() or not config.is_file() or config.stat().st_size>4096:raise OpsError('unsafe_git_configuration')
        try:
            parser=configparser.ConfigParser(interpolation=None,strict=True);parser.read_string(config.read_text())
            if parser.defaults() or parser.sections()!=['core'] or set(parser['core'])-{'repositoryformatversion','filemode','bare','logallrefupdates'} or parser['core'].get('bare')!='true':raise ValueError
            if any(v not in {'0','true','false'} for v in parser['core'].values()):raise ValueError
        except Exception:raise OpsError('unsafe_git_configuration') from None
    def _git(self,repo,args,raw=None,check=True):
        self._safe_scratch();self._safe_config(repo)
        env={k:os.environ[k] for k in ['PATH','SYSTEMROOT','LANG'] if k in os.environ}
        env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',GIT_TERMINAL_PROMPT='0',GIT_AUTHOR_NAME='Dellali-Chakib',GIT_AUTHOR_EMAIL='198654377+Dellali-Chakib@users.noreply.github.com',GIT_COMMITTER_NAME='Dellali-Chakib',GIT_COMMITTER_EMAIL='198654377+Dellali-Chakib@users.noreply.github.com')
        if self.token and self.remote.startswith('https://'):
            import base64
            env.update(GIT_CONFIG_COUNT='1',GIT_CONFIG_KEY_0='http.https://github.com/.extraheader',GIT_CONFIG_VALUE_0='AUTHORIZATION: basic '+base64.b64encode(('x-access-token:'+self.token).encode()).decode())
        try:p=subprocess.run(['git','-c','core.hooksPath=/dev/null','-c','protocol.ext.allow=never','-c','http.followRedirects=false','--git-dir',str(repo),*args],input=raw,capture_output=True,timeout=30,env=env)
        except (OSError,subprocess.TimeoutExpired):raise OpsError('git_transport_failure') from None
        if check and p.returncode:raise OpsError('git_operation_failed')
        if len(p.stdout)>MAX_BYTES:raise OpsError('state_size_limit')
        return p
    @contextmanager
    def _replica(self):
        self._safe_scratch()
        try:fd=os.open(self.scratch/'.replica.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        except OSError:raise OpsError('unsafe_git_lock') from None
        with os.fdopen(fd,'a') as lock:
            if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):raise OpsError('unsafe_git_lock')
            fcntl.flock(lock,fcntl.LOCK_EX)
            repo=self.scratch/'replica.git'
            if not repo.exists():self._git(repo,['init','--bare',str(repo)])
            try:yield repo
            finally:fcntl.flock(lock,fcntl.LOCK_UN)
    def _verify_visibility(self):
        if self.scope!='private' or not self.remote.startswith('https://') or self._visibility_verified:return
        if not self.token:raise OpsError('private_visibility_unverified')
        from urllib.request import Request,build_opener,HTTPRedirectHandler
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*a,**kw):return None
        request=Request('https://api.github.com/repos/'+self.repository,headers={'Authorization':'Bearer '+self.token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2026-03-10'})
        try:
            with (self.open_response or build_opener(NoRedirect).open)(request,timeout=15) as response:raw=response.read(65537)
            if len(raw)>65536:raise ValueError
            value=decode(raw)
            if value.get('private') is not True or value.get('full_name','').casefold()!=self.repository.casefold():raise ValueError
            self._visibility_verified=True
        except Exception:raise OpsError('private_visibility_unverified') from None
    def _restore(self,repo):
        self._verify_visibility()
        refs=self._git(repo,['ls-remote',self.remote,'refs/heads/'+self._ref]).stdout.split()
        if not refs:
            if not self.initialize:raise OpsError('state_branch_missing')
            return None,{'schema_version':1,'scope':self.scope,'repository':self.repository,'generation':0,'data':{},'inventory':{},'transactions':{}},{}
        head=refs[0].decode()
        if not re.fullmatch('[0-9a-f]{40}',head):raise OpsError('unsupported_git_identity')
        # Always ask the remote for its head. Reuse only immutable objects that
        # have already passed inventory and content checks in this replica.
        if getattr(self,'_loaded_head',None)!=head:
            self._git(repo,['fetch','--depth=1','--no-tags',self.remote,head])
        files={}
        objects={}
        previous=getattr(self,'_objects',{})
        for line in self._git(repo,['ls-tree','-r',head]).stdout.splitlines():
            meta,path=line.split(b'\t');mode,kind,oid=meta.split();path=path.decode()
            if mode!=b'100644' or kind!=b'blob' or not (path=='state.json' or re.fullmatch(r'blobs/[0-9a-f]{64}\.(?:json|pdf)',path)):raise OpsError('unexpected_state_path')
            cached=previous.get(path)
            if cached and cached[0]==oid:
                files[path]=cached[1]
            else:
                if int(self._git(repo,['cat-file','-s',oid.decode()]).stdout)>MAX_BYTES:raise OpsError('state_size_limit')
                files[path]=self._git(repo,['cat-file','blob',oid.decode()]).stdout
            objects[path]=(oid,files[path])
        if sum(map(len,files.values()))>MAX_BYTES:raise OpsError('state_size_limit')
        doc=decode(files.pop('state.json',b''));seal=doc.pop('seal',None)
        if seal!=digest(doc) or set(doc)!={'schema_version','scope','repository','generation','data','inventory','transactions'} or type(doc['schema_version']) is not int or doc['schema_version']!=1 or type(doc['generation']) is not int or doc['generation']<0 or doc['scope']!=self.scope or doc['repository']!=self.repository:raise OpsError('invalid_state_identity_or_checksum')
        if doc['inventory']!={k:sha(v) for k,v in files.items()} or any(k!='blobs/'+object_ref(v,k.rsplit('.',1)[-1]) for k,v in files.items()):raise OpsError('artifact_integrity_failure')
        if self.scope=='public' and (files or any(not public_result(v) for v in doc['transactions'].values())):raise OpsError('public_binary_or_transaction_data_forbidden')
        self.validator(doc['data'])
        self._objects=objects
        self._loaded_head=head
        return head,doc,files
    def read(self):
        with self._replica() as repo:
            return self._restore(repo)
    def transact(self,operation,*,transaction_id=None,attempts=4):
        transaction_id=transaction_id or uuid4().hex
        if not re.fullmatch('[a-zA-Z0-9_-]{1,128}',transaction_id):raise OpsError('invalid_transaction_id')
        for _ in range(attempts):
            with self._replica() as repo:
                head,doc,files=self._restore(repo)
                if transaction_id in doc['transactions']:return head,doc['transactions'][transaction_id]
                before=(canonical(doc['data']),dict(files));result=operation(doc['data'],files);self.validator(doc['data'])
                if self.scope=='public' and (files or not public_result(result)):raise OpsError('public_binary_or_transaction_data_forbidden')
                if sum(map(len,files.values()))>MAX_BYTES or any(not re.fullmatch(r'blobs/[0-9a-f]{64}\.(?:json|pdf)',k) or k!='blobs/'+object_ref(v,k.rsplit('.',1)[-1]) for k,v in files.items()):raise OpsError('invalid_artifact_paths')
                if before==(canonical(doc['data']),files) and head:return head,result
                doc['generation']+=1;doc['inventory']={k:sha(v) for k,v in files.items()};doc['transactions'][transaction_id]=result
                doc['transactions']=dict(list(doc['transactions'].items())[-256:]);doc['seal']=digest(doc)
                entries=[]
                for path,raw in {'state.json':canonical(doc),**files}.items():
                    cached=getattr(self,'_objects',{}).get(path)
                    if cached and raw==cached[1]:
                        oid=cached[0].decode()
                    else:
                        oid=self._git(repo,['hash-object','-w','--stdin'],raw).stdout.strip().decode()
                    entries.append((path,oid))
                blobentries=[f'100644 blob {oid}\t{path[6:]}\n' for path,oid in entries if path.startswith('blobs/')]
                tree_entries=[f'100644 blob {oid}\t{path}\n' for path,oid in entries if not path.startswith('blobs/')]
                if blobentries:
                    tree=self._git(repo,['mktree'],''.join(sorted(blobentries)).encode()).stdout.strip().decode();tree_entries.append(f'040000 tree {tree}\tblobs\n')
                tree=self._git(repo,['mktree'],''.join(sorted(tree_entries)).encode()).stdout.strip().decode()
                commit=self._git(repo,['commit-tree',tree,*(['-p',head] if head else []),'-m','Operational state checkpoint']).stdout.strip().decode()
                pushed=self._git(repo,['push',self.remote,commit+':refs/heads/'+self._ref],check=False)
                if pushed.returncode==0:return commit,result
                # Lost success responses and non-fast-forward writers are retried by replaying
                # a PURE transaction against current state, never by force-pushing old data.
        raise OpsError('git_conflict_or_persistence_failure')
