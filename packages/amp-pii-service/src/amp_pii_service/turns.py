"""Turns at the CPU for the sessions' work, so that nobody's large request holds up the others.

Scanning a text for personal data and replacing it is Python: it takes the CPU for itself,
minutes for a very large request. So it is done outside the event loop, by one thread at a time
and a slice at a time: after a slice, the session that has waited longest has its turn. A call
then waits for one slice of each other session that has work, however large that is.
"""

import asyncio
import time
from collections import deque
from collections.abc import Generator

from starlette.concurrency import run_in_threadpool

#: Work that can be put aside at every ``yield``, and what it comes to.
type Steps[T] = Generator[None, None, T]
#: After this time a slice ends with the step it is at. The longest steps, the parts of a long
#: text that the detector scans, take about 0.1 s, and up to 0.7 s if they are all punctuation.
SLICE_SECONDS = 0.05


def finish[T](steps: Steps[T]) -> T:
    """What ``steps`` come to, without putting them aside."""
    while True:
        try:
            next(steps)
        except StopIteration as end:
            return end.value


class Turns:
    """Runs the sessions' :data:`Steps`, for one event loop. The work of one session is done
    in the order in which it came, so that only one piece per session is half done."""

    def __init__(self) -> None:
        self._taken = False
        #: Who waits, by session. The first session is next.
        self._waiting: dict[str, deque[asyncio.Future[None]]] = {}

    async def run[T](self, session: str, steps: Steps[T]) -> T:
        """What ``steps`` come to, run in slices when it is ``session``'s turn."""
        result: list[T] = []

        def run_slice() -> bool:
            """Whether that was all."""
            end = time.monotonic() + SLICE_SECONDS
            while time.monotonic() < end:
                try:
                    next(steps)
                except StopIteration as stop:
                    result.append(stop.value)
                    return True
            return False

        if self._taken:
            await self._turn(session)
        self._taken = True
        while True:
            try:
                done = await run_in_threadpool(run_slice)
            except BaseException:
                self._pass_on()
                raise
            if done:
                self._pass_on()
                return result[0]
            await self._turn(session, goes_on=True)

    async def _turn(self, session: str, *, goes_on: bool = False) -> None:
        """Wait for the turn. Who ``goes_on`` has it, passes it on, and is its session's next."""
        granted: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        waiting = self._waiting.setdefault(session, deque())
        if goes_on:
            waiting.appendleft(granted)
            self._pass_on()
        else:
            waiting.append(granted)
        try:
            await granted
        except asyncio.CancelledError:
            if not granted.cancelled():  # it was given the turn, and will not take it
                self._pass_on()
            raise

    def _pass_on(self) -> None:
        """Give the turn to the next session, which then is the last."""
        while self._waiting:
            session = next(iter(self._waiting))
            waiting = self._waiting.pop(session)
            granted = waiting.popleft()
            if waiting:
                self._waiting[session] = waiting
            if not granted.cancelled():
                granted.set_result(None)
                return
        self._taken = False
