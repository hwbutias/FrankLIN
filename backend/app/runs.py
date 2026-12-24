"""Replies in progress. A reply belongs to the server, not to the connection that
asked for it: a phone can lock, lose signal and come back without cutting it off."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator

log = logging.getLogger(__name__)

KEEP_FINISHED = 600  # seconds a finished run can still be replayed to a client that dropped
HEARTBEAT = 15  # seconds; stops proxies closing a quiet stream while a slow model reads


class Run:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.finished = False
        self.task: asyncio.Task | None = None
        self._changed = asyncio.Event()

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def drive(self, source: AsyncIterator[dict]) -> None:
        try:
            async for event in source:
                self.events.append(event)
                self._wake()
        except asyncio.CancelledError:
            self.events.append({"type": "stopped"})
        except Exception:
            log.exception("reply failed")
            self.events.append({"type": "error", "message": "Something went wrong on the server. Its log has the details."})
        finally:
            self.finished = True
            self._wake()

    async def follow(self) -> AsyncIterator[str]:
        """Server-sent events: everything so far, then live until the end."""
        sent = 0
        while True:
            changed = self._changed
            while sent < len(self.events):
                yield f"data: {json.dumps(self.events[sent])}\n\n"
                sent += 1
            if self.finished and sent == len(self.events):
                return
            if changed.is_set():
                continue
            try:
                await asyncio.wait_for(changed.wait(), HEARTBEAT)
            except TimeoutError:
                yield ": waiting\n\n"


class Runs:
    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}

    def get(self, conversation_id: str) -> Run | None:
        return self._runs.get(conversation_id)

    def active(self, conversation_id: str) -> bool:
        run = self._runs.get(conversation_id)
        return run is not None and not run.finished

    def start(self, conversation_id: str, source: AsyncIterator[dict]) -> Run:
        run = self._runs[conversation_id] = Run()
        run.task = asyncio.create_task(run.drive(source))
        loop = asyncio.get_running_loop()
        run.task.add_done_callback(lambda _: loop.call_later(KEEP_FINISHED, self._forget, conversation_id, run))
        return run

    def _forget(self, conversation_id: str, run: Run) -> None:
        if self._runs.get(conversation_id) is run:
            del self._runs[conversation_id]

    async def stop(self, conversation_id: str) -> None:
        """Returns once the partial reply has been saved."""
        run = self._runs.get(conversation_id)
        if run and run.task and not run.finished:
            run.task.cancel()
            await asyncio.wait([run.task])

    async def close(self) -> None:
        for conversation_id in list(self._runs):
            await self.stop(conversation_id)
