# Dispatch capacity

`operations.json` is the public production policy. Dispatch is driven by fresh
source work and durable retry deadlines. The account owner verified an account
level $0 additional Actions spending budget; GitHub blocks paid overage. Public
standard runners are eligible for free use, subject to GitHub's rules.

The listener records a conservative 15-minute reservation for each private
workflow request. This counter is telemetry, not actual billing or an account
wide balance. The public listener does not impose a development-era daily run
or project-month cap. The private worker stops at its bounded job runtime and
uses its own durable counters. An absent private run cannot confirm intake; the
public outbox retains the work for bounded redelivery.

The private workflow checks out a fixed, reviewed public source commit. Update
that immutable dependency pin only when deploying a reviewed public library
change. `PHASE11_PRODUCTION_ENABLED` remains the emergency pause switch.
