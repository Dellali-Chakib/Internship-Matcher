"""Atomic local candidate reconciliation, independent of validation checkpoints."""

import json
import re
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import perf_counter

from .errors import InvalidData, StateError
from .freshness import FilterPolicy, PreliminaryFilter, utc_clock
from .identity import content_fingerprint, deduplicate, digest, listing_id
from .schemas import MAX_DATASET_BYTES, decode_json, validate_dataset
from .state import FileStateStore
from .upstream import git_blob_sha, valid_sha

QUEUE_VERSION = 1
MAX_QUEUE_BYTES = 128 * 1024 * 1024
REMOVED_RETENTION_SECONDS = 7 * 86400
MAX_REMOVED_ENTRIES = 100_000
ENTRY_KEYS = {"fingerprint", "posted_at", "first_seen_at", "last_seen_at", "active", "visible", "present"}


def read_candidate_state(store: FileStateStore) -> dict | None:
    path = store.directory / "candidates.json"
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_QUEUE_BYTES + 1)
    except FileNotFoundError:
        return None
    try:
        if len(raw) > MAX_QUEUE_BYTES:
            raise ValueError
        value = decode_json(raw)
        if (not isinstance(value, dict) or type(value.get("schema_version")) is not int
                or value.get("schema_version") != QUEUE_VERSION
                or not valid_sha(value.get("source_blob_sha"))
                or not valid_sha(value.get("source_commit_sha"))
                or not re.fullmatch(r"[0-9a-f]{64}", value.get("policy_fingerprint", ""))):
            raise ValueError
        stamp = datetime.fromisoformat(value["reconciled_at"])
        if stamp.tzinfo is None or stamp.utcoffset().total_seconds() != 0:
            raise ValueError
        entries = value["index"]
        if not isinstance(entries, dict) or len(entries) > 200_000:
            raise ValueError
        for identifier, entry in entries.items():
            if listing_id(identifier) != identifier or not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
                raise ValueError
            if (not isinstance(entry["fingerprint"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", entry["fingerprint"])
                    or type(entry["posted_at"]) is not int or entry["posted_at"] <= 0
                    or any(type(entry[k]) is not bool for k in ("active", "visible", "present"))
                    or any(type(entry[k]) not in (int, float) or not 0 < entry[k] < float("inf")
                           for k in ("first_seen_at", "last_seen_at"))):
                raise ValueError
        queue_ids = value["pending_ids"] + value["review_ids"]
        if (not isinstance(value["pending_ids"], list) or not isinstance(value["review_ids"], list)
                or any(not isinstance(x, str) or x not in entries or not entries[x]["present"] for x in queue_ids)
                or len(set(queue_ids)) != len(queue_ids)):
            raise ValueError
        return value
    except (InvalidData, ValueError, TypeError, KeyError, AttributeError):
        raise StateError("invalid_candidate_state") from None


def reconcile_records(records: list[dict], *, now: datetime, policy: FilterPolicy,
                      previous: dict | None = None) -> tuple[dict, dict]:
    """Pure reconciliation over an already validated dataset. Never mutates input."""
    start = perf_counter()
    now = utc_clock(now)
    timestamp = now.timestamp()
    previous_index = previous["index"] if previous else {}
    previous_pending = set(previous["pending_ids"] + previous["review_ids"]) if previous else set()
    engine = PreliminaryFilter(policy)
    evaluations, index = [], {}
    events = Counter()
    for source in records:
        identifier = listing_id(source["id"])
        prior = previous_index.get(identifier)
        original = min(prior["posted_at"], source["date_posted"]) if prior else source["date_posted"]
        row = engine.evaluate(source, now, original_posted_at=original)
        row["id"] = identifier
        fingerprint = content_fingerprint(source)
        changes = ["newly_observed" if prior is None else
                   "updated" if prior["fingerprint"] != fingerprint else "unchanged"]
        if not source["active"]:
            changes.append("closed")
        elif prior and not prior["active"]:
            changes.append("reopened")
        if not source["is_visible"]:
            changes.append("hidden")
        elif prior and not prior["visible"]:
            changes.append("visible_again")
        if prior and not prior["present"]:
            changes.append("returned")
        if "expired" in row["exclusion_reasons"]:
            changes.append("expired")
        row["event_codes"] = changes
        row["content_fingerprint"] = fingerprint
        row["first_seen_at"] = prior["first_seen_at"] if prior else timestamp
        evaluations.append(row)
        index[identifier] = {"fingerprint": fingerprint, "posted_at": original,
                             "first_seen_at": row["first_seen_at"], "last_seen_at": timestamp,
                             "active": source["active"], "visible": source["is_visible"], "present": True}
    # Bounded tombstones record removal/reappearance without a file per old job.
    missing = []
    removed_ids = []
    for identifier, prior in previous_index.items():
        if identifier in index:
            continue
        if prior["present"]:
            removed_ids.append(identifier)
        if timestamp - prior["last_seen_at"] <= REMOVED_RETENTION_SECONDS:
            missing.append((identifier, {**prior, "present": False}))
    for identifier, entry in sorted(missing, key=lambda x: (-x[1]["last_seen_at"], x[0]))[:MAX_REMOVED_ENTRIES]:
        index[identifier] = entry
    duplicate_groups = deduplicate(evaluations, prior_pending=previous_pending)
    pending, reviews = [], []
    for row in evaluations:
        if row["classification"] == "preliminary" and not row.get("duplicate_of"):
            pending.append(row)
        elif row["classification"] == "review" and not row.get("duplicate_of"):
            reviews.append(row)
        if row["classification"] != "excluded" and not row.get("duplicate_of"):
            row["queue_status"] = "pending"
            row["event_codes"].append("pending_candidate")
        else:
            row["queue_status"] = None
        if row.get("duplicate_group"):
            row["event_codes"].append("potential_duplicate")
        events.update(row["event_codes"])
    sort_key = lambda row: (-row["original_posted_at"], row["id"])
    pending.sort(key=sort_key)
    reviews.sort(key=sort_key)
    new_ids = {row["id"] for row in pending + reviews}
    reason_counts, uncertainty_counts = Counter(), Counter()
    for row in evaluations:
        reason_counts.update(row["exclusion_reasons"])
        uncertainty_counts.update(row["uncertainty_reasons"])
    counts = {
        "total_records": len(records), "active_records": sum(row["active"] for row in records),
        "visible_records": sum(row["is_visible"] for row in records),
        "summer_2027_records": sum(row["term_status"] == "summer_2027" for row in evaluations),
        "within_freshness_window": sum(0 <= row["age_seconds"] < policy.max_age_hours * 3600 for row in evaluations),
        "preliminary_candidates": sum(row["classification"] == "preliminary" for row in evaluations),
        "ambiguous_candidates": sum(row["classification"] == "review" for row in evaluations),
        "excluded_candidates": sum(row["classification"] == "excluded" for row in evaluations),
        "pending_candidates": len(pending), "pending_review": len(reviews),
        "potential_duplicate_records": sum(len(group["ids"]) for group in duplicate_groups),
        "duplicate_aliases_suppressed": sum(len(group["aliases"]) for group in duplicate_groups),
        "new_queue_entries": len(new_ids - previous_pending),
        "retired_queue_entries": len(previous_pending - new_ids),
        "removed_listings": len(removed_ids),
    }
    report = {"as_of": now.isoformat(), "policy": asdict(policy), "counts": counts,
              "exclusion_counts": dict(sorted(reason_counts.items())),
              "uncertainty_counts": dict(sorted(uncertainty_counts.items())),
              "event_counts": dict(sorted(events.items())) | {"removed": len(removed_ids)},
              "candidates": pending, "review_candidates": reviews,
              "deduplication": duplicate_groups, "removed_ids": sorted(removed_ids),
              "evaluations": evaluations,
              "filtering_seconds": round(perf_counter() - start, 6)}
    state = {"schema_version": QUEUE_VERSION, "reconciled_at": now.isoformat(),
             "policy_fingerprint": digest(asdict(policy)), "index": index,
             "pending_ids": [row["id"] for row in pending], "review_ids": [row["id"] for row in reviews]}
    return report, state


def cleanup_snapshots(store: FileStateStore) -> int:
    """Caller holds shared check/reconcile lock; pin validation AND queue checkpoints."""
    current = store.load()
    candidates = read_candidate_state(store)
    if current is None:
        raise StateError("no_validated_snapshot")
    pins = {current.blob_sha}
    if candidates:
        pins.add(candidates["source_blob_sha"])
    directory = store.directory / "snapshots"
    snapshots = [path for path in directory.glob("*.json") if valid_sha(path.stem) and not path.is_symlink()]
    spare = sorted((path for path in snapshots if path.stem not in pins),
                   key=lambda path: (-path.stat().st_mtime_ns, path.name))[:1]
    keep = pins | {path.stem for path in spare}
    count = 0
    for path in snapshots:
        if path.stem not in keep:
            path.unlink()
            count += 1
    return count


def reconcile(store: FileStateStore, *, now: datetime | None = None,
              policy: FilterPolicy | None = None, dry_run: bool = False) -> dict:
    start = perf_counter()
    now, policy = utc_clock(now), policy or FilterPolicy()
    with store.lock():
        snapshot = store.load()
        if snapshot is None:
            raise StateError("no_validated_snapshot")
        previous = read_candidate_state(store)
        # Revalidate only once per invocation; no unsafe cross-process object cache.
        data = (store.directory / snapshot.snapshot_path).read_bytes()
        if git_blob_sha(data) != snapshot.blob_sha:
            raise StateError("invalid_local_state")
        # Validate with at least the original validation clock for historical analysis.
        # Filtering always uses requested now, excluding not-yet-posted candidates.
        validated_at = datetime.fromisoformat(snapshot.last_successful_check_at)
        records = validate_dataset(data, now=max(now, validated_at))
        if len(records) != snapshot.record_count:
            raise StateError("snapshot_record_count_mismatch")
        report, state = reconcile_records(records, now=now, policy=policy, previous=previous)
        state.update(source_blob_sha=snapshot.blob_sha, source_commit_sha=snapshot.validated_commit_sha)
        report.update(status="candidate_reconciliation", dry_run=dry_run,
                      source_blob_sha=snapshot.blob_sha, source_commit_sha=snapshot.validated_commit_sha)
        if not dry_run:
            payload = (json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n").encode()
            if len(payload) > MAX_QUEUE_BYTES:
                raise StateError("candidate_state_size_limit")
            store._atomic_write(store.directory / "candidates.json", payload)
            # No deletion before queue commit; failed reconciliation retains pinned sources.
            try:
                report["snapshots_pruned"] = cleanup_snapshots(store)
            except OSError:
                report["cleanup_warning"] = "snapshot_cleanup_io_failure"
        report["elapsed_seconds"] = round(perf_counter() - start, 6)
        return report


def fixture_candidates(path: Path, *, now: datetime, policy: FilterPolicy) -> dict:
    with path.open("rb") as handle:
        records = validate_dataset(handle.read(MAX_DATASET_BYTES + 1), now=utc_clock(now))
    report, _ = reconcile_records(records, now=now, policy=policy)
    return {"status": "fixture_candidates", "dry_run": True, **report}


def public_report(report: dict, *, limit: int = 20, details: bool = False) -> dict:
    result = {key: value for key, value in report.items() if key != "evaluations"}
    for key in ("candidates", "review_candidates", "deduplication", "removed_ids"):
        result[key] = result[key][:limit]
    if details:
        result["evaluations"] = report["evaluations"]
    result["output_limit"] = limit
    return result
