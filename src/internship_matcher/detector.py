"""Phase 1 validates snapshots only, never marks listings processed."""

from dataclasses import asdict, replace
from datetime import UTC, datetime
from time import perf_counter

from .errors import InvalidData, RetryableFailure, StateError
from .schemas import VALIDATOR_VERSION, validate_dataset
from .state import SnapshotState, StateStore
from .upstream import BRANCH, LISTINGS_PATH, REPOSITORY, UpstreamClient


def check(client: UpstreamClient, store: StateStore, *, now=None) -> dict:
    start = perf_counter()
    request_start, byte_start = client.request_count, client.download_bytes
    result = {}
    try:
        with store.lock():
            previous = store.load()
            revision = client.revision()
            if previous is not None and previous.blob_sha == revision.blob_sha:
                stamp = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
                state = replace(previous, validated_commit_sha=revision.commit_sha,
                                last_successful_check_at=stamp)
                store.save(state)
                result = {"status": "unchanged", "state": asdict(state)}
            else:
                data = client.fetch(revision)
                records = validate_dataset(data, now=now)
                stamp = (now or datetime.now(UTC)).astimezone(UTC).isoformat()
                state = SnapshotState(1, VALIDATOR_VERSION, REPOSITORY, BRANCH, LISTINGS_PATH,
                                      revision.commit_sha, revision.blob_sha, stamp,
                                      f"snapshots/{revision.blob_sha}.json", len(records))
                store.save(state, data)
                result = {"status": "validated_new_snapshot", "state": asdict(state)}
    except RetryableFailure as exc:
        result = {"status": "retryable_failure", "code": exc.code}
        if exc.retry_after_seconds is not None:
            result["retry_after_seconds"] = exc.retry_after_seconds
    except InvalidData as exc:
        result = {"status": "invalid_upstream_data", "code": exc.code}
    except StateError as exc:
        result = {"status": "local_state_failure", "code": exc.code}
    except OSError:
        result = {"status": "local_state_failure", "code": "state_io_failure"}
    result.update(elapsed_seconds=round(perf_counter() - start, 6),
                  request_count=client.request_count - request_start,
                  response_bytes=client.download_bytes - byte_start)
    return result
