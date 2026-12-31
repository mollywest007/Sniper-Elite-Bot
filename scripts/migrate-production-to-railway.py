#!/usr/bin/env python3
"""Copy a read-only production Postgres snapshot into an empty target database."""

from __future__ import annotations

import asyncio
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

import asyncpg


SYSTEM_SCHEMAS = ("pg_catalog", "information_schema")
PG_URL_OPTIONS = {
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "sslcrl": "PGSSLCRL",
    "sslcrldir": "PGSSLCRLDIR",
    "sslpassword": "PGSSLPASSWORD",
    "ssl_min_protocol_version": "PGSSLMINPROTOCOLVERSION",
    "ssl_max_protocol_version": "PGSSLMAXPROTOCOLVERSION",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "application_name": "PGAPPNAME",
    "channel_binding": "PGCHANNELBINDING",
    "gssencmode": "PGGSSENCMODE",
    "options": "PGOPTIONS",
}

TARGET_OBJECT_COUNT_SQL = """
SELECT
  (SELECT COUNT(*)
   FROM pg_namespace
   WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'public')
     AND nspname NOT LIKE 'pg_toast%')
  + (SELECT COUNT(*)
     FROM pg_class c
     JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
       AND n.nspname NOT LIKE 'pg_toast%'
       AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f'))
  + (SELECT COUNT(*)
     FROM pg_proc p
     JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
       AND n.nspname NOT LIKE 'pg_toast%'
       AND NOT EXISTS (
         SELECT 1 FROM pg_depend d
         WHERE d.classid = 'pg_proc'::regclass
           AND d.objid = p.oid AND d.deptype = 'e'
       ))
  + (SELECT COUNT(*)
     FROM pg_type t
     JOIN pg_namespace n ON n.oid = t.typnamespace
     WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
       AND n.nspname NOT LIKE 'pg_toast%'
       AND t.typtype <> 'b'
       AND NOT EXISTS (
         SELECT 1 FROM pg_depend d
         WHERE d.classid = 'pg_type'::regclass
           AND d.objid = t.oid AND d.deptype = 'e'
       ))
  + (SELECT COUNT(*) FROM pg_extension WHERE extname <> 'plpgsql')
"""


class MigrationError(RuntimeError):
    """A safe, user-displayable migration error that contains no connection URL."""


class PostgreSQLClientError(RuntimeError):
    """A safe marker for a failing pg_dump or pg_restore process."""


SQLSTATE_PATTERN = re.compile(
    r"(?:SQLSTATE(?:\s*[:=]\s*|\s+)|ERROR:\s*)([0-9A-Z]{5})\b"
)


def safe_failure(step: str, exc: Exception, sqlstate: str | None = None) -> MigrationError:
    code = sqlstate or getattr(exc, "sqlstate", None)
    if not isinstance(code, str) or not re.fullmatch(r"[0-9A-Z]{5}", code):
        code = "not reported"
    return MigrationError(
        f"{step} failed (error class: {type(exc).__name__}; SQLSTATE: {code})."
    )


async def run_async_step(step: str, operation):
    try:
        return await operation
    except MigrationError:
        raise
    except Exception as exc:
        raise safe_failure(step, exc) from None


def stderr_sqlstate(stderr_file) -> str | None:
    stderr_file.seek(0)
    for line in stderr_file:
        match = SQLSTATE_PATTERN.search(line.decode("utf-8", errors="replace"))
        if match:
            return match.group(1)
    return None


def stderr_has_client_error(stderr_file, tool: str) -> bool:
    stderr_file.seek(0)
    prefix = f"{tool}: error:".encode()
    return any(line.startswith(prefix) for line in stderr_file)


