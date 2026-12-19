# Internship-Matcher

<!-- INTERNSHIP_TABLE_START -->
## Summer 2027 Internships

Fresh internship opportunities with corresponding private resume links.

Last successful source check: Not yet verified

Last successful publication: Not yet verified

Age as of: Not yet verified | Active opportunities: 0

Status: Source not yet checked

| Company | Role | Location | ATS | Resume | Apply | Age |
| --- | --- | --- | --- | --- | --- | --- |

No currently verified opportunities within the configured freshness window.

Resume links require authorized access to the separate private resume repository.
Posting age uses the source-reported timestamp, which may differ from employer publication time.
Discovery data: [SimplifyJobs](https://github.com/SimplifyJobs/Summer2027-Internships); no affiliation implied.
<!-- INTERNSHIP_TABLE_END -->

Phases 1 and 2 implement a local, read-only listener, whole-snapshot validator,
public-metadata filtering, conservative deduplication and an atomic pending queue
for `SimplifyJobs/Summer2027-Internships`, branch `dev`, file
`.github/scripts/listings.json`. Phase 7 adds locally tested durable Git state, an
ID-only dispatch outbox and dormant workflow preparation. Production scheduling,
remote authentication and hosted execution remain disabled/unverified. Private
qualification processing stays outside this repository. Phase 8 adds local-tested
managed README publication; actual publication and notifications remain disabled. Reading historical feed
records for validation/indexing is not historical application backfill.

Python 3.12+ on Linux; no runtime or test dependencies. Use a checkout directly:

```bash
cd /home/shiro/dev/Internship-Automation/Internship-Matcher
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m internship_matcher validate tests/fixtures/listings-v1.json
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m internship_matcher status
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m internship_matcher check --state-dir .local-state
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m internship_matcher status --state-dir .local-state
```

`check` performs network requests; `validate`, `status`, `candidates`, `reconcile`,
`pending`, `dedup` and `cleanup` are offline. Tests block
socket connections and use fake HTTP responses, clocks and injected filesystem
failures. Tests create/remove temporary directories inside this checkout. No
external API quota is required. To validate another local snapshot, pass its path
to `validate`; it never changes listener state.

`pyproject.toml` declares no runtime dependencies and pins the optional build
backend to setuptools 75.8.0. No installation is necessary or was performed.
The dependency closure for direct checkout/test execution is the Python standard
library; there is no runtime dependency lock to resolve. Pin the Python patch and
OS image in future reproducible runner setup. An optional package build would
need the pinned backend, which is separate from these dependency-free commands.

## Network protocol and request counts

1. GET the original repository's `git/ref/heads/dev`, yielding a commit SHA.
2. GET `git/trees/<commit>?recursive=1`, selecting the exact listings path's blob
   SHA, size and regular-file mode. This is metadata only; never README ingestion
   or an inline Contents API response. Incomplete/truncated trees fail closed.
3. Only when the blob differs from the known-good local snapshot, GET
   `https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/<commit>/.github/scripts/listings.json`.
   Both metadata and raw bytes are pinned to the same immutable commit. A moving
   branch does not affect this check; a later check observes the newer revision.

The unchanged path is **2 metadata requests, 0 dataset downloads**; new/changed
is **2 metadata requests + 1 raw download** without retries. Counts/received body
bytes/elapsed seconds appear in the JSON result. HTTP retries increase counts.
No API ETag optimization is claimed. Two requests per five-minute interval are
roughly 24 requests/hour before retries; other unauthenticated clients may share
an IP quota. Production scheduling is disabled and no workflow is included.

The default dataset cap is 64 MiB/100,000 records, metadata cap 2 MiB; current
approximately 13 MB data does not depend on GitHub inline-content size limits.
Body reads are chunked, bounded and use identity encoding. The bounded body is
then parsed in memory; a streaming JSON parser is not needed at current size.

Verify raw bytes with Git's SHA-1 blob formula:
`SHA1(b"blob " + decimal_byte_length + b"\0" + raw_bytes)`. This differs from both
a raw-file SHA-1 and a SHA-256 file checksum. The HTTP body size must also match
the pinned tree metadata. Raw source bytes are preserved exactly in the snapshot.

GitHub references: [trees](https://docs.github.com/en/rest/git/trees#get-a-tree),
[references](https://docs.github.com/en/rest/git/refs#get-a-reference),
[large Contents responses](https://docs.github.com/en/rest/repos/contents#get-repository-content).

## Schema policy

Schema version/validator version 1 follows the Phase 0 audit. Require the upstream
13 core fields: source, company_name, id, title, active, date_updated, is_visible,
date_posted, url, locations, company_url, terms, sponsorship. Category/degrees are
optional because upstream's required-field declaration omits them; if present,
their types are validated. Unknown fields, unknown category/sponsorship values,
empty optional degree/term/location arrays and raw alias text are preserved.
`normalized_category()` separately maps known short/full categories; an unknown
category returns `None`, not a default software/eligibility classification.

Validate nonempty required names/identity/application URL, canonical UUID identity
uniqueness (including alternate UUID spelling), exact booleans, integer positive
Unix-second timestamps, arrays of strings and absolute HTTP(S) URL syntax with
host/no userinfo/control characters/bad ports. Optional nonempty company URLs
must have the same valid URL syntax. No URL in a listing is contacted in Phase 1.
Category is a nonempty string if provided. No personal preferences are inferred.

Timestamps are checked against aware UTC now with 300 seconds of allowed clock
skew. Booleans/floats/millisecond epochs/negative/zero/unreasonably future values
are rejected. The schema does not apply age/season/status filtering: Phase 2
applies these separately. There is no assumption about date_updated ordering or
true employer publication time. The
validator's Python interface accepts an explicit aware clock/skew for testing;
CLI uses UTC now. Empty root arrays are conservatively invalid to avoid replacing
a known-good snapshot with a suspicious empty feed.

A malformed individual record rejects the **entire snapshot**. No partial ingest,
skipped record, normalized source rewrite or checkpoint advancement occurs.
Duplicate IDs/JSON object keys, invalid UTF-8/JSON, nonfinite JSON literals and
wrong root types are rejected. Diagnostics contain fixed error codes only, never
raw record content, remote response bodies, URLs or credential values.

## Local state, atomicity and recovery

Default ignored directory `.local-state/` contains:

```text
.lock                         # OS process lock; existence is not ownership
state.json                    # atomic current validated snapshot pointer/checkpoint
candidates.json               # separate atomic reconciliation checkpoint/index/queue
snapshots/<git-blob-sha>.json   # immutable validated source bytes
```

State records schema/validator versions, original source identity, last validated
commit/blob, UTC last successful check, relative snapshot location and record
count. If a new commit references the same blob, prior byte validation is reused
and the commit/check time updates without downloading data. `status`/`check`
verify the local referenced snapshot exists and its Git hash matches; corruption
is a local-state failure, not silently treated as unchanged. No individual job is
marked processed and no candidates are dispatched.

Write snapshot first using a same-directory temporary file, flush/fsync,
`os.replace`, and directory fsync. Only then atomically replace `state.json` in the
same manner. A crash before pointer replacement leaves the previous state valid,
possibly with an unreferenced immutable snapshot. Restart ignores orphans and can
reuse them after fetching/verifying input again. Phase 1 `check` alone performs no
cleanup; Phase 2 successful reconciliation or explicit `cleanup` applies the
bounded retention policy below. No automatic old-version fallback is performed. Interrupted temporary files are ignored;
normal exceptions clean up their temporary file. Previously referenced valid
snapshots are never overwritten by a failed fetch/parse/schema/hash check.

A nonblocking Linux `flock` serializes checks in a local directory; conflicting
checks return `state_busy`. The OS releases the lock after process death. Offline
CLI status also takes the lock when the directory exists, so cleanup cannot
remove a snapshot while status verifies it. This is a local filesystem transaction model, not a distributed
Git commit/CAS solution. Filesystem durability assumes fsync/atomic replace work
on the chosen local filesystem. Disk failure after replacement can leave the new
valid pointer visible despite reporting an I/O error; it cannot make remote data
validation optional.

To resume, rerun `check --state-dir <same-directory>`. Missing/corrupt state fails
closed; preserve it for diagnosis, then use a new state directory for an explicit
full revalidation. Do not delete the only known-good snapshot automatically.

The `StateStore` protocol separates persistence from detection. Future ephemeral
GitHub-hosted runs must explicitly restore and durably save the **entire** state
validation checkpoint, candidate checkpoint/index/queue and both referenced
snapshots. The candidate queue now exists locally; a future durable adapter must
acknowledge work only after durable remote persistence. Local files do not imply cross-run durability.
State/cache directories are ignored during this development phase. Nothing is
committed or uploaded automatically.

## Failures, retries and exit codes

One JSON result per operation. Exit 0: `unchanged`, `validated_new_snapshot`,
`state` or `valid_fixture`. Exit 2: `retryable_failure` (also argparse usage errors).
Exit 3: `invalid_upstream_data` (also invalid local fixture). Exit 4:
`local_state_failure`, including lock/corruption/I/O failures.

Default 3 attempts per request (`check --attempts 1` through 5), 15-second socket
and response-read deadline, exponential backoff starting at 0.5 seconds plus
bounded jitter. A blocked read may last up to one socket timeout beyond the
between-read deadline; this is not a strict wall-clock process deadline. Requests
are sequential. The default whole check has at most 9 HTTP attempts (3 endpoints
x 3 attempts), not an unbounded retry of the entire pipeline.

Retry network/timeouts, incomplete responses, checksum/size mismatch, 408/409/404,
403/429 and temporary 5xx. Pinned-revision 404 is bounded; next invocation resolves
the branch again rather than switching revisions mid-download. Malformed JSON
gets bounded re-fetches; structurally invalid schema/metadata is rejected directly.
Permanent HTTP errors such as 401 return a sanitized error code/invalid-data
status; no response body is printed.

Honor Retry-After seconds/HTTP date, then exhausted primary-limit reset time;
secondary 403/429 without guidance defers at least 60 seconds. If provider delay
exceeds local wait budget (5 seconds), return immediately with
`retry_after_seconds` and leave state untouched; caller must not retry before
that delay. Long quota resets never occupy runners with sleeps. No scheduling or
persistent retry queue is implemented in Phase 1. GitHub [retry guidance](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#handle-rate-limit-errors-appropriately).

## Authentication and security

Unauthenticated public reads work; optional existing `GITHUB_TOKEN` or fallback
`GH_TOKEN` environment value is used only for the fixed original GitHub API
origin. No credentials are configured, discovered from credential stores, saved
or logged. Tokens are not sent to the public raw host. Redirects are refused,
preventing header forwarding to other hosts; HTTPS certificate verification stays
enabled. No remote content is executable, no listing URL is fetched, no secrets
are needed by tests, and there are no privileged workflows.

Forward-compatible unknown source fields remain untrusted public-source data;
future publication must still construct an explicit allowlist rather than copying
a full snapshot into README outputs. Source JSON is ingested, never executed.

## Verification and limitations

The offline suite covers all requested Phase 1 cases, including a synthetic 13 MiB
response and injected failures at snapshot/pointer replacement boundaries. Only
the synthetic listing fixture is tracked; actual downloaded public data and test
state are ignored. Python 3.12.3 was used locally. No build/install was required.

A bounded **unauthenticated live integration was executed on 2026-12-09** after
offline tests passed. The original source at commit
`7b53b77c9ea7b9d3c802b0433856ae62b77fb008`, blob
`3d8886a1926cbd5992f0fdc5f222c0bc2ea80735` validated **17,985 records**.
Initial check: **3.817073 s, 3 requests, 13,506,835 response-body bytes** including
metadata. Repeat unchanged: **0.313895 s, 2 requests, 10,302 metadata bytes**, no
listing download. These are single development observations, not production
performance guarantees. Ignored `.local-state-live/integration-report.json`
records the measurements. No authenticated integration was attempted.

Remaining limits: in-memory bounded parsing, Linux local locking, fail-closed
truncated/oversized trees, no conditional ETags, no distributed state adapter or
production scheduling or private matching/processing checkpoint. Phase 2 adds
local filtering/reconciliation below; Phase 3 requires separate authorization.


## Phase 2: offline candidate commands

All commands emit JSON. Retain the Phase 1 commands/exit codes. Successful Phase 2
commands also exit 0; invalid fixtures exit 3; corrupt state/I/O/lock contention
exit 4. Invalid options/clocks/policies use argparse exit 2. No dependencies were
added and the original upstream client/schema/detector/state modules are intact.

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src

# Preview the saved validated snapshot, using its saved reference time.
python3 -m internship_matcher candidates --state-dir .local-state-live \
  --at 2026-12-09T18:10:48.729749+00:00 --limit 5

# Persist queue/index/checkpoint atomically; repeat safely.
python3 -m internship_matcher reconcile --state-dir .local-state-live \
  --at 2026-12-09T18:10:48.729749+00:00

# Preview current-time pending/review work or URL deduplication without writes.
python3 -m internship_matcher pending --state-dir .local-state-live
python3 -m internship_matcher dedup --state-dir .local-state-live

# Preview reconciliation without changing queue/index/checkpoint or deleting files.
python3 -m internship_matcher reconcile --state-dir .local-state-live --dry-run

# Offline fixture analysis; no state directory or network needed.
python3 -m internship_matcher candidates --fixture tests/fixtures/listings-v1.json \
  --at 2025-01-01T00:01:00+00:00 --max-job-age-hours 24 --limit 5

# Optional integrated development check; this one DOES access original upstream.
# Runs local reconciliation after changed OR unchanged success. Never dispatches.
python3 -m internship_matcher check --state-dir .local-state --reconcile

# Explicit bounded retention, under the same local process lock.
python3 -m internship_matcher cleanup --state-dir .local-state-live

python3 -m unittest discover -s tests -v
```

`candidates`, `pending` and `dedup` recompute a read-only current projection from
the saved validated source plus previous candidate index. This prevents stale
pending results after expiry/closure/source changes. A projected new entry is not
persisted until `reconcile`; output explicitly says `dry_run: true` and reports
prospective insertion counts. Use `reconcile` to materialize the queue.
`--limit` bounds each output list only (default 20); counts and persisted queues
remain complete. `--details` includes all listing evaluations, including exclusions
and events. Output is untrusted public-source text in JSON, never executable code.

No timer runs in the background. Reconciliation must run on each future polling
cycle even unchanged SHA: use `check --reconcile`, or a successful `check` followed
by offline `reconcile`. Plain `check` keeps its Phase 1 validation-only behavior.
Offline commands cannot establish live application status; they use the saved
snapshot's flags. Inspect `status` for its last successful source check.

## Phase 2 filtering semantics

Default `MAX_JOB_AGE_HOURS=24`. Fresh iff:

```text
0 <= UTC_reference_time - original_source_date_posted < max_job_age_hours * 3600
```

Age zero is accepted; exactly 24 hours is expired. Future postings never enter a
candidate queue, even within the validator's allowed 300-second clock skew. They
are reevaluated once posting time becomes valid. date_updated and first_seen_at
never substitute for date_posted. UTC-aware `--at` makes fixtures reproducible;
naive clocks are rejected. Omit it for actual UTC now. Local clock correctness is
an operating assumption. These are source-added/reported posting timestamps, not
proof of original employer publication.

Initial reconciliation accepts only currently fresh records. Every invocation
rechecks age, active/visible flags and terms, including unchanged blobs. Reopened
UUIDs use their original posting time; the index retains the earliest observed
posting timestamp if upstream later resets it. Metadata changes alone do not
refresh age. Expired/closed/hidden/removed rows stop being actionable.

Normal `preliminary` candidates are fresh, active, visible and have an exact
case/whitespace-normalized Summer 2027 term, plus public role evidence. Multiple
terms work. All explicitly recognized non-Summer-2027 seasons mean incompatible;
empty/N/A/mixed unknown terms mean uncertainty, not confirmed eligibility.

`--unknown-terms review` (default) keeps fresh otherwise-suitable uncertain-season
rows in `review_candidates`, never in the normal actionable queue;
`--unknown-terms exclude` excludes them with a reason. Missing core `terms` or
`sponsorship` fields still fail Phase 1 schema validation for the entire snapshot.
The pure filter can explain missing metadata, but fixture/ingestion commands do
not bypass schema rules or silently introduce record quarantine.

Title and category evidence are combined conservatively. Known Software and
AI/ML/Data category aliases support preliminary relevance; original source records
are never changed. Software/development/frontend/backend/full-stack/mobile/AI/ML/
data/cloud/platform/DevOps/infrastructure/automation/testing/QA and API/SWE/SDE
patterns can identify relevant titles under any category. Short words use word
boundaries (AI does not match maintenance; ML does not match HTML). An unknown
category is not an exclusion. Category-only positives are preliminary hints, not
skill/qualification verification, so this deliberately admits some false positives.

Narrow explicit nonsoftware titles (e.g. accounting, nursing, retail or recruiting)
are excluded only without conflicting software title/category evidence. Conflicts
and otherwise unclear titles are ambiguous. No upstream default-to-software or
broad IT/support/system-engineering exclusion list is copied.

`--ambiguous-roles review` (default) preserves uncertain roles separately;
`include` permits otherwise-season-confirmed ambiguous roles in the preliminary
queue while retaining uncertainty; `exclude` rejects them explicitly. Additional
literal public role phrases use repeatable `--role-term`, e.g.
`--role-term 'computational optics'`. These are public routing preferences, not a
list of assumed personal skills. Window is configurable with
`--max-job-age-hours` (finite positive value, at most one year).

Eligibility metadata does not reject candidate-specific qualifications here.
Sponsorship Other/unknown, empty/missing optional degrees, missing/blank locations,
advanced-degree requirement/preference ambiguity and authorization restrictions
receive machine-readable uncertainty codes. No citizenship/visa/GPA/academic/
relocation/geographic/technology profile is configured or inferred. Confirmed
required-versus-preferred qualification matching remains private future work.

## Phase 2 identity, fingerprints and duplicate review

Primary identity is the canonical UUID (source UUID text remains in raw snapshot).
Meaningful SHA-256 fingerprints cover public company/title/canonical application
URL, status/visibility, source posting time, normalized category/terms, locations,
degrees and sponsorship. Exclude date_updated-only changes, company-profile URL,
contributor source and unknown additional fields. Aliases and order-only changes
to set-like arrays do not imply new inputs. A material update updates the same
queue identity, never appends a second entry or marks anything processed.

URL canonicalization lowercases scheme/host and removes default ports. Only these
explicit tracking query keys are removed: utm_source, utm_medium, utm_campaign,
utm_term, utm_content, utm_id, gclid, fbclid, msclkid. `ref` is removed only for
recognized Simplify/GHList values, never generically. Preserve unknown query
bytes/order/duplicate keys, requisition parameters, path case/trailing slash and
fragment routes. Original application URLs remain intact in output for future
publishing. No listing URL is fetched, executed, resolved or redirected here.

Same canonical URL flags a potential duplicate group. Suppress an alias only when
there is requisition-like URL evidence (recognized jobId/job_id/gh_jid/
requisitionId/reqId/jid query key, numeric leaf, UUID leaf or R/REQ/JR numeric ID)
AND identical company/title, nonempty identical location sets and term status.
Distinct titles/locations/requisitions are not silently merged. Generic careers
URLs/unknown identity/missing locations remain separate pending entries with
`potential_duplicate` uncertainty. This is conservative metadata evidence, not an
infallible identity oracle; review and private revalidation remain necessary.

Prefer an existing pending UUID as the stable representative; otherwise choose
lexicographic UUID, independent of input order. Alias rows keep `duplicate_of` in
evaluation output and are not separate actionable queue entries. An expired alias
cannot suppress a fresh candidate. Groups contain one ID list, avoiding quadratic
peer-list expansion. IDs, originals and fingerprints are never inferred from
company/title alone.

## Phase 2 state and recovery

`candidates.json` version 1 stores source commit/blob checkpoint, reconciliation
UTC time and policy fingerprint, plus:

- One compact index keyed by UUID: meaningful fingerprint, earliest source posting,
  first_seen_at, last_seen_at, active/visible/present flags. No full source copies.
- `pending_ids`: normal actionable candidates, newest effective source posting first,
  lexicographic UUID ties.
- `review_ids`: separate non-actionable review candidates, same deterministic sort.

Only local `pending` queue status is assigned. Nothing is matched, tailored,
processed, dispatched, notified or applied. Metadata refreshes change existing
identities; lifecycle flags and event codes distinguish newly_observed, unchanged,
updated, closed, hidden, reopened, visible_again, expired, returned, removed,
potential_duplicate and pending_candidate. Removal output is ID-only; old source
text need not be copied into the index.

Under the same flock as Phase 1, read and verify the current immutable snapshot,
validate schema once, read candidate state, compute all changes, and atomically
replace one candidates.json. Queue and reconciliation checkpoint share a single
commit point. A failure before replacement leaves the old candidate file intact;
after replacement the complete new file is recoverable. No checkpoint can advance
separately from its queue. Corrupt candidate state fails closed (exit 4), never
silently resets and requeues everything.

Snapshot validation checkpoint and candidate reconciliation checkpoint are
separate. A crash after Phase 1 saved a new snapshot is recoverable: the next
`reconcile` scans the latest validated source regardless of SHA equality, compares
the old index and persists the missing candidates. No in-memory-only candidate
acknowledgement or per-job file exists. No external exactly-once processing claim
is made. Future dispatch stages still need durable remote outboxes/receipts.

`--dry-run` and read-only projections never replace candidate state or delete
snapshots. Taking a lock may create a missing OS lock file; it does not create or
advance a candidate checkpoint. For truly stateless analysis use `candidates
--fixture`. Use separate state directories for experiments that alter clocks or
policies; historical testing and real-time processing must not overwrite each
other's intended queue state.

Operational growth is bounded: at most 100,000 current source records and up to
100,000 recently removed tombstones in a single index, not one state file per old
internship; removed tombstones expire after seven days and are capped by recency.
Candidate state is capped at 128 MiB. Very long-removed identities lose their
local history; original upstream timestamps still gate freshness, but permanent
processing deduplication belongs in future private durable state. Source timestamps
reset after such history is pruned cannot be disproven by this local index alone.

After a successful candidate commit, cleanup retains the current validated blob,
the candidate-checkpoint blob and one newest additional snapshot. This is at most
three full snapshots, normally two when checkpoints agree. Explicit `cleanup`
also works when reconciliation lags, pinning both checkpoints. No deletion happens
before successful queue persistence or in dry runs. Malformed candidate state
blocks cleanup. A deletion failure is a warning, not rollback of a valid queue.
Plain Phase 1 checks without reconciliation/cleanup may still accumulate snapshots;
use `check --reconcile` or explicit cleanup for bounded ongoing operation. Crash
leftover `.tmp-*` files are ignored, not auto-deleted; repeated forced termination
may require deliberate temporary-file cleanup after stopping all local operations.

Each invocation parses the source once after local hash verification; object caches
are not shared between processes or trusted across file changes. Indexed filtering
and URL grouping are linear in record count, plus deterministic sorting and JSON
I/O. No database server/distributed Actions persistence has been introduced. A
future runner adapter must restore/save validation state, candidate state/index,
and pinned snapshots together and add remote CAS/acknowledgements before dispatch.

## Phase 2 example JSON and count definitions

Example candidate projection from the synthetic fixture (selected fields only):

```json
{
  "id": "12345678-1234-4234-8234-123456789abc",
  "company": "Example Company",
  "role": "Software Engineering Intern",
  "locations": ["Remote"],
  "application_url": "https://example.com/jobs/123",
  "source_posted_at": 1735689600,
  "age_seconds": 60.0,
  "normalized_category": "Software Engineering",
  "classification": "preliminary",
  "actionable": true,
  "reason_codes": ["degrees_unknown", "role_title_evidence", "sponsorship_unknown"]
}
```

`counts.active_records`, `visible_records`, `summer_2027_records` and
`within_freshness_window` are independent overlapping counts, not sequential
funnel stages. `preliminary_candidates + ambiguous_candidates + excluded_candidates`
partitions all inspected records, before alias suppression. `pending_candidates`
and `pending_review` are the corresponding queues after strong alias suppression.
Exclusion and uncertainty reason counts also overlap (a row can be both old and
closed). `potential_duplicate_records` covers all inspected URL-group members,
including excluded rows; it does not mean all those records are merged.
`new_queue_entries` and `retired_queue_entries` compare the combined pending/review
ID sets with the prior candidate checkpoint. Material updates are not insertions.
Read-only projections report what would change if persisted.

## Phase 2 saved-snapshot integration (no network)

Tests passed before this bounded local integration. Reused the Phase 1 snapshot,
with socket connections blocked, at fixed reference time
**2026-12-09T18:10:48.729749+00:00**:

| Independent/source count | Value |
| --- | ---: |
| Inspected | 17,985 |
| Active | 5,060 |
| Visible | 17,985 |
| Summer 2027 | 6,453 |
| Within rolling 24 hours | 69 |

Combined filtering produced **34 preliminary**, **24 review**, and **17,927
excluded** records. No URL duplicate groups or suppressed aliases were found.
Persisted **34 normal pending + 24 review pending** entries. First reconciliation
inserted 58; second inserted **0** and retired 0. Source/index state is approximately
4.62 MB plus the existing 13 MB source snapshot, without a second dataset copy.

First: filtering **1.230104 s**, full reconciliation **2.097069 s**.
Second: filtering **1.101211 s**, full reconciliation **2.089732 s**.
These are development observations, not SLAs; total includes validation/hash/JSON
state persistence and retention checks, while filtering excludes those operations.

Separately, an actual-current-time **dry run** at
**2026-12-09T20:06:51.993821+00:00**, against the same saved source flags, found
**62 fresh, 29 preliminary, 22 review, 17,934 excluded**, no potential duplicates.
Seven prior queue IDs would expire; the fixed-clock persisted queue was unchanged.
This is not a new live upstream status check. No requests/dataset downloads occurred
in Phase 2. Full summaries and up to five newest candidates per class are in ignored
`.local-state-live/phase2-integration-report.json`; no personalized listing table
was added to this README.

Known validation tradeoff: the Phase 1 fail-closed policy is unchanged. One malformed
individual record can temporarily block an entire newer feed, leaving the previous
validated snapshot available. The tool reports the failure; it does not silently
skip records or advance validation/reconciliation checkpoints against partial data.
An operator must wait for correction or explicitly design/test a future quarantine
policy. Source content/URLs remain untrusted; no JD/network/LLM/private-configuration,
resume artifact, notification or application processing occurs in Phase 2.

Recommended next phase: **Phase 3, verified base resume schema and private
configuration**, only with separate authorization and owner-supplied source facts.


## Phase 7: durable listener and private wake-up preparation

The new `operations` package reuses the existing upstream SHA/blob validation and
Phase 2 filtering. `main` remains trusted code; a single future `ops-state` branch
holds checksummed schema-1 `state.json`, compact public source rows, normal/review
candidate queue, recent identity index and dispatch outbox. No whole snapshot is
committed on each poll. A restored runner checks two upstream metadata endpoints;
unchanged blob uses compact committed records. Changed blob requires full pinned
retrieval/integrity/whole-schema validation before advancing state. Malformed
individual records still block ingestion; integrity guarantees are unchanged.

Git storage uses explicit approved object paths and a locked shallow replica,
normal fast-forward push, bounded refetch/reapply on conflicts and transaction IDs
for ambiguous push success. No force push or broad working-tree staging. Local
synthetic remotes require scope markers under `.tmp`; actual repository paths are
rejected. HTTPS is fixed to the expected repository and requires explicit network
configuration. Only public source metadata and technical receipts are allowed.
Public state never contains private profile, qualification, artifact bytes or logs.

The dispatch contract contains version, stable batch ID, source repository,
original upstream repo/branch/commit/blob, durable queue commit, creation time,
technical trigger reason and <=20 unique listing UUIDs, <=4096 bytes. Fixed private
workflow/main; event data cannot choose code/ref/path/command. Dispatch is only a
wake-up: private intake independently validates current original upstream identity,
freshness, status and URL and merges all relevant public normal/review work.

Outbox states distinguish pending, accepted, received, ambiguous, blocked and
expired. Commit queue and delivery intent before transport. HTTP acceptance is
not proof of processing; durable private intake precedes a minimal public receipt
(batch/time/next wake). Claims and due retries produce recovery deadlines. Even
unchanged-SHA runs reconcile expiry and due wake-up delivery; no empty private
polling schedule. A lost dispatch/receipt is safely redelivered by batch identity.
Batches retain still-fresh members independently. At most two batches per run;
six consecutive unacknowledged attempts stop for operator recovery. Newest first,
rolling24 hours, no historical backfill/date_updated reset. Missed or disabled
schedules/transport failure require subsequent polling or manual intervention.

### Local CLI and tests

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 -m internship_matcher ops init --remote .tmp/public-state.git
PYTHONPATH=src python3 -m internship_matcher ops listener --remote .tmp/public-state.git --fixture tests/fixtures/listings-v1.json --at 2026-12-01T12:00:00+00:00
PYTHONPATH=src python3 -m internship_matcher ops prepare --remote .tmp/public-state.git
PYTHONPATH=src python3 -m internship_matcher ops dispatch --remote .tmp/public-state.git --simulate timeout
PYTHONPATH=src python3 -m internship_matcher ops outbox --remote .tmp/public-state.git
PYTHONPATH=src python3 -m internship_matcher ops health --remote .tmp/public-state.git
PYTHONPATH=src python3 -m internship_matcher ops validate --remote .tmp/public-state.git
```

`restore` and `status` inspect the same checksummed state. `receipt --receipt FILE`
applies a local synthetic receipt. `prepare` emits due ID-only payloads; `dispatch`
is simulated, never actual HTTP. Fixture clock is historical testing, not an
application opportunity. Exit0 success,4 blocked/invalid state. Earlier commands
and exit behavior remain intact. No new Python dependency; native Git is required,
OpenSSL only for future optional App signing. Synthetic tests use isolated local
bare remotes, mocked HTTP, fake clocks and no actual credentials.

### Prepared authentication and residual risk

Preferred future credential: dedicated GitHub App installed only on the private
processing repository, Actions write plus implicit Metadata read, no Contents or
Issues permission. Mint short-lived repository-selected installation tokens with
bounded RS256 JWT signing. Event actor must match the explicitly trusted App bot
variable on the private side. No App/token/private key was created here.

Actions write is broader than dispatch-only or one workflow: compromise of a
public workflow/key could misuse private Actions operations/logs. Installation
selection and short expiry reduce scope but do not remove this risk. Explicit
owner risk acceptance is required. Expiring fine-grained selected-repository
Actions-write PAT is an explicit fallback, never a broad classic PAT. The public
`GITHUB_TOKEN` does not automatically access another private repository. Manual
owner wake-up without a public private-access secret remains an alternative.

Future public secrets: `DISPATCH_APP_ID`, `DISPATCH_INSTALLATION_ID`,
`DISPATCH_APP_PRIVATE_KEY`; optional explicit PAT configuration uses
`PRIVATE_DISPATCH_TOKEN`. Own state writer uses its repository `GITHUB_TOKEN` with
Contents write only in the dormant production job. Private receipt writer uses a
separate selected-public-repo Contents-write credential; separate from provider,
private storage and future publication credentials. No actual setup is authorized
by these instructions. See official [workflow dispatch permissions](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event),
[App JWT](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app)
and [installation-token scope](https://docs.github.com/en/rest/apps/apps#create-an-installation-access-token-for-an-app).
`repository_dispatch` requires [Contents write](https://docs.github.com/en/rest/repos/repos#create-a-repository-dispatch-event)
and is not selected.

### Dormant workflow, cost and cloud verification

`.github/workflows/listener.yml` is manual-only JSON-compatible YAML, main only,
non-cancelling concurrency, default Contents read, pinned checkout SHA and no
secret-bearing untrusted PR path. There is no schedule/push trigger. Preparation
requires `PHASE7_SMOKE_ENABLED=true`; production separately requires
`PHASE11_PRODUCTION_ENABLED=true` and checked-in `operations.json` acknowledgements,
all currently false. `scripts/public_listener.py` exits6 with remote calls0 while
gates are false. Actual hosted execution is untested.

Future staggered polling target is `2-57/5 * * * *`, to be added only during
separate activation review. GitHub [scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
can be delayed/dropped/inactive; [concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
is not an unlimited FIFO. Durable queues recover work independently of events.

Public standard hosted compute is free under [documented terms](https://docs.github.com/en/actions/concepts/billing-and-usage);
private included usage/storage is [account/plan-specific](https://docs.github.com/en/billing/reference/product-usage-included).
Verify actual account usage and [hard stop controls](https://docs.github.com/en/billing/how-tos/set-up-budgets)
before activation. Local run/minute/PDF estimates cannot establish account-wide
billing. No paid larger runner or overage fallback exists. Operational retention
is seven days with bounded outbox/current state; removing files does not remove
Git history. Full datasets are not repeatedly stored. Actions caches/artifacts
are optional acceleration, never durable work.

Before any actual deployment: review/commit authorized code separately, verify
repository identities/privacy/permissions, run synthetic hosted preparation,
verify private rootless compiler isolation, perform separately authorized synthetic
remote state/dispatch/receipt tests and accept cross-repository residual risk.
No such test ran in Phase 7. Local smoke listener timing0.088s is not hosted latency.
Targets five-minute polling/under-ten-minute upstream-to-resume are not guarantees;
source posting time is not necessarily original employer publication. Health
reports distinguish upstream check from dispatch and end-to-end processing.

Phase 7 remains the durable ingestion/dispatch foundation. Phase 8 local publication
is described below; Phase 9 issues/notifications remain future work.


## Phase 8 — managed opportunity table (local implementation)

The managed section at the top is the application-preparation interface. It is empty
until approved opportunities exist. Actual remote publication remains disabled and
untested. Fictional examples are kept separately in ignored `.tmp`, not installed as
real openings. Existing documentation outside markers is preserved.

The table uses Company, Role, Location, ATS, Resume, Apply, Age, newest source posting
first with UUID ties. Resume and Apply are adjacent. Links require authorization to
the separate private repository and identify immutable private Git PDF objects;
public viewers gain no access. Discovery remains original SimplifyJobs/dev listings.
Selection and private repository/path metadata are public and may remain in Git history.
No private eligibility, matching, resume text, contact or application history is public.

Public `.publication.json` and README share one atomic `main` commit. `ops-state`
continues holding source/delivery state. Strict versioned public projections contain
only public listing metadata, ATS/private link and technical generation/source IDs.
Current validated source is joined again; arbitrary private fields are rejected.
Retirement uses a newer technical generation without disclosing personal reasons.
Private processing validates eligibility/evidence and actual durable PDF integrity;
this public package has no private candidate-schema dependency.

Exactly one ordered pair of `INTERNSHIP_TABLE_START/END` markers is required. Unsafe
or ambiguous markers stop writes. Display content is escaped, line-normalized and
bounded, including pipes, HTML, Markdown links/images, mentions and bidi controls.
URLs allow HTTP(S), forbid credentials/private literal targets, preserve requisition
parameters and escape Markdown delimiters. Rendering never fetches employer URLs.
It is not DNS validation of a browser destination; JD retrieval has separate protections.

`publication.json` configures target season, rolling max age and age-refresh interval.
Fresh iff `0 <= age < window`; future/exact-boundary postings are excluded. Age is
static at displayed UTC as-of time; default hourly refresh plus immediate material
changes avoids five-minute age-only commits. Every reconcile prunes expiry regardless
of upstream SHA/age bucket. Source failure preserves nonexpired last-known rows and
last-successful timestamp, marks degraded status and still prunes provable expiry.
Missing/malformed source is not closure and cannot promote new opportunities.

The fixed-main Git backend reuses Phase 7 scoped transport, locks and bounded CAS;
changes only README and projection, never broad staging or force push. Concurrent
additions/expiry/manual documentation edits are regenerated against the newest tree.
Repeated equivalent publication makes no README commit. Tombstones last seven days
beyond the freshness window; current rows/state are bounded. File removal does not
remove historical Git objects. No historical table/archive is built.

```bash
PYTHONPATH=src python3 -m internship_matcher publish validate --projection .tmp/projection.json
PYTHONPATH=src python3 -m internship_matcher publish inspect --remote .tmp/public.git
PYTHONPATH=src python3 -m internship_matcher publish preview --remote .tmp/public.git --source-remote .tmp/public.git --projection .tmp/projection.json --at 2026-12-09T20:00:00+00:00 --output .tmp/preview.md
PYTHONPATH=src python3 -m internship_matcher publish reconcile --remote .tmp/public.git --source-remote .tmp/public.git --projection .tmp/projection.json --at 2026-12-09T20:00:00+00:00
PYTHONPATH=src python3 -m internship_matcher publish prune --remote .tmp/public.git --source-remote .tmp/public.git --source-failed --at 2026-12-10T20:00:00+00:00
```

These commands accept marked isolated `.tmp` remotes only, not actual publication
credentials. Establish source ops-state via Phase 7 and a synthetic main README with
markers first. `preview`/`diff`/`--dry-run` do not mutate durable state; output files
must be under ignored `.tmp`. `health` reports aggregate status. Exit0 success,
4 invalid/blocked input. Earlier commands remain compatible. Ordinary tests remain
offline, with real local Git conflict/recovery tests and synthetic data.

Prepared listener hooks remove stale rows even without private work, including on
upstream outage. Workflow definitions remain manual/default-off; no schedule added.
Future private publisher uses a SEPARATE selected-public-repository fine-grained PAT
with Contents write (`PUBLIC_PUBLICATION_TOKEN`), not the dispatch/receipt/provider
credential. App installation token selected only for this public repo is another
reviewable option. Contents write is broader than README-only; file allowlists are
application safeguards, not restricted token scope. Private GITHUB_TOKEN does not
cross repositories. See [GitHub Contents permissions](https://docs.github.com/en/rest/repos/contents#create-or-update-file-contents),
[Git reference updates](https://docs.github.com/en/rest/git/refs#update-a-reference) and
[repository token scope](https://docs.github.com/en/actions/concepts/security/github_token).
No actual credential was created. Remote owner/visibility and private artifact access
must be verified before separately approved activation. No actual links, Gemini,
hosted execution or mobile delivery is claimed tested.

No new dependency/paid service. At an illustrative10 opportunities/day with20 material
updates of~25KB, raw snapshots could add~0.5MB/day before hourly refreshes and Git
compression; actual packed growth/account allowances need measurement. No unlimited
free storage claim. Phase 9 private notification/tracking remains unimplemented.
