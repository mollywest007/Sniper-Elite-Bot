import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from bot.update_processor import PerUserUpdateProcessor


class PerUserUpdateProcessorTests(IsolatedAsyncioTestCase):
    async def test_users_run_concurrently_but_each_users_updates_stay_ordered(self):
        processor = PerUserUpdateProcessor(max_concurrent_updates=4)
        first_user_started = asyncio.Event()
        other_user_started = asyncio.Event()
        release_first_user = asyncio.Event()
        events = []

        async def slow_first_update():
            events.append("first-start")
            first_user_started.set()
            await release_first_user.wait()
            events.append("first-end")

        async def second_same_user():
            events.append("same-user-second")

        async def update_for_other_user():
            events.append("other-user")
            other_user_started.set()

        first = asyncio.create_task(
            processor.process_update(
                SimpleNamespace(effective_user=SimpleNamespace(id=1)),
                slow_first_update(),
            )
        )
        await first_user_started.wait()
        second = asyncio.create_task(
            processor.process_update(
                SimpleNamespace(effective_user=SimpleNamespace(id=1)),
                second_same_user(),
            )
        )
        other = asyncio.create_task(
            processor.process_update(
                SimpleNamespace(effective_user=SimpleNamespace(id=2)),
                update_for_other_user(),
            )
        )

        await asyncio.wait_for(other_user_started.wait(), timeout=1)
        self.assertNotIn("same-user-second", events)
        release_first_user.set()
        await asyncio.gather(first, second, other)

        self.assertLess(events.index("first-end"), events.index("same-user-second"))
        await processor.shutdown()
