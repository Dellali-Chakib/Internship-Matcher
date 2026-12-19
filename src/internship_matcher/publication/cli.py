"""Offline publication inspection/preview/local synthetic backend only."""
import difflib
import json
from pathlib import Path
from datetime import UTC,datetime
from ..operations.gitstore import GitStore,OpsError,decode
from ..operations.listener import validate_state
from .contracts import validate_projection
from .repository import PublicationRepository,reconcile,source_view
from .readme import validate

def configure(commands):
    p=commands.add_parser('publish',help='Phase 8 local publication; never calls Gemini')
    p.add_argument('operation',choices=['inspect','validate','preview','reconcile','prune','diff','health'])
    p.add_argument('--remote',type=Path);p.add_argument('--source-remote',type=Path);p.add_argument('--projection',type=Path);p.add_argument('--at');p.add_argument('--source-failed',action='store_true');p.add_argument('--dry-run',action='store_true');p.add_argument('--output',type=Path)

def run(args):
    try:
        payload=decode(args.projection.read_bytes()) if args.projection else []
        if isinstance(payload,dict):payload=[payload]
        if not isinstance(payload,list):raise OpsError('publication_payload_invalid')
        for p in payload:validate_projection(p)
        if args.operation=='validate' and not args.remote:return {'status':'valid_public_projection','count':len(payload)},0
        if args.remote is None:raise OpsError('synthetic_public_remote_required')
        target=PublicationRepository(args.remote,scratch=Path('.tmp/publication-replica'))
        head,doc,state=target.read()
        if args.operation in {'inspect','health','validate'}:
            if args.operation=='validate':validate(doc)
            return {'status':'validated','rows':len(state['rows']),'public_revision':head,'health':state['health'],'as_of':state['as_of'],'source_checked':state['source_checked'],'published':state['published']},0
        if args.source_remote is None:raise OpsError('validated_source_remote_required')
        source=GitStore(args.source_remote,'public',scratch=Path('.tmp/publication-source'),validator=validate_state)
        now=datetime.fromisoformat(args.at) if args.at else datetime.now(UTC)
        configuration=json.loads((Path(__file__).resolve().parents[3]/'publication.json').read_text())
        result=reconcile(target,source_view(source,failed=args.source_failed),now=now,updates=payload,configuration=configuration,dry_run=args.dry_run or args.operation in {'preview','diff'})
        if args.output:
            path=args.output.absolute();root=Path.cwd().resolve()/'.tmp'
            if not path.resolve().is_relative_to(root) or any(p.is_symlink() for p in [path,*path.parents]):raise OpsError('preview_output_must_be_ignored_tmp')
            path.parent.mkdir(parents=True,exist_ok=True);path.write_text(result['readme'])
        return {k:v for k,v in result.items() if k!='readme'}|{'status':'publication_simulated','rows':result['readme'].count('[PDF]('),'output_written':bool(args.output),'diff_lines':len(list(difflib.unified_diff(doc.splitlines(),result['readme'].splitlines())))},0
    except (OpsError,OSError,ValueError,KeyError,TypeError):return {'status':'blocked','code':'invalid_or_unavailable_publication_input'},4
