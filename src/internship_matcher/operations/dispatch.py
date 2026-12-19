"""Fixed-target workflow dispatch. Default off; secrets never enter payload/logging."""
import json
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
from email.utils import parsedate_to_datetime
from .gitstore import OpsError,canonical
from .contracts import validate_dispatch

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

class WorkflowDispatch:
    URL='https://api.github.com/repos/Dellali-Chakib/Internship-Resumes-Private/actions/workflows/private-worker.yml/dispatches'
    def __init__(self,*,clock,enabled=False,authorized=False,token=None,open_response=None):
        self.clock=clock;self.enabled=enabled;self.authorized=authorized;self.token=token;self.open=open_response or build_opener(NoRedirect).open;self.retry_after=300
    def send(self,payload):
        validate_dispatch(payload,self.clock())
        if not self.enabled or not self.authorized:raise OpsError('dispatch_disabled')
        if not self.token:raise OpsError('dispatch_credentials_missing')
        request=Request(self.URL,data=canonical({'ref':'main','inputs':{'mode':'production','batch':json.dumps(payload,separators=(',',':'))}}),headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2026-03-10','Authorization':'Bearer '+self.token,'Content-Type':'application/json'},method='POST')
        try:
            with self.open(request,timeout=15) as response:
                if response.status not in {200,204}:raise OpsError('dispatch_unexpected_response')
                response.read(4097)
            return 'accepted'
        except HTTPError as exc:
            retry=exc.headers.get('Retry-After','300')
            try:self.retry_after=max(300,min(86400,float(retry)))
            except ValueError:
                try:self.retry_after=max(300,min(86400,parsedate_to_datetime(retry).timestamp()-self.clock().timestamp()))
                except (ValueError,TypeError):self.retry_after=300
            code='dispatch_rate_limited' if exc.code==429 or exc.headers.get('X-RateLimit-Remaining')=='0' else 'dispatch_authentication_failure' if exc.code in {401,403,404} else 'dispatch_temporary_failure'
            raise OpsError(code) from None
        except (URLError,TimeoutError,OSError):raise OpsError('dispatch_ambiguous_timeout') from None
