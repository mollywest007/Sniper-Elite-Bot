import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch


SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "migrate-production-to-railway.py"
SPEC = importlib.util.spec_from_file_location("production_to_railway", SCRIPT_PATH)
assert SPEC and SPEC.loader
migration = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = migration
SPEC.loader.exec_module(migration)


class ProductionToRailwayMigrationTests(unittest.TestCase):
    def test_connection_url_is_parsed_into_environment_not_command_args(self):
        env = migration.libpq_environment(
            "postgresql://bot-user:p%40ssword@db.example:6543/botdb?sslmode=require"
        )

        self.assertEqual(env["PGHOST"], "db.example")
        self.assertEqual(env["PGPORT"], "6543")
        self.assertEqual(env["PGDATABASE"], "botdb")
        self.assertEqual(env["PGUSER"], "bot-user")
        self.assertEqual(env["PGPASSWORD"], "p@ssword")
        self.assertEqual(env["PGSSLMODE"], "require")

    def test_same_database_is_detected_even_if_url_schemes_differ(self):
        source = "postgres://bot:secret@db.example:5432/botdb"
        target = "postgresql://other:password@db.example/botdb"

        self.assertEqual(
            migration.connection_identity(source),
            migration.connection_identity(target),
        )

    def test_url_with_missing_database_name_is_rejected(self):
        with self.assertRaises(migration.MigrationError):
            migration.connection_identity("postgresql://user:password@db.example/")

    def test_identifiers_are_escaped_for_read_only_count_queries(self):
        self.assertEqual(migration.quote_identifier('table"name'), '"table""name"')

    def test_target_with_user_objects_is_not_empty(self):
        async def check_target():
            connection = type(
                "Connection",
                (),
                {
                    "fetchval": AsyncMock(return_value=2),
                    "close": AsyncMock(),
                },
            )()
            with patch(
                "production_to_railway.asyncpg.connect",
                new_callable=AsyncMock,
                return_value=connection,
            ):
                self.assertFalse(await migration.target_is_empty(
                    "postgresql://user:password@target.example/db"
                ))
            connection.close.assert_awaited_once_with()

        import asyncio

        asyncio.run(check_target())


if __name__ == "__main__":
    unittest.main()
