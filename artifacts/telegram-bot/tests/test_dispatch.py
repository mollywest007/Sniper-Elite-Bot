import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from bot.dispatch import serialize_user_updates, _user_locks


class DispatchTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _user_locks.clear()

    async def asyncTearDown(self):
        _user_locks.clear()

    async def test_different_users_are_processed_concurrently(self):
        first_started = asyncio.Event()
        release_first = asyncio.Event()
        second_finished = asyncio.Event()

        async def handler(update, _context):
            if update.effective_user.id == 1:
                first_started.set()
                await release_first.wait()
            else:
                second_finished.set()

        dispatch = serialize_user_updates(handler)
        first = asyncio.create_task(
            dispatch(SimpleNamespace(effective_user=SimpleNamespace(id=1)), None)
        )
        await first_started.wait()
        second = asyncio.create_task(
            dispatch(SimpleNamespace(effective_user=SimpleNamespace(id=2)), None)
        )
        await asyncio.wait_for(second_finished.wait(), timeout=0.2)
        release_first.set()
        await asyncio.gather(first, second)

    async def test_same_users_updates_are_serialized(self):
        active = 0
        max_active = 0
        both_started = asyncio.Event()
        release = asyncio.Event()

        async def handler(_update, _context):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            if active == 1:
                both_started.set()
                await release.wait()
            active -= 1

        dispatch = serialize_user_updates(handler)
        update = SimpleNamespace(effective_user=SimpleNamespace(id=7))
        first = asyncio.create_task(dispatch(update, None))
        await both_started.wait()
        second = asyncio.create_task(dispatch(update, None))
        await asyncio.sleep(0)
        self.assertEqual(active, 1)
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(max_active, 1)

    async def test_callback_is_acknowledged_before_waiting_for_user_lock(self):
        release = asyncio.Event()
        first_started = asyncio.Event()
        second_acknowledged = asyncio.Event()

        async def handler(update, _context):
            if update.callback_query.data == "first":
                first_started.set()
                await release.wait()

        dispatch = serialize_user_updates(handler, acknowledge_callback=True)
        user = SimpleNamespace(id=9)
        first_query = SimpleNamespace(data="first", answer=AsyncMock())
        first_update = SimpleNamespace(
            effective_user=user, callback_query=first_query
        )
        first = asyncio.create_task(dispatch(first_update, SimpleNamespace()))
        await first_started.wait()

        second_query = SimpleNamespace(
            data="second",
            answer=AsyncMock(side_effect=lambda: second_acknowledged.set()),
        )
        second_update = SimpleNamespace(
            effective_user=user, callback_query=second_query
        )
        second = asyncio.create_task(dispatch(second_update, SimpleNamespace()))
        await asyncio.wait_for(second_acknowledged.wait(), timeout=0.2)

        release.set()
        await asyncio.gather(first, second)
