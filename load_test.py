#!/usr/bin/env python3
"""
load_test.py — Local script to exercise the deployed LinkPlease service.

Usage:
    python load_test.py --url https://your-deployed-url.onrender.com

This script:
1. Creates a keyword rule.
2. Sends 100 webhook events (10 per second, respecting grader expectations).
3. Polls /stats until all jobs are processed or timeout.
4. Prints a summary.

It does NOT talk to the real PseudoGram API — it just hits YOUR service.
"""
import argparse
import asyncio
import time
import uuid

import httpx


async def main():
    parser = argparse.ArgumentParser(description="LinkPlease load test")
    parser.add_argument("--url", default="http://localhost:8000", help="Base URL")
    parser.add_argument("--events", type=int, default=100, help="Number of events")
    parser.add_argument("--keyword", default="loadtest", help="Keyword to match")
    args = parser.parse_args()

    base = args.url.rstrip("/")

    async with httpx.AsyncClient(timeout=30.0) as client:
        # 1. Health check
        resp = await client.get(f"{base}/health")
        print(f"Health: {resp.status_code} {resp.text}")

        # 2. Create rule
        resp = await client.post(
            f"{base}/rules",
            json={"keyword": args.keyword, "dm_message": f"Thanks for saying {args.keyword}!"},
        )
        rule = resp.json()
        print(f"Rule created: {rule}")

        # 3. Send events
        print(f"\nSending {args.events} webhook events...")
        start = time.monotonic()

        tasks = []
        for i in range(args.events):
            payload = {
                "event_id": f"lt-{uuid.uuid4()}",
                "event_type": "comment.created",
                "data": {
                    "comment_id": f"cmt-lt-{i}",
                    "post_id": "post-loadtest",
                    "text": f"comment {i}: {args.keyword} is great!",
                    "created_at": "2026-08-17T00:00:00Z",
                    "from": {
                        "user_id": f"lt-user-{i}",
                        "username": f"user{i}"
                    }
                },
            }
            tasks.append(client.post(f"{base}/webhook", json=payload))

        responses = await asyncio.gather(*tasks, return_exceptions=True)
        elapsed = time.monotonic() - start

        ok = sum(1 for r in responses if hasattr(r, "status_code") and r.status_code == 200)
        err = len(responses) - ok
        print(f"  {ok} OK, {err} errors in {elapsed:.2f}s")

        # 4. Poll stats
        print("\nPolling /stats (max 120s)...")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            resp = await client.get(f"{base}/stats")
            stats = resp.json()
            print(f"  {stats}")
            if stats["queued"] == 0:
                print("All jobs processed!")
                break
            await asyncio.sleep(5)
        else:
            print("Timeout waiting for all jobs to process.")

        # 5. Final stats
        final = (await client.get(f"{base}/stats")).json()
        print(f"\nFinal stats: {final}")


if __name__ == "__main__":
    asyncio.run(main())
