"""
Persistent rolling-window rate limiter for PseudoGram.

PseudoGram allows 10 requests in any rolling 60-second window.
The limiter stores call timestamps in SQLite, so a process restart cannot
reset the allowance and accidentally burst past the limit.
"""
import asyncio
import logging
import time

from app.config import settings
from app.database import db_context

logger = logging.getLogger(__name__)


class RollingWindowLimiter:
    def __init__(self, capacity: int, window: float):
        self.capacity = capacity
        self.window = window
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.time()
                cutoff = now - self.window

                async with db_context() as db:
                    await db.execute(
                        "DELETE FROM api_rate_limit_calls WHERE called_at <= ?",
                        (cutoff,),
                    )
                    async with db.execute(
                        "SELECT COUNT(*) AS cnt, MIN(called_at) AS oldest "
                        "FROM api_rate_limit_calls"
                    ) as cur:
                        row = await cur.fetchone()

                    count = row["cnt"]
                    oldest = row["oldest"]

                    if count < self.capacity:
                        await db.execute(
                            "INSERT INTO api_rate_limit_calls(called_at) VALUES (?)",
                            (now,),
                        )
                        await db.commit()
                        return

                    await db.commit()

                wait = max(0.05, (oldest + self.window) - time.time())

            logger.debug("Rate limiter: waiting %.2fs", wait)
            await asyncio.sleep(wait)


_bucket: RollingWindowLimiter | None = None
_bucket_loop = None


def get_bucket() -> RollingWindowLimiter:
    global _bucket, _bucket_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if _bucket is None or _bucket_loop is not loop:
        _bucket = RollingWindowLimiter(
            capacity=settings.rate_limit_requests,
            window=float(settings.rate_limit_window),
        )
        _bucket_loop = loop

    return _bucket
