# Operating the public listener

The [workflow](../.github/workflows/listener.yml) reads the original SimplifyJobs dev branch. A source check resolves the commit and file identity, validates the pinned bytes on change and persists recent public metadata on the separate ops-state branch. The public repository never needs candidate files.

## Inspection

From the root, set `PYTHONPATH=src`. Use `python3 -m internship_matcher check --help` for snapshot options and `python3 -m internship_matcher publish --help` for isolated publication tools. The README table is managed between the two HTML comments. Edit documentation outside them. Missing or duplicate boundaries stop publication.

## Deployment controls

Only reviewed main-branch code should have access to repository secrets. The listener uses the repository workflow token for public state and README writes. The dispatch token is restricted to Actions write on the intended private repository. This permission extends beyond a single workflow. Keep it out of pull requests and untrusted code. No provider credentials belong here.

The listener reserves each delivery before calling the workflow API. It limits dispatch to two attempts per UTC day, including ambiguous requests. Normally one attempt is reserved until 12:00 UTC to spread coverage across the day. The owner has authorized a one-time early release for 2026-12-26; it expires at 2026-12-27 00:00 UTC and does not change either daily cap. Receipts distinguish intake from completion. Larger bursts can outlast the freshness window. Public metadata checks continue independently of private capacity.

## Recovery

Inspect the latest Actions run for the source check, delivery outcome and publication result. On upstream failure, keep nonexpired last-known rows and suppress new deliveries. Age is measured at the displayed snapshot. The check timestamp is coalesced hourly. A stalled workflow cannot update its own status.

Disable the listener in Actions to pause. Cancel active runs separately. Reconcile existing receipts and private work before re-enabling. Never reset the state branch or force-push to clear a failure. After resolving a conflict, run a fresh reconciliation against current source data.
