import os
import unittest
from unittest.mock import AsyncMock, patch

import main
import bot.database as database


class FakeAcquire:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakePool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return FakeAcquire(self.connection)


class RailwayRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_railway_startup_validates_schema_without_running_seed(self):
        with (
            patch.dict(os.environ, {"RAILWAY_RUNTIME": "1"}),
            patch("main.init_pool", new_callable=AsyncMock) as init_pool,
            patch("main.validate_existing_schema", new_callable=AsyncMock) as validate,
            patch("main.seed", new_callable=AsyncMock) as seed,
        ):
            await main.initialize_runtime_database()

        init_pool.assert_awaited_once_with()
        validate.assert_awaited_once_with()
        seed.assert_not_awaited()

    async def test_non_railway_startup_keeps_existing_seed_path(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("main.init_pool", new_callable=AsyncMock) as init_pool,
            patch("main.validate_existing_schema", new_callable=AsyncMock) as validate,
            patch("main.seed", new_callable=AsyncMock) as seed,
        ):
            await main.initialize_runtime_database()

        init_pool.assert_awaited_once_with()
        seed.assert_awaited_once_with()
        validate.assert_not_awaited()

    async def test_schema_validation_is_read_only_and_accepts_complete_schema(self):
        rows = [{"table_name": name} for name in database.RAILWAY_REQUIRED_TABLES]
        connection = type(
            "Connection",
            (),
            {"fetch": AsyncMock(return_value=rows)},
        )()
        with patch("bot.database.pool", return_value=FakePool(connection)):
            await database.validate_existing_schema()

        connection.fetch.assert_awaited_once()

    async def test_schema_validation_stops_when_required_table_is_missing(self):
        connection = type(
            "Connection",
            (),
            {"fetch": AsyncMock(return_value=[{"table_name": "wallets"}])},
        )()
        with patch("bot.database.pool", return_value=FakePool(connection)):
            with self.assertRaisesRegex(RuntimeError, "missing required tables"):
                await database.validate_existing_schema()

    async def test_railway_readiness_requires_port_environment_variable(self):
        with patch.dict(os.environ, {"RAILWAY_RUNTIME": "1"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "PORT is required"):
                await main.start_readiness_server()


if __name__ == "__main__":
    unittest.main()