def normalize_dsn(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def clean_pasted_url(raw_url: str) -> str:
    """Remove pasted whitespace and require SSL when the URL omits sslmode."""
    cleaned = re.sub(r"\s+", "", raw_url)
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return cleaned

    options = parse_qs(parsed.query, keep_blank_values=True)
    has_sslmode = any(
        key.lower() == "sslmode"
        and any(value.strip() for value in values)
        for key, values in options.items()
    )
    if not has_sslmode:
        query = parsed.query + ("&" if parsed.query else "") + "sslmode=require"
        cleaned = urlunsplit(parsed._replace(query=query))
    return cleaned


def print_redacted_url_check(label: str, raw_url: str, cleaned_url: str) -> None:
    try:
        pasted = urlsplit(re.sub(r"\s+", "", raw_url))
        parsed = urlsplit(cleaned_url)
        scheme = parsed.scheme.lower()
        if scheme not in {"postgres", "postgresql"}:
            scheme = "invalid/other"
        host = parsed.hostname or ""
        database = unquote(parsed.path.lstrip("/")) or "<missing>"
        pasted_options = parse_qs(pasted.query, keep_blank_values=True)
        pasted_ssl_required = any(
            key.lower() == "sslmode"
            and any(value.lower() == "require" for value in values)
            for key, values in pasted_options.items()
        )
        script_added_sslmode = not any(
            key.lower() == "sslmode"
            and any(value.strip() for value in values)
            for key, values in pasted_options.items()
        )
    except ValueError:
        scheme = "invalid/other"
        host = ""
        database = "<unavailable>"
        pasted_ssl_required = False
        script_added_sslmode = False

    leading_space = raw_url[:1].isspace()
    trailing_space = raw_url[-1:].isspace()
    has_line_break = "\n" in raw_url or "\r" in raw_url
    print(f"\n{label} redacted check:")
    print(f"  scheme: {scheme}")
    print(f"  pasted length: {len(raw_url)}")
    print(f"  leading whitespace: {'yes' if leading_space else 'no'}")
    print(f"  trailing whitespace: {'yes' if trailing_space else 'no'}")
    print(f"  contains line breaks: {'yes' if has_line_break else 'no'}")
    print(
        "  pasted value contains sslmode=require: "
        f"{'yes' if pasted_ssl_required else 'no'}"
    )
    print(f"  database name: {database}")
    print(f"  host ending: {host[-12:] if host else '<unavailable>'}")
    print(
        "  script added sslmode=require: "
        f"{'yes' if script_added_sslmode else 'no'}"
    )


def connection_identity(url: str) -> tuple[str, int, str]:
    parsed = urlsplit(url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise MigrationError("Database URLs must use postgres:// or postgresql://.")
    if (
        not parsed.hostname
        or not parsed.path.strip("/")
        or not parsed.username
        or not parsed.password
    ):
        raise MigrationError(
            "A database URL must include its host, database name, username, and password."
        )
    return (
        parsed.hostname.lower(),
        parsed.port or 5432,
        unquote(parsed.path.lstrip("/")),
    )


def libpq_environment(url: str) -> dict[str, str]:
    """Build libpq environment settings without putting a URL in argv or a file."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise MigrationError("Database URLs must use postgres:// or postgresql://.")
    if (
        not parsed.hostname
        or not parsed.path.strip("/")
        or not parsed.username
        or not parsed.password
    ):
        raise MigrationError(
            "A database URL must include its host, database name, username, and password."
        )

    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith("PG"):
            env.pop(key)
    env.update(
        {
            "PGHOST": parsed.hostname,
            "PGPORT": str(parsed.port or 5432),
            "PGDATABASE": unquote(parsed.path.lstrip("/")),
            "PGUSER": unquote(parsed.username or ""),
            "PGPASSWORD": unquote(parsed.password or ""),
        }
    )
    options = parse_qs(parsed.query, keep_blank_values=True)
    for option, env_name in PG_URL_OPTIONS.items():
        values = options.get(option)
        if values:
            env[env_name] = unquote(values[-1])
    return env


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


async def table_counts(connection: asyncpg.Connection) -> dict[str, int]:
    tables = await connection.fetch(
        """SELECT schemaname, tablename
           FROM pg_tables
           WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
             AND schemaname NOT LIKE 'pg_toast%'
             AND schemaname NOT LIKE 'pg_temp_%'
           ORDER BY schemaname, tablename"""
    )
    counts: dict[str, int] = {}
    for table in tables:
        schema = quote_identifier(table["schemaname"])
        name = quote_identifier(table["tablename"])
        count = await connection.fetchval(f"SELECT COUNT(*) FROM {schema}.{name}")
        counts[f"{table['schemaname']}.{table['tablename']}"] = int(count)
    return counts


async def target_is_empty(target_url: str) -> bool:
    connection = await asyncpg.connect(normalize_dsn(target_url))
    try:
        object_count = await connection.fetchval(TARGET_OBJECT_COUNT_SQL)
        return int(object_count) == 0
    finally:
        await connection.close()


def print_source_counts(counts: dict[str, int]) -> None:
    print("\nSource row counts before copy:")
    if not counts:
        print("(no user tables found)")
    for table, count in counts.items():
        print(f"{table}\t{count}")


def stream_dump_to_target(
    source_env: dict[str, str],
    target_env: dict[str, str],
    snapshot_id: str,
) -> None:
    for tool in ("pg_dump", "pg_restore"):
        if not shutil.which(tool):
            raise safe_failure(
                "dump" if tool == "pg_dump" else "restore",
                FileNotFoundError(tool),
            )

    with tempfile.TemporaryFile() as dump_stderr, tempfile.TemporaryFile() as restore_stderr:
        try:
            dump = subprocess.Popen(
                [
                    "pg_dump",
                    "--format=custom",
                    "--blobs",
                    "--no-owner",
                    "--no-acl",
                    f"--snapshot={snapshot_id}",
                ],
                env=source_env,
                stdout=subprocess.PIPE,
                stderr=dump_stderr,
            )
        except Exception as exc:
            raise safe_failure("dump", exc) from None
        assert dump.stdout is not None
        try:
            restore = subprocess.Popen(
                [
                    "pg_restore",
                    "--exit-on-error",
                    "--single-transaction",
                    "--no-owner",
                    "--no-acl",
                    "-",
                ],
                env=target_env,
                stdin=dump.stdout,
                stdout=subprocess.DEVNULL,
                stderr=restore_stderr,
            )
        except Exception as exc:
            dump.terminate()
            dump.wait()
            raise safe_failure("restore", exc) from None
        dump.stdout.close()
        restore_code = restore.wait()
        dump_code = dump.wait()
        if dump_code != 0 or restore_code != 0:
            if restore_code != 0 and stderr_has_client_error(
                restore_stderr, "pg_restore"
            ):
                code = stderr_sqlstate(restore_stderr)
                raise safe_failure(
                    "restore",
                    PostgreSQLClientError(),
                    code,
                )
            code = stderr_sqlstate(dump_stderr)
            raise safe_failure(
                "dump",
                PostgreSQLClientError(),
                code,
            )


def print_count_comparison(
    before: dict[str, int], after: dict[str, int]
) -> list[str]:
    print("\nRow counts before and after copy:")
    print("table\tproduction_before\ttarget_after")
    mismatches = []
    for table in sorted(before.keys() | after.keys()):
        source_count = before.get(table, 0)
        target_count = after.get(table, 0)
        print(f"{table}\t{source_count}\t{target_count}")
        if source_count != target_count:
            mismatches.append(table)
    return mismatches


async def migrate() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise MigrationError(
            "Run this migration from an interactive terminal so database URLs "
            "can be entered without echo."
        )
    raw_source_url = getpass.getpass("Current PRODUCTION database URL (hidden): ")
    raw_target_url = getpass.getpass("Empty Railway database URL (hidden): ")
    if not raw_source_url or not raw_target_url:
        raise MigrationError("Both database URLs are required.")

    source_url = clean_pasted_url(raw_source_url)
    target_url = clean_pasted_url(raw_target_url)
    print_redacted_url_check("Source", raw_source_url, source_url)
    print_redacted_url_check("Target", raw_target_url, target_url)
    workspace_url = os.environ.get("DATABASE_URL")
    print(
        "Source exactly matches workspace DATABASE_URL: "
        f"{'yes' if workspace_url is not None and raw_source_url == workspace_url else 'no'}"
    )
    print(
        "Target exactly matches source: "
        f"{'yes' if raw_target_url == raw_source_url else 'no'}"
    )

    if connection_identity(source_url) == connection_identity(target_url):
        raise MigrationError("Source and target must be different databases.")

    target_empty = await run_async_step(
        "connect to target", target_is_empty(target_url)
    )
    if not target_empty:
        raise MigrationError(
            "The target is not empty. No copy was started; use a new empty database."
        )

    source = await run_async_step(
        "connect to source", asyncpg.connect(normalize_dsn(source_url))
    )
    transaction = source.transaction(isolation="repeatable_read", readonly=True)
    await run_async_step("connect to source", transaction.start())
    try:
        snapshot_id = await run_async_step(
            "connect to source", source.fetchval("SELECT pg_export_snapshot()")
        )
        before = await run_async_step("connect to source", table_counts(source))
        print_source_counts(before)
        confirmation = input(
            "\nType COPY to stream this production snapshot into the empty target: "
        )
        if confirmation != "COPY":
            print("Cancelled. No data was copied.")
            return

        stream_dump_to_target(
            libpq_environment(source_url),
            libpq_environment(target_url),
            snapshot_id,
        )
    finally:
        await transaction.rollback()
        await source.close()

    target = await run_async_step(
        "connect to target", asyncpg.connect(normalize_dsn(target_url))
    )
    try:
        after = await run_async_step("connect to target", table_counts(target))
    finally:
        await target.close()

    mismatches = print_count_comparison(before, after)
    if mismatches:
        raise MigrationError(
            "Row counts differ for: " + ", ".join(mismatches)
            + ". Do not rerun into this now-populated target."
        )
    print("\nMigration verified: all table row counts match.")
    print("The source database was only read; no source rows or schema were changed.")


def main() -> int:
    try:
        asyncio.run(migrate())
        return 0
    except MigrationError as exc:
        print(f"Migration stopped: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nMigration cancelled. No source changes were made.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(
            safe_failure("migration", exc),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
