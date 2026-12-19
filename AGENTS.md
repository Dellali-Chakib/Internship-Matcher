# Internship-Matcher agent instructions

## Purpose and authorization

PUBLIC Dellali-Chakib/Internship-Matcher, default branch main. Minimize fresh Summer 2027 application preparation latency without exposing candidate facts. Read ../PLAN.md and ../AGENTS.md if available; these instructions are self-contained when launched here.

Current authorization is Phase 8 local coordinated publication implementation. Preserve earlier phases and owner changes. Maintain private PHASE8_PROGRESS.md. Local synthetic Git commits/pushes, README previews and dormant workflow hooks are authorized; actual repository commits/pushes, credentials/secrets/settings, live Gemini, candidate transmission, approval activation, actual PDF uploads/listings, workflow activation, issues and notifications remain forbidden. Reference remains read-only. Stop after Phase 8; Phase 9 needs separate authorization.

## Exact responsibilities and boundaries

Own original-upstream SHA detection, typed listing metadata, broad fresh/role filtering, non-sensitive durable snapshot/outbox, secure candidate-ID dispatch, personalized public README/expiry and generic operational health. Private Internship-Resumes-Private owns resume, preferences/eligibility, JD/matching, Gemini, factual/PDF validation, private artifacts/state/issues. Never run private computation here to save private minutes.

Discovery source is SimplifyJobs/Summer2027-Internships dev .github/scripts/listings.json. ../Summer2027-Internships is read-only reference, not runtime source. Never modify it or recreate company monitoring/discovery. Do not touch ufc-fight-scraper. No frontend/server/Pages/hosting/history product or automatic application bot.

## Public data boundary

Allow public source IDs/company/title/location/terms/status/timestamps/application URLs, normalized ATS, non-sensitive fingerprints/delivery IDs, authenticated private PDF links, minimal wake timing and generic health. Owner GitHub handle is permitted.

Never store/log actual resume/PDF bytes, phone/private email, private eligibility/preferences, private match score/reasons, prompts/raw Gemini output, processing logs, confidential employment/research, private issues/application history or credential values. Includes workflow output, artifacts/caches and dispatch input. Private links cannot contain tokens/signed credentials/contact filenames. Selection/availability reveals activity, explicitly permitted; no extra personal reasons. Construct strict allowlisted public models, not private-object dumps.

## Listener, freshness and deduplication

Future trusted listener uses standard public GitHub-hosted Linux runners at five-minute target cadence. Scheduler may delay/drop/disable; monitor/manual recovery. Resolve original dev to exact commit and path blob SHA; avoid full dataset download when unchanged. Fetch matching pinned bytes on change, validate complete snapshot then compare per-ID relevant metadata. Do not ingest README formatting or invoke Gemini merely on SHA change.

Observed schema: array with id, source, category, company_name, title, active, is_visible, date_posted/date_updated Unix seconds, url/company_url, locations/terms/degrees string arrays and sponsorship. No JD/dedicated citizenship field. Normalize category aliases; unknown sponsorship/degrees is uncertainty. Validate future duplicate IDs/types/schema drift despite audited uniqueness.

Aware UTC, default MAX_JOB_AGE_HOURS=24, fresh iff age >=0 and <24 hours. Startup and recovery have no historical backfill. date_updated or reopen does not refresh original posting. Require active/visible and exact normalized Summer 2027 membership. Broad role hints only, no private citizenship/academic/location filters. Unknown time/season is quarantine/review, never invented. Reconcile entire currently fresh set after missed runs, newest first. Distinguish new/update/closed/reopened/duplicate/failed attempts with stable IDs and relevant fingerprints.

Atomically persist snapshot plus candidate outbox before advancing observed SHA. API dispatch acceptance is not durable intake completion. Keep delivery until private durable combined receipt with recovery-wake deadline, bounded retries/redelivery and idempotency. Every successful check, even unchanged SHA, processes outbox/due private wakes and expiry. Minimal private next_wake_at allows event-triggered retries; no private empty scheduled polling. Private queue is authoritative, no personal reasons in wake/receipt.

Recommend version-controlled JSON, serialized non-cancelling writer, Git base-SHA CAS/reload and no force push. Runner disk/cache is not durable state. No checkpoint/ack advancement on failed commit; no silent lost candidates.

## Dispatch security

Own GITHUB_TOKEN does not implicitly access private repo. Prefer fixed workflow_dispatch/trusted ref via short-lived dedicated App token selected only for private repo with Actions:write; expiring fine-grained selected-repo PAT is fallback only if accepted. Actions:write can expose/control private runs/logs; it is not dispatch-only/per-workflow. Owner must accept residual risk before credential setup. repository_dispatch requires broader Contents:write and is not default. No broad classic repo token.

If insufficiently restricted, use manual private dispatch or approved existing trusted relay, never silently broaden scopes or privately poll. Inputs: bounded stable IDs, original upstream revision, version/correlation/detection time only. No candidate facts or arbitrary workflow/code refs. Private worker must revalidate IDs/current freshness/status against original upstream.

Secret-bearing schedule/manual/dispatch jobs run protected trusted code only. Contribution PR/fork CI unprivileged. Never checkout untrusted code with secrets, interpolate external text into shell, or trust unprivileged artifacts/caches in privileged workflows. Pin actions, explicit minimal job permissions, no Gemini key here.

## README publishing

Company | Role | Location | ATS | Resume | Apply | Age; newest first, stable ID tie-break. Keep Resume immediately beside direct Apply. Recommend only fresh relevant ready rows. Confirm validated private artifact existence/checksum before public link; authenticated GitHub private blob link grants no access and contains no credentials. No private match reasons/scores, issue links or application status.

On each successful upstream check prune expired/closed/hidden rows even unchanged SHA. Upstream request/schema failure preserves last valid README/check timestamp, never publishes empty replacement; next success catches up. Escape Markdown/HTML/URLs safely. Age minutes/hours is static as of rendered UTC last-successful-check. Coalesce health-only timestamp commits (hourly proposed); row/status/age-bucket changes/expiry are material. Do not create meaningless keepalive commits; monitor inactivity/manual re-enable.

Private publisher supplies strict ready manifest; join source metadata, recheck freshness/status and serialize manifest/state/README writes with listener. Never copy private checkout/history/logs. Failed publication commit retries without generation and preserves prior valid output.

## Costs, tests and reporting

No mandatory paid services/larger runners. Verify current public runner/API/budget assumptions before deployment. Keep metadata checks light and caches non-sensitive. No credentials/configuration are set in documentation phase.

Fixtures/mocks/fake clocks cover valid/malformed schema, unchanged SHA, new/old/old-updated/closed/hidden/wrong-season, ambiguous metadata, duplicates/reopen, missed/multiple arrivals, dispatch/commit/crash/CAS/concurrency, durable due wakes, README/link correctness/expiry/outage and leaks in all public outputs. Live integration explicitly controlled/bounded; Gemini never runs here.

Inspect pwd/remotes/branch/status before/after, preserve owner changes. Report verified findings versus assumptions, checks and blockers. No false implementation claims or personal facts. No commit/push without authorization.
