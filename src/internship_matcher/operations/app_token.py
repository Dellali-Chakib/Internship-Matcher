"""Optional narrowly scoped GitHub App installation credential; never called by default."""
import base64
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.request import Request,build_opener
from .dispatch import NoRedirect
from .gitstore import OpsError,canonical

def b64(raw):return base64.urlsafe_b64encode(raw).rstrip(b'=')

class AppToken:
    def __init__(self,issuer,installation,key,*,clock,open_response=None,signer=None):
        if not re.fullmatch(r'(?:[0-9]{1,20}|Iv[0-9A-Za-z.]{1,100})',issuer or '') or not re.fullmatch('[0-9]{1,20}',installation or '') or not key:raise OpsError('dispatch_app_configuration_missing')
        self.issuer=issuer;self.installation=installation;self.key=key;self.clock=clock;self.open=open_response or build_opener(NoRedirect).open;self.signer=signer or self._sign
    def _sign(self,message):
        try:
            Path('.tmp').mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='app-sign-',dir='.tmp') as temp:
                path=Path(temp)/'key.pem';path.touch(mode=0o600);path.write_text(self.key)
                p=subprocess.run(['openssl','dgst','-sha256','-sign',str(path)],input=message,capture_output=True,timeout=5,env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'LANG':'C'})
                if p.returncode or not 32<len(p.stdout)<2048:raise ValueError
                return p.stdout
        except Exception:raise OpsError('dispatch_app_signing_failed') from None
    def mint(self):
        now=int(self.clock().timestamp());message=b64(canonical({'alg':'RS256','typ':'JWT'}))+b'.'+b64(canonical({'iat':now-60,'exp':now+540,'iss':self.issuer}))
        jwt=(message+b'.'+b64(self.signer(message))).decode()
        req=Request('https://api.github.com/app/installations/'+self.installation+'/access_tokens',method='POST',data=canonical({'repositories':['Internship-Resumes-Private'],'permissions':{'actions':'write'}}),headers={'Authorization':'Bearer '+jwt,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2026-03-10','Content-Type':'application/json'})
        try:
            with self.open(req,timeout=15) as response:
                if response.status!=201:raise ValueError
                raw=response.read(65537)
            if len(raw)>65536:raise ValueError
            value=json.loads(raw);permissions=value['permissions']
            if set(permissions)-{'actions','metadata'} or permissions.get('actions')!='write' or permissions.get('metadata','read')!='read':raise ValueError
            remaining=datetime.fromisoformat(value['expires_at'].replace('Z','+00:00')).timestamp()-self.clock().timestamp()
            if not 0<remaining<=3660 or not isinstance(value['token'],str) or not 1<=len(value['token'])<=4096:raise ValueError
            if 'repositories' in value and any(r['full_name']!='Dellali-Chakib/Internship-Resumes-Private' for r in value['repositories']):raise ValueError
            return value['token']
        except Exception:raise OpsError('dispatch_app_exchange_failed') from None
