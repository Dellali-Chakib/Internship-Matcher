"""Bounded read-only GitHub client, pinned raw download and Git object integrity."""

import hashlib
import http.client
import os
import random
import re
import socket
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .errors import InvalidData, RetryableFailure
from .schemas import MAX_DATASET_BYTES, decode_json

REPOSITORY = "SimplifyJobs/Summer2027-Internships"
BRANCH = "dev"
LISTINGS_PATH = ".github/scripts/listings.json"
API_ROOT = f"https://api.github.com/repos/{REPOSITORY}"
SHA = re.compile(r"[0-9a-f]{40}\Z")
METADATA_BYTES = 2 * 1024 * 1024


def valid_sha(value) -> bool:
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def git_blob_sha(data: bytes) -> str:
    # Git SHA-1 hashes the object header plus raw bytes, NOT raw-file SHA-256.
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Fixed official origins; never forward Authorization elsewhere.


@dataclass(frozen=True)
class Revision:
    commit_sha: str
    blob_sha: str
    size_bytes: int


class UpstreamClient:
    def __init__(self, *, token: str | None = None, attempts: int = 3,
                 timeout_seconds: float = 15, max_wait_seconds: float = 5,
                 open_response=None, sleep=time.sleep, clock=time.time,
                 monotonic=time.monotonic, jitter=random.random):
        if not 1 <= attempts <= 5 or not 0 < timeout_seconds <= 60 or not 0 <= max_wait_seconds <= 10:
            raise ValueError("invalid network limits")
        self._token = token
        self.attempts = attempts
        self.timeout = timeout_seconds
        self.max_wait = max_wait_seconds
        self._open = open_response or build_opener(NoRedirect).open
        self._sleep, self._clock = sleep, clock
        self._monotonic, self._jitter = monotonic, jitter
        self.request_count = 0
        self.download_bytes = 0

    @classmethod
    def from_environment(cls, **kwargs):
        # Only these explicit optional env vars; no credential discovery or setup.
        return cls(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"), **kwargs)

    def _delay(self, headers, status: int) -> float | None:
        headers = {k.lower(): v for k, v in headers.items()}
        value = headers.get("retry-after")
        if value is not None:
            try:
                seconds = float(value)
                if not 0 <= seconds < float("inf"):
                    raise ValueError
                return seconds
            except ValueError:
                try:
                    return max(0, parsedate_to_datetime(value).timestamp() - self._clock())
                except (ValueError, TypeError, OverflowError):
                    return 60 if status in {403, 429} else None
        if headers.get("x-ratelimit-remaining") == "0":
            try:
                seconds = float(headers["x-ratelimit-reset"]) - self._clock()
                return max(1, seconds) if abs(seconds) < float("inf") else 60
            except (KeyError, ValueError):
                return 60
        return 60 if status in {403, 429} else None

    def _get(self, url: str, *, limit: int, transform):
        for attempt in range(self.attempts):
            headers = {"User-Agent": "Internship-Matcher/0.1", "Accept-Encoding": "identity"}
            if url.startswith(API_ROOT + "/"):
                headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
                if self._token:
                    headers["Authorization"] = "Bearer " + self._token
            error = None
            try:
                self.request_count += 1
                deadline = self._monotonic() + self.timeout
                with self._open(Request(url, headers=headers), timeout=self.timeout) as response:
                    status = response.status
                    if status != 200:
                        raise HTTPError(url, status, "response status", response.headers, None)
                    if response.headers.get("Content-Encoding", "identity") not in {"identity", ""}:
                        raise RetryableFailure("unexpected_content_encoding")
                    length = response.headers.get("Content-Length")
                    if length is not None:
                        try:
                            length = int(length)
                        except ValueError:
                            raise RetryableFailure("invalid_content_length") from None
                        if length < 0 or length > limit:
                            raise InvalidData("response_size_limit")
                    chunks, total = [], 0
                    while True:
                        if self._monotonic() > deadline:
                            raise RetryableFailure("response_deadline")
                        part = response.read(min(64 * 1024, limit + 1 - total))
                        if not part:
                            break
                        total += len(part)
                        self.download_bytes += len(part)
                        if total > limit:
                            raise InvalidData("response_size_limit")
                        chunks.append(part)
                    if length is not None and total != length:
                        raise RetryableFailure("incomplete_response")
                    return transform(b"".join(chunks))
            except HTTPError as exc:
                delay = self._delay(exc.headers or {}, exc.code)
                exc.close()
                # Do not include exception text, body, URL or request headers.
                if exc.code in {403, 429, 408, 409, 404} or 500 <= exc.code < 600:
                    error = RetryableFailure("upstream_http_" + str(exc.code), delay)
                else:
                    raise InvalidData("upstream_http_" + str(exc.code)) from None
            except (URLError, TimeoutError, socket.timeout, http.client.HTTPException, OSError, ValueError):
                error = RetryableFailure("network_or_transport_failure")
            except (RetryableFailure, InvalidData) as exc:
                error = exc
                # Retry corrupt JSON, including metadata; schema errors are outside this loop.
                if isinstance(exc, InvalidData) and exc.code != "malformed_json":
                    raise
            if attempt + 1 == self.attempts:
                raise error from None
            delay = error.retry_after_seconds
            if delay is None:
                delay = 0.5 * 2 ** attempt + self._jitter() * 0.25
            if delay > self.max_wait:
                raise error from None  # Defer to caller; never retry before server's deadline.
            self._sleep(delay)
        raise AssertionError("unreachable")

    def revision(self) -> Revision:
        ref = self._get(API_ROOT + "/git/ref/heads/" + BRANCH,
                        limit=METADATA_BYTES, transform=decode_json)
        if not isinstance(ref, dict) or ref.get("ref") != "refs/heads/dev":
            raise InvalidData("invalid_branch_metadata")
        obj = ref.get("object")
        if not isinstance(obj, dict) or obj.get("type") != "commit" or not valid_sha(obj.get("sha")):
            raise InvalidData("invalid_branch_metadata")
        commit = obj["sha"]
        tree = self._get(API_ROOT + f"/git/trees/{commit}?recursive=1",
                         limit=METADATA_BYTES, transform=decode_json)
        if (not isinstance(tree, dict) or tree.get("truncated") is not False
                or not isinstance(tree.get("tree"), list)):
            raise InvalidData("invalid_or_truncated_tree")
        entries = [entry for entry in tree["tree"]
                   if isinstance(entry, dict) and entry.get("path") == LISTINGS_PATH]
        if len(entries) != 1:
            raise InvalidData("missing_or_duplicate_listings_path")
        entry = entries[0]
        if (entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}
                or not valid_sha(entry.get("sha")) or type(entry.get("size")) is not int
                or not 0 < entry["size"] <= MAX_DATASET_BYTES):
            raise InvalidData("invalid_blob_metadata")
        return Revision(commit, entry["sha"], entry["size"])

    def fetch(self, revision: Revision) -> bytes:
        if not valid_sha(revision.commit_sha) or not valid_sha(revision.blob_sha):
            raise InvalidData("invalid_revision")
        def verified(data):
            if len(data) != revision.size_bytes:
                raise RetryableFailure("blob_size_mismatch")
            if git_blob_sha(data) != revision.blob_sha:
                raise RetryableFailure("git_blob_checksum_mismatch")
            decode_json(data)  # Retry syntactically corrupt transfers, bounded.
            return data
        url = f"https://raw.githubusercontent.com/{REPOSITORY}/{revision.commit_sha}/{LISTINGS_PATH}"
        return self._get(url, limit=MAX_DATASET_BYTES, transform=verified)
