# Webhook & Event Delivery Service

A reliable delivery service that sits between two of my other projects. When a learner finishes a quiz in **AI Study Hub**, this service accepts the event, stores it exactly once, and delivers it to the **Analytics Dashboard** as a signed webhook, retrying with backoff until it succeeds or gives up.

```mermaid
flowchart LR
    SH["AI Study Hub<br/>(Flask)"] -- "POST /events<br/>X-Ingest-Api-Key" --> API
    subgraph Service["This service"]
        API["FastAPI ingest API"] -- "insert event +<br/>delivery rows" --> DB[("PostgreSQL<br/>events · deliveries · attempts")]
        W["Worker(s)"] -- "claim due delivery<br/>FOR UPDATE SKIP LOCKED" --> DB
    end
    W -- "signed webhook<br/>X-Webhook-Signature" --> AD["Analytics Dashboard<br/>(FastAPI)"]
```

**Stack:** Python 3.14 · FastAPI · SQLAlchemy 2 (async) · asyncpg · PostgreSQL 18 · Alembic · httpx · Docker Compose

---

## Contents
- [Why this exists](#why-this-exists)
- [Features](#features)
- [How it works](#how-it-works)
- [API reference](#api-reference)
- [Verifying webhooks (for receivers)](#verifying-webhooks-for-receivers)
- [Running locally](#running-locally)
- [Testing](#testing)
- [Load test results](#load-test-results)
- [Project structure](#project-structure)
- [Design decisions & trade-offs](#design-decisions--trade-offs)
- [Known limitations & next steps](#known-limitations--next-steps)

---

## Why this exists

Calling the dashboard directly from Study Hub would couple the two apps: if the dashboard is slow or down, quiz submissions would be slow or lose data. This service separates the two concerns:

- **Study Hub** only has to hand the event off once. It gets a fast `201` and carries on.
- **This service** takes responsibility for getting the event to every subscribed endpoint, survives receiver outages, and records every attempt.
- **The dashboard** receives authenticated, deduplicated events and computes its own statistics.

## Features

| Area | What it does |
|---|---|
| **Validated ingestion** | Pydantic schema; bad payloads get `422` and never reach the database |
| **Idempotency** | `event_id` is the primary key; `INSERT … ON CONFLICT DO NOTHING` makes re-sends safe (`200` for an identical duplicate, `409` if the same id arrives with different data) |
| **Fan-out** | One delivery row per active endpoint, created in the same transaction as the event |
| **Background worker** | Postgres used as the queue: `SELECT … FOR UPDATE SKIP LOCKED`, so several workers can run in parallel without double-sending |
| **Retries** | Retries timeouts, connection errors, `408`, `429` and `5xx`; other `4xx` fail immediately. Exponential backoff with **full jitter**, capped at 1 h, up to 11 attempts, then `failed` (dead letter) |
| **Audit trail** | Every attempt stored with status code, error and duration |
| **Manual replay** | Admin route that puts a `failed` delivery back in the queue with a fresh attempt budget |
| **Security** | Separate ingest key and admin token (least privilege, constant-time comparison); outgoing webhooks signed with **HMAC-SHA256** over `timestamp.body`, with a 5-minute replay window on the receiver |
| **Observability** | One structured `key=value` log line per attempt and a `/metrics` route (status counts, queue depth, oldest-waiting age, average latency) |

## How it works

### 1. Ingestion (`POST /events`)
1. The API key is checked and the body is validated against `QuizCompletedEventSchema`.
2. `INSERT … ON CONFLICT (event_id) DO NOTHING RETURNING event_id`:
   - **inserted** → create one `deliveries` row per active endpoint, commit, `201`
   - **already there, same data** → `200 "Event already received"`, so producers can safely retry
   - **already there, different data** → `409`
3. The event and its deliveries are committed **together**. A crash can never leave an event that has no deliveries.

### 2. Delivery lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending: event ingested
    pending --> succeeded: 2xx
    pending --> pending: retryable error<br/>(timeout, refused, 408, 429, 5xx)<br/>next_attempt_at = now + backoff
    pending --> failed: non-retryable 4xx<br/>or 11 attempts used
    failed --> pending: POST /deliveries/{id}/replay
    succeeded --> [*]
```

The worker (`worker.py`) loops:
1. Claims the oldest **due** delivery (`status = 'pending'`, `next_attempt_at <= now()`, endpoint active) with `FOR UPDATE SKIP LOCKED`.
2. Builds the JSON body, signs it, and POSTs it with a 5 s timeout.
3. In **one commit**, it records a `delivery_attempts` row and updates the delivery (`succeeded` / `pending` with a new `next_attempt_at` / `failed`).
4. Logs one line, for example:
   ```
   delivery_attempt event_id=4 delivery_id=125 endpoint_id=1 attempt=1 status_code=200 error=None duration_ms=38 outcome=succeeded
   ```

**Backoff with full jitter:** `delay = random(0, min(5 · 2^(attempt−1), 3600))` seconds. The randomness keeps a burst of failures (for example, after a receiver outage) from retrying at the same instant and knocking the receiver over again.

### 3. Data model

```mermaid
erDiagram
    quiz_completed_events ||--o{ deliveries : "fans out to"
    endpoints ||--o{ deliveries : receives
    deliveries ||--o{ delivery_attempts : "is tried by"

    quiz_completed_events {
        int event_id PK "producer-chosen, idempotency key"
        string event_type
        int user_id
        int quiz_id "nullable (general quizzes)"
        int attempt_number
        int attempt_id
        float score
        timestamptz completed_at
    }
    endpoints {
        int id PK
        string url
        bool is_active
        string secret "per-endpoint HMAC key"
    }
    deliveries {
        int id PK
        int event_id FK
        int endpoint_id FK
        string status "pending | succeeded | failed"
        int attempt_count "reset on replay"
        timestamptz next_attempt_at
        timestamptz delivered_at
    }
    delivery_attempts {
        int id PK
        int delivery_id FK
        int attempt_number
        int status_code "null = no response"
        string report "error, null on success"
        int duration_ms
        timestamptz attempted_at
    }
```

`(event_id, endpoint_id)` is unique, so an event is never queued twice for the same endpoint.

## API reference

| Method & path | Auth header | Purpose | Responses |
|---|---|---|---|
| `POST /events` | `X-Ingest-Api-Key` | Submit a `quiz_completed` event | `201` stored · `200` duplicate · `409` id reused with different data · `401` · `422` |
| `POST /deliveries/{id}/deliver` | `X-Admin-Token` | Attempt one delivery now (debugging) | `200` with new status · `404` · `401` |
| `POST /deliveries/{id}/replay` | `X-Admin-Token` | Re-queue a `failed` delivery, resetting its attempt budget | `200` · `409` not failed · `404` · `401` |
| `GET /metrics` | `X-Admin-Token` | Health snapshot of the queue | `200` · `401` |

**Event body**
```json
{
  "event_id": 4,
  "event_type": "quiz_completed",
  "user_id": 4,
  "quiz_id": null,
  "attempt_number": 1,
  "attempt_id": 4,
  "score": 85.5,
  "completed_at": "2026-12-21T23:38:18Z"
}
```
`completed_at` must include a timezone. `quiz_id` is optional (Study Hub's general quizzes don't have one). Study Hub uses the quiz attempt id as `event_id`, because one attempt can only be completed once.

**Metrics example**
```json
{
  "deliveries": {"succeeded": 2037, "pending": 1, "failed": 14},
  "queue_depth": 0,
  "oldest_pending_age_seconds": null,
  "avg_duration_ms_last_hour": 31.4
}
```
`queue_depth` counts only deliveries that are due now and belong to active endpoints. If `oldest_pending_age_seconds` keeps growing, the workers aren't keeping up.

## Verifying webhooks (for receivers)

Every delivery is a `POST` with these headers:

```
Content-Type: application/json
X-Webhook-Timestamp: 1766360298
X-Webhook-Signature: sha256=<hex>
```

where `<hex> = HMAC_SHA256(endpoint.secret, f"{timestamp}.".encode() + raw_body)`.

A receiver should:
1. Read the **raw** body bytes (before JSON parsing, since re-serializing changes the bytes).
2. Reject requests whose timestamp is more than 300 s from now (replay protection).
3. Recompute the signature and compare it with `hmac.compare_digest` (constant time).
4. Deduplicate on `event_id`, because delivery is **at least once**.

[`receiver.py`](receiver.py) is a minimal reference implementation. The Analytics Dashboard's `POST /webhooks/study-events` does the same and stores events with `ON CONFLICT DO NOTHING`.

## Running locally

**Prerequisites:** Python 3.14, [uv](https://docs.astral.sh/uv/), and Docker.

```bash
# 1. Start Postgres
docker compose -f docker/compose.yaml up -d

# 2. Install dependencies
uv sync

# 3. Configure: copy the example and fill in your own values
cp .env.example .env

# 4. Create the tables
uv run alembic upgrade head

# 5. Run the API, a worker, and the test receiver (separate terminals)
uv run uvicorn app:app --port 8001
uv run python worker.py
uv run uvicorn receiver:app --port 9000
```

**Register an endpoint.** There's no endpoint API yet, so insert it directly:
```sql
INSERT INTO endpoints (url) VALUES ('http://127.0.0.1:9000/webhooks/study-events')
RETURNING id, secret;
```
Put the returned `secret` in `.env` as `WEBHOOK_SECRET` so `receiver.py` can verify signatures, then restart the receiver.

**Send an event:**
```bash
curl -X POST http://127.0.0.1:8001/events \
  -H "Content-Type: application/json" \
  -H "X-Ingest-Api-Key: $INGEST_API_KEY" \
  -d '{"event_id": 1, "event_type": "quiz_completed", "user_id": 1, "attempt_number": 1,
       "attempt_id": 1, "score": 90, "completed_at": "2026-12-21T15:00:00Z"}'
```
The worker log should show `outcome=succeeded`, and the receiver prints the event.

`receiver.py` also takes `?mode=fail` (always returns `500`) and `?mode=slow` (sleeps 10 s, longer than the 5 s timeout), so you can watch retries and backoff happen.

> **Windows tip:** use `127.0.0.1` rather than `localhost` in URLs. On Windows, `localhost` tries IPv6 first and adds about 2 s to every new connection, which I measured while building this.

## Testing

```bash
uv run python -m unittest discover -s tests
```

The suite needs the Postgres container running. Database tests run inside a transaction that is rolled back, so they leave no data behind. Outgoing HTTP is replaced with `httpx.MockTransport`, so no real receiver is needed.

| File | Covers |
|---|---|
| `test_ingestion.py` | Validation, idempotent insert / duplicate / conflict, API-key enforcement |
| `test_delivery.py` | Success, non-retryable `400` → failed, `500` → pending with a jittered retry time, attempt rows |
| `test_retry_policy.py` | Which status codes are retryable; backoff stays within its jitter window and cap |

## Load test results

[`load_test.py`](load_test.py) sends 1,000 events (ids starting at 1,000,000, so they can't collide with real ones), then polls `/metrics` until the queue is empty. These were measured locally on Windows, against `receiver.py`:

| Setup | Ingest | Delivery drain rate | All delivered after | Double deliveries |
|---|---|---|---|---|
| 1 worker | 93 events/s* | ~33 /s | 31.0 s | 0 |
| 2 workers | 93 events/s* | ~67 /s | 17.9 s | 0 |

\* The load test sends one request at a time, so this is a limit of the client, not of the API.

What I learned from it:
- **Workers scale roughly linearly**, and `SKIP LOCKED` held up: 2,010 deliveries, 2,010 attempts, none sent twice.
- The HTTP call takes about 15 ms, but a full delivery takes about 30 ms. **About half of each delivery is overhead** (roughly six database round trips, plus a new HTTP client for every delivery), which is the first thing I'd optimize.
- With 2 workers, the bottleneck **moved** from delivery to the sending client.
- `oldest_pending_age_seconds` climbed steadily with 1 worker and stayed almost flat with 2. That's the metric to alert on.

## Project structure

```
app.py               FastAPI app: ingestion, admin routes, /metrics, auth dependencies
delivery.py          deliver(): sign → POST → record attempt → update state; retry policy & backoff
worker.py            Polling loop that claims due deliveries with SKIP LOCKED
receiver.py          Reference webhook receiver with signature verification (and fail/slow modes)
load_test.py         1,000-event load test that watches /metrics
models/
  models.py          SQLAlchemy models (events, endpoints, deliveries, attempts)
  schemas.py         Pydantic schema for incoming events
  db.py              Async engine and session factory
migrations/          Alembic migrations
tests/               unittest suite
docker/compose.yaml  Local PostgreSQL
.env.example         Required configuration (copy to .env)
```

## Design decisions & trade-offs

- **Postgres as the queue instead of Redis, RabbitMQ or Kafka.** The event, its deliveries and the queue live in one database, so ingestion is a single atomic transaction and there's no second system to run. `SKIP LOCKED` gives safe concurrent workers. The trade-off is that throughput is bounded by the database. That's fine at this scale, and the load test shows where the limits are.
- **At-least-once, not exactly-once.** If a receiver processes an event but its response is lost (for example, a timeout), the worker retries. Exactly-once delivery over a network isn't achievable. Instead, every hop deduplicates on `event_id`, which makes the end result effectively exactly-once.
- **The producer chooses `event_id`.** A server-generated id would make retries from Study Hub create duplicates. A stable, producer-chosen id (the quiz attempt id) makes resends safe at every hop.
- **Commit first, then send.** Study Hub commits the quiz before calling this service. Sending first could create "ghost" events for quizzes that were never saved.
- **Classify failures before retrying.** `401` or `422` won't fix themselves, so they fail immediately. Timeouts, `429` and `5xx` are worth retrying.
- **A per-endpoint secret and two separate API keys.** If one key leaks, the damage is limited to what that key can do.
- **`attempt_count` vs. `attempt_number`:** `attempt_count` is the retry budget for the current run and is reset on replay. `attempt_number` in `delivery_attempts` is the lifetime count, kept for the audit trail.

## Known limitations & next steps

- **Endpoint management:** endpoints are added with SQL. A small admin CRUD API would be the next step.
- **Deactivated endpoints:** their pending deliveries stay `pending` indefinitely. They're excluded from `queue_depth`, but they should be expired or cancelled.
- **Per-delivery overhead:** reuse one `httpx.AsyncClient` across deliveries, and cut down the database round trips.
- **Producer-side durability:** if Study Hub can't reach this service, the event is logged and dropped. A **transactional outbox** in Study Hub would close that gap.
- **Secrets at rest:** endpoint secrets are stored in plain text. Encrypting them, and supporting secret rotation, is the next step.
- **Metrics format:** `/metrics` returns JSON. Exposing Prometheus format would allow dashboards and alerts.

---

### Related projects
- **AI Study Hub:** the producer (Flask). It sends a `quiz_completed` event after a quiz attempt is committed.
- **Analytics Dashboard:** the consumer (FastAPI). It verifies signatures, stores quiz events idempotently, and serves `GET /analytics/quizzes` (average score per quiz, and per-user progress).
