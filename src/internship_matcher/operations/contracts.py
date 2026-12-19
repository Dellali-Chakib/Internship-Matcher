"""Strict ID-only wire contract; no private candidate objects accepted."""
import math
import re
from datetime import datetime
from uuid import UUID
from .gitstore import OpsError,canonical

SOURCE='Dellali-Chakib/Internship-Matcher'
UPSTREAM='SimplifyJobs/Summer2027-Internships'
KEYS={'schema_version','batch_id','source_repository','upstream_repository','upstream_branch','source_commit','source_blob','queue_commit','candidate_ids','created_at','trigger_reason'}

def stamp(value):
    try:
        parsed=datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset().total_seconds()!=0:raise ValueError
        return parsed.timestamp()
    except (ValueError,TypeError,AttributeError):raise OpsError('invalid_timestamp') from None

def validate_dispatch(value,now):
    if not isinstance(value,dict) or set(value)!=KEYS or len(canonical(value))>4096:raise OpsError('invalid_dispatch_shape')
    if type(value['schema_version']) is not int or value['schema_version']!=1:raise OpsError('unsupported_dispatch_version')
    if (value['source_repository'],value['upstream_repository'],value['upstream_branch'])!=(SOURCE,UPSTREAM,'dev'):raise OpsError('unexpected_dispatch_source')
    for key,length in [('batch_id',64),('source_commit',40),('source_blob',40),('queue_commit',40)]:
        if not isinstance(value[key],str) or not re.fullmatch('[0-9a-f]{'+str(length)+'}',value[key]):raise OpsError('invalid_dispatch_identity')
    ids=value['candidate_ids']
    try:
        if not isinstance(ids,list) or not 1<=len(ids)<=20 or any(str(UUID(i))!=i for i in ids) or len(set(ids))!=len(ids):raise ValueError
    except (ValueError,TypeError,AttributeError):raise OpsError('invalid_dispatch_ids') from None
    if value['trigger_reason'] not in {'new_candidates','retry','due_recovery'}:raise OpsError('invalid_dispatch_reason')
    if not 0<=now.timestamp()-stamp(value['created_at'])+300<86700:raise OpsError('stale_dispatch')
    return value

def validate_receipt(value,now):
    if not isinstance(value,dict) or set(value)!={'schema_version','batch_id','received_at','next_wake_at'} or type(value['schema_version']) is not int or value['schema_version']!=1 or not re.fullmatch('[0-9a-f]{64}',value['batch_id']):raise OpsError('invalid_receipt')
    if abs(stamp(value['received_at'])-now.timestamp())>86400:raise OpsError('invalid_receipt_time')
    wake=value['next_wake_at']
    if wake is not None and (type(wake) not in {int,float} or not math.isfinite(wake) or not now.timestamp()<=wake<=now.timestamp()+86400):raise OpsError('invalid_recovery_deadline')
    return value
