# Internship Matcher

A Python pipeline that turns a fast-moving internship feed into a short list of applications to review. Each row pairs the employer’s application with the exact one-page résumé prepared for that opening. The applicant reviews the PDF and submits manually.

**Status** · The listener is scheduled every five minutes. GitHub can delay runs. Unchanged snapshots refresh at most hourly. Check the [listener history](https://github.com/Dellali-Chakib/Internship-Matcher/actions/workflows/listener.yml) before relying on older results.

<!-- INTERNSHIP_TABLE_START -->
## Summer 2027 Internships

Newest first · Source age at the time of the last update.

Last successful source check: 2026-12-26 03:55 UTC

Last successful publication: 2026-12-26 04:06 UTC

Age as of: 2026-12-26 04:06 UTC | Active opportunities: 0

Status: Source verified

| Company | Role | Location | ATS | Resume | Apply | Age |
| --- | --- | --- | --- | --- | --- | --- |

No currently verified opportunities within the configured freshness window.

PDF links require access to the private repository. Source posting time may differ from employer publication time.
<!-- INTERNSHIP_TABLE_END -->

The public table lists ready opportunities. The [private dashboard](https://github.com/Dellali-Chakib/Internship-Resumes-Private/blob/main/DASHBOARD.md) also includes pending and review cases. A PDF link appears after private validation and publication. Open **Details** there to track your application in its private issue.

## How it works

```mermaid
flowchart TD
  feed["SimplifyJobs · pinned listings.json"] --> listener
  subgraph Public
    listener["Check revision and filter fresh listings"] --> outbox["Durable queue"]
    board["README dashboard"]
  end
  subgraph Private
    worker["Verify posting and employer description"] --> match["Match requirements to current evidence"]
    profile["Base résumé and preferences"] --> match
    match -->|Confirmed| render["Select supported bullets and render isolated PDF"]
    render --> verify["Verify one page, extracted text and private commit"]
    match -->|Uncertain| review["Private review"]
    verify -->|Allowlisted metadata and PDF link| board
    board -->|Publication confirmed| issue["Private application issue"]
  end
  outbox -->|Listing IDs| worker
  worker -->|Receipt and retry deadline| outbox
```

- **Discovery** · The listener checks a Git blob identifier before downloading a snapshot. A rolling 24-hour window uses the original posting time. Updates and reopenings never reset the clock.
- **Matching** · Required and preferred qualifications are evaluated separately. An optional Gemini adapter interprets normalized employer requirements only. The launch configuration uses local rules. Candidate evidence stays private.
- **Rendering** · A private worker selects verified wording, routes to a Standard or Workday template, and checks the resulting PDF. Passing these checks does not guarantee acceptance by an employer’s ATS.
- **Recovery** · Git-backed queues survive short-lived runners. The publisher updates the table and its state together, retries conflicts against the latest revision, and prunes expired rows even when the feed is unchanged.
- **Notifications** · Private GitHub Issues support review, assignment and manual tracking. GitHub Mobile delivery depends on device and account settings.

## Run the public component

Use Python 3.12 or later and Git. The public package uses the standard library. From the repository root on Linux or macOS, validate a fictional snapshot and run the offline suite.

```bash
export PYTHONPATH=src
python3 -m internship_matcher validate tests/fixtures/listings-v1.json
python3 -m unittest discover -s tests
```

The tests exercise malformed feeds, missed polls, expiry, duplicate dispatch, Markdown injection and competing Git writers using isolated local remotes. A full deployment needs a separate private worker, your own verified profile and scoped credentials. Forking this repository alone does not enable private processing.

## Engineering notes

[Source validation](src/internship_matcher/upstream.py) · [Listener and retries](src/internship_matcher/operations/listener.py) · [Publication contract](src/internship_matcher/publication/contracts.py) · [Operations](docs/operations.md)

Listing data comes from [SimplifyJobs/Summer2027-Internships](https://github.com/SimplifyJobs/Summer2027-Internships/tree/dev). This independent project is unaffiliated with SimplifyJobs or Pitt CSC. Public selections and link paths may remain in Git history after rows expire.
