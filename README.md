# LinkPlease — PseudoGram Keyword DM Automation

FastAPI implementation of the LinkPlease internship assignment. The service receives
PseudoGram comment webhooks, matches case-insensitive keyword rules, and queues a
single DM per `(rule, user_id)`.

## Required API contract

### `POST /rules`

Request:

```json
{
  "keyword": "PRICE",
  "dm_message": "Here's the price list: ..."
}
```

Response `201`:

```json
{
  "rule_id": "1",
  "keyword": "PRICE",
  "dm_message": "Here's the price list: ..."
}
```

Keyword matching is case-insensitive and matches anywhere in the comment text.

### `POST /webhook`

The endpoint verifies the raw-body HMAC signature when `VERIFY_SIGNATURE=true`,
persists the event, deduplicates `event_id`, and returns `200` without waiting for
DM processing.

Example `comment.created`:

```json
{
  "event_id": "evt_01J8ZQ4K2N7RXA",
  "event_type": "comment.created",
  "sent_at": "2026-08-10T09:14:22.481Z",
  "data": {
    "comment_id": "cmt_9f2a7c",
    "post_id": "post_44de1b",
    "text": "PRICE please 🙏",
    "created_at": "2026-08-10T09:14:21.900Z",
    "from": {
      "user_id": "usr_3b91fe",
      "username": "arjun.shoots"
    }
  }
}
```

`comment.deleted` events may contain only `data.comment_id`.

Signature:

```text
X-PseudoGram-Signature: sha256=<hex>
```

The HMAC-SHA256 secret is the PseudoGram API key and the message is the raw
HTTP request body.

### `GET /stats`

```json
{
  "sent": 142,
  "failed": 3,
  "queued": 8,
  "duplicates_blocked": 57
}
```

`sent` counts only DMs confirmed `delivered`; `202 Accepted` is not delivery.

## Reliability design

- `event_id` is the primary key of `webhook_events`.
- `(rule_id, user_id)` is a database `UNIQUE` constraint in `dm_jobs`.
- DM jobs are durable SQLite rows rather than an in-memory queue.
- 500/network failures retry with exponential backoff.
- 429 responses honor `Retry-After`.
- Outbound calls use a persistent SQLite rolling-window limiter: at most 10
  requests in any 60-second window, including after a restart.
- Accepted DMs are reconciled with `GET /v1/dm/{dm_id}` until `delivered` or
  `failed`.
- On startup, any `webhook_events` with `processed=0` are re-enqueued.
- Deleted comments cancel pending/retry jobs; an already accepted DM cannot be
  recalled because PseudoGram exposes no cancel endpoint.

## Run locally

Python 3.11+:

```bash
pip install -r requirements.txt
```

Create `.env` from `.env.example` and set:

```text
PSEUDOGRAM_API_KEY=your_key
VERIFY_SIGNATURE=false
```

Run:

```bash
uvicorn app.main:app --reload --port 8000
```

Run tests:

```bash
python -m pytest tests -v
```

## Deployment on Render

The repository includes `render.yaml`.

1. Push the repository to GitHub.
2. In Render, create a Web Service from this repository.
3. Use the included `render.yaml`, or set:
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Set `PSEUDOGRAM_API_KEY` in Render.
5. Keep `VERIFY_SIGNATURE=true`.
6. The service stores SQLite at `/data/linkplease.db` on the Render persistent
   disk configured by `render.yaml`.

Health check:

```text
GET /health
```

## Testing

The repository contains unit/integration tests for:

- exact `/rules` contract
- webhook matching
- case-insensitive substring matching
- duplicate event IDs
- duplicate `(rule, user)` protection
- concurrent duplicate deliveries
- `comment.deleted`
- HMAC signatures
- retry behavior
- reconciliation
- stats
- 500-event burst handling

`load_test.py` sends assignment-shaped webhook events to a local or deployed URL.

Example:

```bash
python load_test.py --url https://YOUR-SERVICE.onrender.com --events 500
```

The real PseudoGram simulator remains the final end-to-end check.

## Submission

Before submitting, verify the deployed URL is live and run the simulator. Compare
the resulting truth data with `/stats`. Keep `FAILURES.md` honest and record any
remaining limitations.
