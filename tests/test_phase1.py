"""Offline boundary/fault tests; fake transport and clocks, no external services."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from internship_matcher.cli import main
from internship_matcher.detector import check
from internship_matcher.errors import InvalidData, RetryableFailure, StateError
from internship_matcher.schemas import CATEGORY_ALIASES, normalized_category, validate_dataset
from internship_matcher.state import FileStateStore
from internship_matcher.upstream import (
    API_ROOT, LISTINGS_PATH, NoRedirect, UpstreamClient, git_blob_sha,
)

NOW = datetime(2026, 12, 9, tzinfo=UTC)
COMMIT = "a" * 40
OTHER_COMMIT = "b" * 40
FIXTURE = Path(__file__).parent / "fixtures/listings-v1.json"
DATA = FIXTURE.read_bytes()
RECORD = json.loads(DATA)[0]


def encoded(value):
    return json.dumps(value).encode()


class Response(io.BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        for k, v in (headers or {"Content-Length": str(len(body))}).items():
            self.headers[k] = v


class Transport:
    def __init__(self, events):
        self.events = list(events)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if not self.events:
            raise AssertionError("unexpected HTTP request")
        event = self.events.pop(0)
        if isinstance(event, BaseException):
            raise event
        return event


def metadata(data=DATA, commit=COMMIT, blob=None):
    return [
        Response(encoded({"ref": "refs/heads/dev", "object": {"type": "commit", "sha": commit}})),
        Response(encoded({"truncated": False, "tree": [{
            "path": LISTINGS_PATH, "mode": "100644", "type": "blob",
            "sha": blob or git_blob_sha(data), "size": len(data),
        }]})),
    ]


def client(events, **kwargs):
    transport = Transport(events)
    sleeps = []
    result = UpstreamClient(open_response=transport, sleep=sleeps.append,
                            clock=lambda: NOW.timestamp(), jitter=lambda: 0, **kwargs)
    return result, transport, sleeps


def http_error(code, headers=None):
    message = Message()
    for k, v in (headers or {}).items():
        message[k] = v
    return HTTPError(API_ROOT, code, "untrusted body and credentials", message, None)


class OfflineTests(unittest.TestCase):
    def setUp(self):
        # Even accidental default-client use cannot access the network.
        self.network_guard = patch("socket.create_connection", side_effect=AssertionError("network forbidden"))
        self.network_guard.start()
        self.directory = tempfile.TemporaryDirectory(prefix=".local-state-test-", dir=Path(__file__).parent.parent)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.network_guard.stop)
        self.store = FileStateStore(Path(self.directory.name))

    def seed(self, data=DATA):
        api, _, _ = client(metadata(data) + [Response(data)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "validated_new_snapshot", result)
        return result

    def disk_state(self):
        return (self.store.directory / "state.json").read_bytes()

    def test_valid_metadata(self):
        api, transport, _ = client(metadata())
        revision = api.revision()
        self.assertEqual(revision.commit_sha, COMMIT)
        self.assertEqual(revision.blob_sha, git_blob_sha(DATA))
        self.assertEqual(api.request_count, 2)
        self.assertEqual(transport.requests[1].full_url, API_ROOT + f"/git/trees/{COMMIT}?recursive=1")

    def test_changed_snapshot_three_requests(self):
        api, transport, _ = client(metadata() + [Response(DATA)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "validated_new_snapshot")
        self.assertEqual(result["request_count"], 3)
        self.assertIn(f"/{COMMIT}/", transport.requests[-1].full_url)
        self.assertNotIn("/dev/", transport.requests[-1].full_url)

    def test_unchanged_no_dataset_download_two_requests(self):
        self.seed()
        api, transport, _ = client(metadata(commit=OTHER_COMMIT))
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "unchanged")
        self.assertEqual(result["request_count"], 2)
        self.assertEqual(len(transport.requests), 2)
        self.assertTrue(all("raw.githubusercontent.com" not in r.full_url for r in transport.requests))
        self.assertEqual(self.store.load().validated_commit_sha, OTHER_COMMIT)

    def test_changed_existing_snapshot(self):
        self.seed()
        row = dict(RECORD, title="Revised public title")
        data = encoded([row])
        api, _, _ = client(metadata(data, OTHER_COMMIT) + [Response(data)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "validated_new_snapshot")
        self.assertEqual(self.store.load().blob_sha, git_blob_sha(data))

    def test_branch_moves_pinned_download_remains_consistent(self):
        api, transport, _ = client(metadata() + [Response(DATA)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["state"]["validated_commit_sha"], COMMIT)
        self.assertIn(COMMIT, transport.requests[2].full_url)
        self.assertEqual(api.request_count, 3)  # No moving-head re-fetch/race.

    def test_pinned_revision_temporarily_unavailable_is_bounded(self):
        api, _, sleeps = client(metadata() + [http_error(404) for _ in range(3)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "retryable_failure")
        self.assertEqual(result["request_count"], 5)
        self.assertEqual(len(sleeps), 2)
        self.assertIsNone(self.store.load())

    def test_valid_dataset_preserved(self):
        self.assertEqual(validate_dataset(DATA, now=NOW), [RECORD])

    def test_malformed_json_rejected(self):
        with self.assertRaises(InvalidData):
            validate_dataset(b"[{", now=NOW)

    def test_malformed_json_transfer_bounded_retries(self):
        data = b"[{"
        api, _, sleeps = client(metadata(data) + [Response(data) for _ in range(3)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "invalid_upstream_data")
        self.assertEqual(result["code"], "malformed_json")
        self.assertEqual(len(sleeps), 2)

    def test_wrong_root_and_empty_snapshot(self):
        for value in ({}, None, True, [], [None]):
            with self.subTest(value=value), self.assertRaises(InvalidData):
                validate_dataset(encoded(value), now=NOW)

    def test_missing_required_fields(self):
        for key in ("id", "source", "active", "terms", "sponsorship", "url", "date_updated"):
            row = dict(RECORD)
            del row[key]
            with self.subTest(key=key), self.assertRaises(InvalidData):
                validate_dataset(encoded([row]), now=NOW)

    def test_incorrect_types(self):
        for key, value in (("title", 1), ("active", 1), ("is_visible", "true"),
                           ("date_posted", True), ("date_updated", 1.5),
                           ("locations", "Remote"), ("terms", [5]),
                           ("degrees", [None]), ("category", [])):
            with self.subTest(key=key), self.assertRaises(InvalidData):
                validate_dataset(encoded([dict(RECORD, **{key: value})]), now=NOW)

    def test_duplicate_identifiers(self):
        with self.assertRaisesRegex(InvalidData, "duplicate_listing_id"):
            validate_dataset(encoded([RECORD, RECORD]), now=NOW)

    def test_uuid_alias_duplicate(self):
        with self.assertRaisesRegex(InvalidData, "duplicate_listing_id"):
            validate_dataset(encoded([RECORD, dict(RECORD, id=RECORD["id"].upper())]), now=NOW)

    def test_invalid_id(self):
        with self.assertRaisesRegex(InvalidData, "invalid_listing_id"):
            validate_dataset(encoded([dict(RECORD, id="not-a-uuid")]), now=NOW)

    def test_category_aliases_preserve_original(self):
        for short, full in CATEGORY_ALIASES.items():
            for category in (short, full):
                row = dict(RECORD, category=category)
                self.assertEqual(validate_dataset(encoded([row]), now=NOW)[0]["category"], category)
                self.assertEqual(normalized_category(category), full)

    def test_unknown_category_not_eligibility(self):
        row = dict(RECORD, category="Future Category", sponsorship="Unspecified new value")
        self.assertEqual(validate_dataset(encoded([row]), now=NOW), [row])
        self.assertIsNone(normalized_category(row["category"]))

    def test_optional_metadata_absent(self):
        row = dict(RECORD)
        del row["category"], row["degrees"]
        self.assertEqual(validate_dataset(encoded([row]), now=NOW), [row])

    def test_unknown_fields_preserved(self):
        row = dict(RECORD, future_field={"nested": ["original", 7]})
        self.assertEqual(validate_dataset(encoded([row]), now=NOW), [row])

    def test_future_and_invalid_timestamps(self):
        for value in (0, -1, 10**30, int(NOW.timestamp()) + 301, "1735689600", True):
            for field in ("date_posted", "date_updated"):
                with self.subTest(value=value, field=field), self.assertRaises(InvalidData):
                    validate_dataset(encoded([dict(RECORD, **{field: value})]), now=NOW)

    def test_future_clock_skew_boundary(self):
        row = dict(RECORD, date_posted=int(NOW.timestamp()) + 300)
        self.assertEqual(validate_dataset(encoded([row]), now=NOW), [row])

    def test_historical_and_closed_records_are_schema_valid(self):
        # No Phase 2 filtering, processing or backfill is implemented.
        row = dict(RECORD, active=False, is_visible=False, date_posted=1, terms=["Summer 2024"])
        self.assertEqual(validate_dataset(encoded([row]), now=NOW), [row])

    def test_invalid_application_urls(self):
        for url in ("javascript:alert(1)", "/relative", "https://", "https://user:pass@example.com/x",
                    "https://example.com/white space", "https://example.com:99999/x", "https://example.com\\evil"):
            with self.subTest(url=url), self.assertRaises(InvalidData):
                validate_dataset(encoded([dict(RECORD, url=url)]), now=NOW)

    def test_json_duplicate_keys_nonfinite_and_utf8(self):
        for body in (b'[{"id":"a","id":"b"}]', b'[NaN]', b'\xff'):
            with self.subTest(body=body), self.assertRaises(InvalidData):
                validate_dataset(body, now=NOW)

    def test_timeout_is_bounded(self):
        api, _, sleeps = client([TimeoutError("SECRET should never appear") for _ in range(3)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "retryable_failure")
        self.assertEqual(result["request_count"], 3)
        self.assertEqual(sleeps, [0.5, 1.0])
        self.assertNotIn("SECRET", json.dumps(result))

    def test_rate_limit_honors_retry_after(self):
        api, _, sleeps = client([http_error(429, {"Retry-After": "2"})] + metadata())
        api.revision()
        self.assertEqual(sleeps, [2.0])

    def test_rate_limit_long_wait_defers_without_sleep(self):
        api, _, sleeps = client([http_error(403, {"Retry-After": "120"})])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["retry_after_seconds"], 120)
        self.assertEqual(result["request_count"], 1)
        self.assertEqual(sleeps, [])

    def test_rate_limit_reset_and_secondary_default(self):
        for headers in ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(NOW.timestamp()) + 100)}, {}):
            api, _, sleeps = client([http_error(403, headers)])
            with self.assertRaises(RetryableFailure):
                api.revision()
            self.assertEqual(sleeps, [])

    def test_retry_after_http_date(self):
        header = format_datetime(datetime.fromtimestamp(NOW.timestamp() + 2, UTC), usegmt=True)
        api, _, sleeps = client([http_error(503, {"Retry-After": header})] + metadata())
        api.revision()
        self.assertEqual(sleeps, [2])

    def test_temporary_server_failure_recovers(self):
        api, _, sleeps = client([http_error(503)] + metadata())
        api.revision()
        self.assertEqual(api.request_count, 3)
        self.assertEqual(len(sleeps), 1)

    def test_server_failure_exhaustion_preserves_state(self):
        self.seed()
        previous = self.disk_state()
        api, _, _ = client([http_error(503) for _ in range(3)])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "retryable_failure")
        self.assertEqual(self.disk_state(), previous)

    def test_git_blob_hash_is_not_file_checksum(self):
        # Known Git empty-blob object ID.
        self.assertEqual(git_blob_sha(b""), "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391")
        self.assertNotEqual(git_blob_sha(DATA), hashlib.sha1(DATA).hexdigest())
        self.assertNotEqual(git_blob_sha(DATA), hashlib.sha256(DATA).hexdigest())

    def test_checksum_mismatch_preserves_previous_state(self):
        self.seed()
        previous = self.disk_state()
        wrong = DATA.replace(b"Example", b"Changed")
        api, _, _ = client(metadata(wrong, blob="c" * 40) + [Response(wrong) for _ in range(3)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["code"], "git_blob_checksum_mismatch")
        self.assertEqual(self.disk_state(), previous)

    def test_failed_fetch_preserves_previous_snapshot(self):
        self.seed()
        previous = self.disk_state()
        api, _, _ = client(metadata(blob="d" * 40) + [URLError("sensitive") for _ in range(3)])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "retryable_failure")
        self.assertEqual(self.disk_state(), previous)
        self.assertEqual((self.store.directory / self.store.load().snapshot_path).read_bytes(), DATA)

    def test_failed_validation_preserves_previous_state(self):
        self.seed()
        previous = self.disk_state()
        row = dict(RECORD)
        del row["active"]
        data = encoded([row])
        api, _, _ = client(metadata(data) + [Response(data)])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "invalid_upstream_data")
        self.assertEqual(self.disk_state(), previous)

    def test_atomic_write_interruption_before_pointer(self):
        self.seed()
        previous = self.disk_state()
        data = encoded([dict(RECORD, title="Next")])
        api, _, _ = client(metadata(data, OTHER_COMMIT) + [Response(data)])
        real_replace = os.replace
        def fail_pointer(source, target):
            if Path(target).name == "state.json":
                raise OSError("simulated interruption")
            return real_replace(source, target)
        with patch("internship_matcher.state.os.replace", side_effect=fail_pointer):
            result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "local_state_failure")
        self.assertEqual(self.disk_state(), previous)
        self.assertFalse(list(self.store.directory.rglob(".tmp-*")))
        # Orphan immutable snapshot is safe; a fresh process resumes normally.
        restarted = FileStateStore(self.store.directory)
        self.assertEqual(restarted.load().blob_sha, git_blob_sha(DATA))
        api, _, _ = client(metadata(data, OTHER_COMMIT) + [Response(data)])
        self.assertEqual(check(api, restarted, now=NOW)["status"], "validated_new_snapshot")

    def test_atomic_snapshot_failure_preserves_state(self):
        self.seed()
        previous = self.disk_state()
        data = encoded([dict(RECORD, title="Next")])
        api, _, _ = client(metadata(data) + [Response(data)])
        with patch("internship_matcher.state.os.replace", side_effect=OSError("disk full")):
            self.assertEqual(check(api, self.store, now=NOW)["status"], "local_state_failure")
        self.assertEqual(self.disk_state(), previous)

    def test_restart_recovery_unchanged(self):
        self.seed()
        api, _, _ = client(metadata())
        self.assertEqual(check(api, FileStateStore(self.store.directory), now=NOW)["status"], "unchanged")

    def test_missing_local_snapshot_not_treated_unchanged(self):
        self.seed()
        (self.store.directory / self.store.load().snapshot_path).unlink()
        api, _, _ = client([])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "local_state_failure")
        self.assertEqual(api.request_count, 0)

    def test_local_corruption_not_silently_overwritten(self):
        self.seed()
        (self.store.directory / self.store.load().snapshot_path).write_bytes(b"bad")
        api, _, _ = client([])
        self.assertEqual(check(api, self.store, now=NOW)["code"], "invalid_local_state")

    def test_local_path_traversal_rejected(self):
        self.seed()
        state = json.loads(self.disk_state())
        state["snapshot_path"] = "../outside.json"
        (self.store.directory / "state.json").write_text(json.dumps(state))
        with self.assertRaises(StateError):
            self.store.load()

    def test_concurrent_state_lock(self):
        with self.store.lock():
            api, _, _ = client([])
            self.assertEqual(check(api, FileStateStore(self.store.directory), now=NOW)["code"], "state_busy")
            self.assertEqual(api.request_count, 0)

    def test_large_file_raw_download(self):
        row = dict(RECORD, future_padding="x" * (13 * 1024 * 1024))
        data = encoded([row])
        api, transport, _ = client(metadata(data) + [Response(data)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "validated_new_snapshot")
        self.assertTrue(transport.requests[-1].full_url.startswith("https://raw.githubusercontent.com/"))
        self.assertEqual((self.store.directory / self.store.load().snapshot_path).read_bytes(), data)
        api, transport, _ = client(metadata(data))
        self.assertEqual(check(api, self.store, now=NOW)["status"], "unchanged")
        self.assertEqual(len(transport.requests), 2)
        self.assertLess(api.download_bytes, 4096)

    def test_incomplete_response_retries(self):
        body = encoded({})
        broken = [Response(body, headers={"Content-Length": str(len(body) + 5)}) for _ in range(3)]
        api, _, _ = client(broken)
        with self.assertRaisesRegex(RetryableFailure, "incomplete_response"):
            api.revision()
        self.assertEqual(api.request_count, 3)

    def test_response_size_bound(self):
        api, _, _ = client([Response(b"", headers={"Content-Length": str(10**12)})])
        with self.assertRaisesRegex(InvalidData, "response_size_limit"):
            api.revision()

    def test_truncated_tree_is_not_partial_success(self):
        ref = metadata()[0]
        api, _, _ = client([ref, Response(encoded({"truncated": True, "tree": []}))])
        self.assertEqual(check(api, self.store, now=NOW)["status"], "invalid_upstream_data")

    def test_invalid_metadata_shapes(self):
        for value in ({}, [], {"ref": "refs/heads/dev", "object": {"type": "commit", "sha": "bad"}}):
            api, _, _ = client([Response(encoded(value))])
            self.assertEqual(check(api, self.store, now=NOW)["status"], "invalid_upstream_data")

    def test_bad_tree_entries(self):
        for changes in ({"mode": "120000"}, {"sha": "bad"}, {"size": True}, {"type": "tree"}):
            events = metadata()
            entry = {"path": LISTINGS_PATH, "type": "blob", "mode": "100644", "size": len(DATA), "sha": git_blob_sha(DATA)}
            entry.update(changes)
            events[1] = Response(encoded({"truncated": False, "tree": [entry]}))
            api, _, _ = client(events)
            self.assertEqual(check(api, self.store, now=NOW)["status"], "invalid_upstream_data")

    def test_credential_redaction_on_transport_error(self):
        token = "synthetic-test-secret-please-redact"
        api, transport, _ = client([URLError(token) for _ in range(3)], token=token)
        output = json.dumps(check(api, self.store, now=NOW))
        self.assertNotIn(token, output)
        self.assertNotIn("Authorization", output)
        self.assertEqual(transport.requests[0].get_header("Authorization"), "Bearer " + token)

    def test_authorization_not_sent_to_raw_host(self):
        api, transport, _ = client(metadata() + [Response(DATA)], token="synthetic-token")
        check(api, self.store, now=NOW)
        self.assertIsNone(transport.requests[-1].get_header("Authorization"))

    def test_redirects_never_forward_credentials(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.invalid"))

    def test_optional_env_token(self):
        with patch.dict(os.environ, {"GH_TOKEN": "synthetic-env-token"}, clear=True):
            api, transport, _ = client(metadata())
            env_api = UpstreamClient.from_environment(open_response=transport)
            env_api.revision()
            self.assertEqual(transport.requests[0].get_header("Authorization"), "Bearer synthetic-env-token")

    def test_cli_offline_fixture_and_status(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["validate", str(FIXTURE)]), 0)
            self.assertEqual(main(["status", "--state-dir", str(self.store.directory)]), 0)
        lines = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(lines[0]["record_count"], 1)
        self.assertIsNone(lines[1]["state"])

    def test_cli_exit_codes(self):
        for status, code in (("unchanged", 0), ("validated_new_snapshot", 0),
                             ("retryable_failure", 2), ("invalid_upstream_data", 3),
                             ("local_state_failure", 4)):
            with patch("internship_matcher.cli.check", return_value={"status": status}), redirect_stdout(io.StringIO()):
                self.assertEqual(main(["check"]), code)

    def test_cli_does_not_print_bad_fixture_contents(self):
        path = self.store.directory / "invalid.json"
        path.write_text('[{"secret":"do-not-echo-this"}]')
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["validate", str(path)]), 3)
        self.assertNotIn("do-not-echo-this", output.getvalue())


    def test_malformed_metadata_json_retries(self):
        api, _, sleeps = client([Response(b"{")] + metadata())
        self.assertEqual(api.revision().commit_sha, COMMIT)
        self.assertEqual(sleeps, [0.5])

    def test_zero_or_duplicate_source_paths_fail(self):
        for entries in ([], [
                {"path": LISTINGS_PATH}, {"path": LISTINGS_PATH}]):
            api, _, _ = client([metadata()[0], Response(encoded({"truncated": False, "tree": entries}))])
            self.assertEqual(check(api, self.store, now=NOW)["code"], "missing_or_duplicate_listings_path")

    def test_read_deadline_prevents_slow_response_loop(self):
        times = iter([0, 16, 20, 36, 40, 56])
        api, _, _ = client([Response(DATA) for _ in range(3)], monotonic=lambda: next(times))
        with self.assertRaisesRegex(RetryableFailure, "response_deadline"):
            api.revision()
        self.assertEqual(api.request_count, 3)

    def test_short_blob_size_mismatch_is_retryable(self):
        api, _, _ = client(metadata() + [Response(DATA[:-1]) for _ in range(3)])
        self.assertEqual(check(api, self.store, now=NOW)["code"], "blob_size_mismatch")

    def test_local_state_manifest_corruption(self):
        (self.store.directory / "state.json").write_text('{"bad":true}')
        with self.assertRaisesRegex(StateError, "invalid_local_state"):
            self.store.load()

    def test_unknown_fields_snapshot_bytes_not_rewritten(self):
        data = encoded([dict(RECORD, extra={"a": [2, "verbatim"]})]) + b"\n\n"
        self.seed(data)
        state = self.store.load()
        self.assertEqual((self.store.directory / state.snapshot_path).read_bytes(), data)

    def test_single_bad_record_rejects_entire_snapshot(self):
        data = encoded([RECORD, dict(RECORD, id="bad")])
        api, _, _ = client(metadata(data) + [Response(data)])
        result = check(api, self.store, now=NOW)
        self.assertEqual(result["status"], "invalid_upstream_data")
        self.assertIsNone(self.store.load())

    def test_all_string_array_fields_reject_non_list(self):
        for field in ("locations", "terms", "degrees"):
            with self.subTest(field=field), self.assertRaises(InvalidData):
                validate_dataset(encoded([dict(RECORD, **{field: None})]), now=NOW)

    def test_fixture_cli_does_not_change_existing_state(self):
        self.seed()
        previous = self.disk_state()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["validate", str(FIXTURE)]), 0)
        self.assertEqual(previous, self.disk_state())

    def test_upstream_symlink_or_oversize_blob_rejected(self):
        for size in (0, 64 * 1024 * 1024 + 1):
            events = metadata()
            events[1] = Response(encoded({"truncated": False, "tree": [{
                "path": LISTINGS_PATH, "type": "blob", "mode": "100644",
                "size": size, "sha": git_blob_sha(DATA)}]}))
            api, _, _ = client(events)
            self.assertEqual(check(api, self.store, now=NOW)["code"], "invalid_blob_metadata")


if __name__ == "__main__":
    unittest.main()
