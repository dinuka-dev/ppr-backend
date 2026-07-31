"""One process-wide concurrency boundary for property-requirement scoring."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


SCORING_CONCURRENCY = 5


class ScoringConcurrencyLimiter:
    """Share one pair-scoring limit across workflows in the backend loop.

    The backend runs its recurring jobs on one asyncio event loop. Keeping one
    semaphore for that loop means requirement-first and property-first work
    draw from the same allowance. Once an isolated test loop closes, the
    limiter can initialize a fresh semaphore for the next loop.
    """

    def __init__(self, limit: int) -> None:
        if limit < 1:
            raise ValueError("Scoring concurrency must be at least 1")

        self.limit = limit
        self._event_loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None

    def _semaphore_for_current_loop(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._event_loop is not loop:
            if (
                self._event_loop is not None
                and not self._event_loop.is_closed()
            ):
                raise RuntimeError(
                    "A scoring concurrency limiter cannot span active event loops"
                )
            self._event_loop = loop
            self._semaphore = asyncio.Semaphore(self.limit)

        if self._semaphore is None:
            raise RuntimeError("Scoring concurrency limiter is not initialized")
        return self._semaphore

    @asynccontextmanager
    async def scoring_slot(self) -> AsyncIterator[None]:
        """Wait for and temporarily hold one shared pair-scoring slot."""

        async with self._semaphore_for_current_loop():
            yield


PROCESS_SCORING_LIMITER = ScoringConcurrencyLimiter(SCORING_CONCURRENCY)
