import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot.update_processor import PerUserUpdateProcessor


class PerUserUpdateProcessorTests(IsolatedAsyncioTestCase):
    def setUp(self):
        block_check = patch(
            "bot.update_processor.is_user_blocked",
            new_callable=AsyncMock,
            return_value=False,
        )
        self.block_check = block_check.start()
        self.addCleanup(block_check.stop)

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

    async def test_callback_is_acknowledged_before_waiting_for_same_user_action(self):
        processor = PerUserUpdateProcessor(max_concurrent_updates=4)
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        second_acknowledged = asyncio.Event()
        finish_second_ack = asyncio.Event()
        second_action_started = asyncio.Event()
        acknowledgement_options = {}

        async def first_action():
            first_started.set()
            await release_first.wait()

        async def acknowledge_second(**kwargs):
            acknowledgement_options.update(kwargs)
            second_acknowledged.set()
            await finish_second_ack.wait()

        async def second_action():
            second_action_started.set()

        first_update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1, username="allowed_user"),
            callback_query=None,
        )
        first = asyncio.create_task(processor.process_update(first_update, first_action()))
        await first_started.wait()

        second_update = SimpleNamespace(
            effective_user=SimpleNamespace(id=1, username="allowed_user"),
            callback_query=SimpleNamespace(
                id="callback-2",
                data="wallet:panel",
                answer=acknowledge_second,
            ),
        )
        second = asyncio.create_task(processor.process_update(second_update, second_action()))

        await asyncio.wait_for(second_acknowledged.wait(), timeout=0.5)
        self.assertEqual(acknowledgement_options.get("text"), "Opening wallet…")
        self.assertFalse(second_action_started.is_set())
        release_first.set()
        await asyncio.wait_for(second_action_started.wait(), timeout=0.5)
        self.assertFalse(finish_second_ack.is_set())
        finish_second_ack.set()
        await asyncio.gather(first, second)
        self.assertTrue(second_action_started.is_set())
        await processor.shutdown()
