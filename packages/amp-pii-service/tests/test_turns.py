"""Whose work is done when: :mod:`amp_pii_service.turns`."""

import asyncio

import pytest
from amp_pii_service import turns
from amp_pii_service.turns import Steps, Turns


@pytest.fixture(autouse=True)
def one_step_per_slice(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter(range(1_000_000))

    class Clock:
        @staticmethod
        def monotonic() -> int:
            return next(ticks)

    monkeypatch.setattr(turns, "time", Clock)
    monkeypatch.setattr(turns, "SLICE_SECONDS", 1.5)


def work(name: str, steps: int, done: list[str]) -> Steps[str]:
    for _ in range(steps):
        done.append(name)
        yield
    return name


def test_the_sessions_take_turns_and_a_sessions_own_calls_wait_for_each_other() -> None:
    async def scenario() -> list[str]:
        queue, done = Turns(), list[str]()
        results = await asyncio.gather(
            queue.run("a", work("a1", 4, done)),
            queue.run("a", work("a2", 2, done)),
            queue.run("b", work("b", 2, done)),
            queue.run("c", work("c", 1, done)),
        )
        assert results == ["a1", "a2", "b", "c"]
        return done

    done = asyncio.run(scenario())
    assert [name for name in done if name.startswith("a")] == ["a1"] * 4 + ["a2"] * 2
    # However much "a" has to do, the others are not behind it.
    assert done.index("c") < 4
    assert max(i for i, name in enumerate(done) if name == "b") < 7


def test_who_gives_up_or_fails_does_not_keep_the_turn() -> None:
    def failing() -> Steps[None]:
        yield
        raise RuntimeError("broken")

    async def scenario() -> None:
        queue, done = Turns(), list[str]()
        running = asyncio.create_task(queue.run("a", work("a", 50, done)))
        waiting = [
            asyncio.create_task(queue.run(session, work(session, 50, done)))
            for session in ("a", "b", "c", "c")
        ]
        await asyncio.sleep(0)
        for task in waiting:
            task.cancel()
        with pytest.raises(RuntimeError, match="broken"):
            await queue.run("d", failing())
        assert await running == "a"
        assert await queue.run("e", work("e", 1, done)) == "e"
        assert set(done) == {"a", "e"}

    asyncio.run(asyncio.wait_for(scenario(), timeout=30))


def test_a_call_that_is_cancelled_while_it_runs_passes_the_turn_on() -> None:
    async def scenario() -> None:
        queue, done = Turns(), list[str]()
        endless = asyncio.create_task(queue.run("a", work("a", 1_000_000, done)))
        other = asyncio.create_task(queue.run("b", work("b", 20, done)))
        while "b" not in done:
            await asyncio.sleep(0)
        endless.cancel()
        assert await other == "b"
        assert await queue.run("a", work("again", 1, done)) == "again"

    asyncio.run(asyncio.wait_for(scenario(), timeout=30))
