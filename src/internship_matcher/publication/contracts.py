"""Public-only contract; deliberately independent of private candidate schemas."""
import ipaddress
import json
from pathlib import Path
import math
import re
import unicodedata
from urllib.parse import urlsplit,unquote,parse_qsl
from uuid import UUID
from ..operations.gitstore import OpsError,canonical,digest

PRIVATE='Dellali-Chakib/Internship-Resumes-Private'
PUBLIC='Dellali-Chakib/Internship-Matcher'
ATS={'greenhouse':'Greenhouse','lever':'Lever','workday':'Workday','ashby':'Ashby','smartrecruiters':'SmartRecruiters','icims':'iCIMS','unknown':'Unknown'}
KEYS={'schema_version','listing_id','company','role','locations','application_url','source_posted_at','ats','private_url','source_commit','source_blob','listing_fingerprint','generation','sequence','action','environment'}

def text(value,maximum=1000):
    if not isinstance(value,str) or not value.strip() or len(value)>maximum or any(unicodedata.category(c) in {'Cc','Cf','Cs'} and c not in '\n\r\t' for c in value):raise OpsError('invalid_public_display')
    return value

def web_url(value):
    if not isinstance(value,str) or len(value)>8192 or any(c.isspace() or unicodedata.category(c) in {'Cc','Cf','Cs'} for c in value) or '\\' in value:raise OpsError('unsafe_public_url')
    try:
        u=urlsplit(value);host=(u.hostname or '').encode('idna').decode().lower().rstrip('.')
        if u.scheme not in {'http','https'} or not host or u.username is not None or u.password is not None or u.port not in {None,80,443}:raise ValueError
        if host=='localhost' or host.endswith(('.localhost','.local','.internal','.onion')) or re.fullmatch(r'[0-9.]+',host) and not re.fullmatch(r'\d+\.\d+\.\d+\.\d+',host):raise ValueError
        try:
            ip=ipaddress.ip_address(host)
            if not ip.is_global or ip.is_multicast:raise ValueError
        except ValueError:
            if ':' in host or re.fullmatch(r'[0-9.]+',host) or host.startswith('0x'):raise ValueError
            if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',host) or '.' not in host:raise ValueError
        if any(unicodedata.category(c) in {'Cc','Cf','Cs'} for c in unquote(value)):raise ValueError
        if any(k.casefold() in {'token','access_token','api_key','password','authorization','secret'} for k,v in parse_qsl(u.query)):raise ValueError
    except (ValueError,UnicodeError):raise OpsError('unsafe_public_url') from None
    return value

def private_link(commit,path):
    if not isinstance(commit,str) or not re.fullmatch('[0-9a-f]{40}',commit) or not isinstance(path,str) or not re.fullmatch(r'blobs/[0-9a-f]{64}\.pdf',path):raise OpsError('invalid_private_reference')
    return 'https://github.com/'+PRIVATE+'/blob/'+commit+'/'+path

def validate_projection(p):
    if not isinstance(p,dict) or set(p)!=KEYS or type(p['schema_version']) is not int or p['schema_version']!=1:raise OpsError('publication_schema_rejected')
    try:
        if str(UUID(p['listing_id']))!=p['listing_id']:raise ValueError
    except (ValueError,TypeError,AttributeError):raise OpsError('publication_uuid_invalid') from None
    if any(not isinstance(p[k],str) for k in ['action','environment','ats','private_url']):raise OpsError('publication_type_invalid')
    if p['action'] not in {'upsert','retire'} or p['environment'] not in {'synthetic','production'} or p['ats'] not in ATS:raise OpsError('publication_enum_invalid')
    if type(p['sequence']) is not int or not 1<=p['sequence']<=1000000000:raise OpsError('publication_sequence_invalid')
    for k,n in [('source_commit',40),('source_blob',40),('listing_fingerprint',64),('generation',64)]:
        if not isinstance(p[k],str) or not re.fullmatch('[0-9a-f]{'+str(n)+'}',p[k]):raise OpsError('publication_identity_invalid')
    if type(p['source_posted_at']) is not int or not 0<p['source_posted_at']<4102444800:raise OpsError('publication_time_invalid')
    text(p['company'],500);text(p['role']);web_url(p['application_url'])
    if not isinstance(p['locations'],list) or not 1<=len(p['locations'])<=50:raise OpsError('publication_locations_invalid')
    for v in p['locations']:text(v,300)
    u=urlsplit(p['private_url'])
    if u.scheme!='https' or u.netloc!='github.com' or u.query or u.fragment:raise OpsError('private_link_invalid')
    match=re.fullmatch('/'+PRIVATE+r'/blob/([0-9a-f]{40})/(blobs/[0-9a-f]{64}\.pdf)',u.path)
    if not match or private_link(*match.groups())!=p['private_url']:raise OpsError('private_link_invalid')
    if len(canonical(p))>24000:raise OpsError('publication_payload_too_large')
    return p

def policy(value=None):
    value=json.loads((Path(__file__).resolve().parents[3]/'publication.json').read_text()) if value is None else value
    if set(value)!={'schema_version','target_term','max_age_hours','age_refresh_seconds'} or value['schema_version']!=1 or not re.fullmatch(r'(Summer|Spring|Fall|Winter) \d{4}',value['target_term']):raise OpsError('publication_policy_invalid')
    if type(value['max_age_hours']) not in {float,int} or not math.isfinite(value['max_age_hours']) or not 0<value['max_age_hours']<=8760 or type(value['age_refresh_seconds']) is not int or not 300<=value['age_refresh_seconds']<=86400:raise OpsError('publication_policy_invalid')
    return value
