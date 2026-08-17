# FAILURES.md — Honest Remaining Failure Modes

These are the remaining limitations after the reliability fixes in this version.

## 1. An already accepted DM cannot be recalled

**Condition:** `comment.deleted` arrives after `/v1/dm/send` returned `202`.

**Result:** The job may still be delivered because PseudoGram exposes no DM-cancel
endpoint.

**Mitigation:** Pending/retry jobs are cancelled. Accepted jobs are reconciled,
but cannot be recalled.

## 2. SQLite is still a single-writer database

**Condition:** Extremely high concurrent webhook traffic creates sustained SQLite
write contention.

**Result:** WAL mode, `busy_timeout`, and the webhook processing semaphore reduce
contention, but SQLite is not equivalent to PostgreSQL for multi-instance
horizontal scaling.

**Mitigation:** The deployment is intentionally a single service instance and
webhook events are durably persisted before background processing. For a
multi-instance production system, PostgreSQL would be the preferred database.

## 3. In-flight work can be delayed during process termination

**Condition:** The process terminates while an event-processing task is running.

**Result:** The event remains `processed=0`.

**Mitigation:** The event is already durable in `webhook_events`, and startup
recovery re-enqueues every `processed=0` event. This prevents silent permanent
loss, although the work may be delayed until the next process starts.

## 4. Accepted-DM reconciliation depends on PseudoGram availability

**Condition:** PseudoGram's status endpoint remains unavailable for an extended
period.

**Result:** Accepted jobs remain `queued`/`accepted` until a later successful
status check.

**Mitigation:** Reconciliation does not expire accepted jobs after one hour;
it keeps retrying them, so a temporary outage does not silently convert an
unknown delivery into a false failure.

## 5. Rate limiting intentionally reduces throughput

**Condition:** More than 10 outbound PseudoGram API calls are required in a
60-second period.

**Result:** Jobs remain queued while the rolling-window limiter waits.

**Mitigation:** The limiter persists call timestamps in SQLite, so restarts do
not reset the allowance. This is slower but safer than intentionally exceeding
the mock API's rolling limit.
