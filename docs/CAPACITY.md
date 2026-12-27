# Dispatch capacity

The active `operations.json` retains two dispatches per UTC day. The optional
`capacity-optimized.json` admits up to four, reserving 15 standard Linux minutes
for each dispatch against an 1,800 minute UTC-month project envelope. The private
worker has a matching optional policy. Existing daily dispatch counters are
preserved; the monthly ledger seeds from the current day's counter on upgrade.

The upgraded policy runs only when both Actions variables
`CAPACITY_UPGRADE_ENABLED=true` and `ACCOUNT_SPENDING_STOP_CONFIRMED=true` are set.
Confirm GitHub's account-level zero-additional-spend stop first. Activate at a
UTC month boundary unless earlier project usage is known, because older daily
counters did not retain the whole month's history. Configure both repositories
together. GitHub's account billing dashboard remains the source of truth for
shared usage and storage.
The private worker pins a reviewed public source revision. Update its
`PHASE7_PUBLIC_CODE_REVISION` Actions variable to the reviewed public commit
with the monthly state validator before activating the upgrade.
