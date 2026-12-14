"""Run an embedded local HTTP server without replacing the process signal handlers."""

import asyncio
from contextlib import contextmanager

import uvicorn

from .statements import StatementError


class LocalServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        yield

    async def wait_until_started(self, task: asyncio.Task[None]) -> None:
        async with asyncio.timeout(5):
            while not self.started:
                if task.done():
                    await task
                    raise StatementError("The local sign-in page could not start.")
                await asyncio.sleep(0.01)
