"""Local source/filter and synthetic publication CLI; production stays disabled."""

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter

from .detector import check
from .errors import InvalidData, StateError
from .freshness import FilterPolicy, utc_clock
from .queue import cleanup_snapshots, fixture_candidates, public_report, reconcile
from .schemas import MAX_DATASET_BYTES, validate_dataset
from .state import FileStateStore
from .upstream import UpstreamClient

EXIT_CODES = {"unchanged": 0, "validated_new_snapshot": 0, "state": 0,
              "valid_fixture": 0, "retryable_failure": 2,
              "invalid_upstream_data": 3, "local_state_failure": 4,
              "candidate_reconciliation": 0, "fixture_candidates": 0, "snapshot_cleanup": 0}


def _clock(value):
    try:
        return utc_clock(datetime.fromisoformat(value))
    except ValueError:
        raise argparse.ArgumentTypeError("use an ISO-8601 time with explicit UTC offset") from None


def _limit(value):
    try:
        number = int(value)
        if not 0 <= number <= 100_000:
            raise ValueError
        return number
    except ValueError:
        raise argparse.ArgumentTypeError("limit must be between 0 and 100000") from None


def _filter_arguments(command):
    command.add_argument("--at", type=_clock, help="ISO-8601 aware reference time; default UTC now")
    command.add_argument("--max-job-age-hours", type=float, default=24)
    command.add_argument("--unknown-terms", choices=("review", "exclude"), default="review")
    command.add_argument("--ambiguous-roles", choices=("review", "include", "exclude"), default="review")
    command.add_argument("--role-term", action="append", default=[], help="Additional public role phrase")
    command.add_argument("--limit", type=_limit, default=20, help="Per-list output limit; counts remain full")
    command.add_argument("--details", action="store_true", help="Include every evaluated listing")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    polling = commands.add_parser("check", help="Check metadata; download only changed data")
    polling.add_argument("--state-dir", type=Path, default=Path(".local-state"))
    polling.add_argument("--attempts", type=int, choices=range(1, 6), default=3)
    polling.add_argument("--reconcile", action="store_true", help="Reconcile locally after successful check, even unchanged")
    _filter_arguments(polling)
    for name in ("candidates", "reconcile", "pending", "dedup"):
        command = commands.add_parser(name, help="Offline candidate/queue reconciliation and inspection")
        command.add_argument("--state-dir", type=Path, default=Path(".local-state"))
        _filter_arguments(command)
        if name == "candidates":
            command.add_argument("--fixture", type=Path, help="Validate and filter fixture without state or network")
        if name == "reconcile":
            command.add_argument("--dry-run", action="store_true", help="Do not write candidate state or delete snapshots")
    cleanup = commands.add_parser("cleanup", help="Prune old unpinned snapshots locally")
    cleanup.add_argument("--state-dir", type=Path, default=Path(".local-state"))
    status = commands.add_parser("status", help="Inspect and verify current local snapshot")
    status.add_argument("--state-dir", type=Path, default=Path(".local-state"))
    validate = commands.add_parser("validate", help="Validate fixture offline without saving state")
    validate.add_argument("path", type=Path)
    from .operations.cli import configure
    configure(commands)
    from .publication.cli import configure as configure_publication
    configure_publication(commands)
    args = parser.parse_args(argv)
    start = perf_counter()
    if hasattr(args, "max_job_age_hours"):
        try:
            policy = FilterPolicy(args.max_job_age_hours, args.unknown_terms,
                                  args.ambiguous_roles, tuple(args.role_term))
        except ValueError:
            parser.error("invalid public filter policy")
    try:
        if args.command == "publish":
            from .publication.cli import run as run_publication
            result,code=run_publication(args)
            print(json.dumps(result,sort_keys=True))
            return code
        elif args.command == "ops":
            from .operations.cli import run
            result,code=run(args)
            print(json.dumps(result,sort_keys=True))
            return code
        elif args.command == "check":
            result = check(UpstreamClient.from_environment(attempts=args.attempts),
                           FileStateStore(args.state_dir))
            if args.reconcile and result["status"] in {"unchanged", "validated_new_snapshot"}:
                result["reconciliation"] = public_report(
                    reconcile(FileStateStore(args.state_dir), now=args.at, policy=policy),
                    limit=args.limit, details=args.details)
        elif args.command in {"candidates", "reconcile", "pending", "dedup"}:
            if args.command == "candidates" and args.fixture:
                report = fixture_candidates(args.fixture, now=utc_clock(args.at), policy=policy)
            else:
                report = reconcile(FileStateStore(args.state_dir), now=args.at, policy=policy,
                                   dry_run=args.command != "reconcile" or args.dry_run)
            result = public_report(report, limit=args.limit, details=args.details)
            result["operation"] = args.command
        elif args.command == "cleanup":
            store = FileStateStore(args.state_dir)
            with store.lock():
                result = {"status": "snapshot_cleanup", "snapshots_pruned": cleanup_snapshots(store)}
        elif args.command == "status":
            store = FileStateStore(args.state_dir)
            state = None
            if store.directory.exists():
                with store.lock():
                    state = store.load()
            result = {"status": "state", "state": asdict(state) if state else None}
        else:
            with args.path.open("rb") as handle:
                records = validate_dataset(handle.read(MAX_DATASET_BYTES + 1))
            result = {"status": "valid_fixture", "record_count": len(records)}
    except InvalidData as exc:
        result = {"status": "invalid_upstream_data", "code": exc.code}
    except StateError as exc:
        result = {"status": "local_state_failure", "code": exc.code}
    except OSError:
        result = {"status": "local_state_failure", "code": "local_io_failure"}
    result.setdefault("elapsed_seconds", round(perf_counter() - start, 6))
    print(json.dumps(result, sort_keys=True))
    return EXIT_CODES[result["status"]]
