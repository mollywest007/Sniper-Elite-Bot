#!/usr/bin/env python3
"""Copy a read-only production Postgres snapshot into an empty target database."""

from __future__ import annotations

import asyncio
import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

import asyncpg


SYSTEM_SCHEMAS = ("pg_catalog", "information_schema")
RESET_MANIFEST_DIR = Path(".local/migration-reset-manifests")
INTERNAL_SCHEMA = "_system"
INTERNAL_MIGRATION_TABLE = "replit_database_migrations"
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
  + (SELECT COUNT(*) FROM pg_largeobject_metadata)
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
    failure = MigrationError(
        f"{step} failed (error class: {type(exc).__name__}; SQLSTATE: {code})."
    )
    failure.step = step
    return failure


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


def redact_postgres_diagnostics(text: str, urls: tuple[str, ...]) -> str:
    redacted = re.sub(
        r"(?i)postgres(?:ql)?://[^\s\"'<>]+",
        "[REDACTED DATABASE URL]",
        text,
    )
    redacted = re.sub(
        r"(?i)\b(host|hostaddr|user|username|password|passwd)\s*=\s*"
        r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
        r"\1=[REDACTED]",
        redacted,
    )
    redacted = re.sub(
        r"(?i)\b(role|user|username|password|passwd)\s+"
        r"(?:\"[^\"]*\"|'[^']*'|[A-Za-z_][A-Za-z0-9_.-]*)",
        r"\1 [REDACTED]",
        redacted,
    )
    replacements: set[str] = set()
    for url in urls:
        if not url:
            continue
        replacements.add(url)
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        for value in (parsed.hostname, parsed.username, parsed.password):
            if value:
                replacements.add(value)
                replacements.add(unquote(value))
        authority = parsed.netloc.rsplit("@", 1)[-1]
        raw_host = authority
        if raw_host.startswith("[") and "]" in raw_host:
            raw_host = raw_host[1:raw_host.index("]")]
        elif ":" in raw_host:
            raw_host = raw_host.rsplit(":", 1)[0]
        if raw_host:
            replacements.add(raw_host)
    for value in sorted(replacements, key=len, reverse=True):
        if value:
            redacted = re.sub(
                re.escape(value),
                "[REDACTED]",
                redacted,
                flags=re.IGNORECASE,
            )
    return redacted


def object_description(command: str, operation: str | None = None) -> str:
    command = re.sub(r"^\s*Command was:\s*", "", command, flags=re.IGNORECASE)
    qualified_identifier = (
        r'(?:"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_$]*)'
        r'(?:\.(?:"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_$]*))*'
    )
    copy_match = re.match(
        rf"\s*COPY\s+({qualified_identifier})", command, re.IGNORECASE
    )
    if copy_match:
        return f"COPY of {copy_match.group(1)}"

    create_match = re.match(
        rf"\s*CREATE\s+(?:OR\s+REPLACE\s+)?"
        rf"(TABLE|EXTENSION|TYPE|SCHEMA|SEQUENCE|INDEX|VIEW|"
        rf"MATERIALIZED\s+VIEW|FUNCTION|PROCEDURE|DOMAIN|"
        rf"TRIGGER|RULE)\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        rf"({qualified_identifier})",
        command,
        re.IGNORECASE,
    )
    if create_match:
        kind = " ".join(create_match.group(1).upper().split())
        return f"CREATE {kind} {create_match.group(2)}"

    alter_match = re.match(
        rf"\s*ALTER\s+(TABLE|SCHEMA|TYPE|EXTENSION|SEQUENCE|"
        rf"FUNCTION|PROCEDURE|DOMAIN)\s+({qualified_identifier})",
        command,
        re.IGNORECASE,
    )
    if alter_match:
        kind = alter_match.group(1).upper()
        action = " OWNER" if re.search(r"\bOWNER\s+TO\b", command, re.IGNORECASE) else ""
        return f"ALTER {kind}{action} {alter_match.group(2)}"

    if operation:
        data_match = re.match(
            r"pg_restore: processing data for table\s+(.+)$",
            operation,
            re.IGNORECASE,
        )
        if data_match:
            return f"COPY of {data_match.group(1)}"
        match = re.search(
            r"pg_restore: (?:creating|processing data for table)\s+"
            r"([A-Z ]+?)\s+(\"(?:[^\"]|\"\")*\"(?:\.\"(?:[^\"]|\"\")*\")?)",
            operation,
            re.IGNORECASE,
        )
        if match:
            action = match.group(1).upper()
            if action == "TABLE DATA":
                return f"COPY of {match.group(2)}"
            return f"CREATE {action} {match.group(2)}"
    return "object/statement could not be identified"


def restore_diagnostics(stderr_file, urls: tuple[str, ...]) -> str:
    stderr_file.seek(0)
    lines = stderr_file.read().decode("utf-8", errors="replace").splitlines()
    error_indexes = [
        index for index, line in enumerate(lines)
        if line.startswith("pg_restore: error:")
    ]
    if not error_indexes:
        return "Restore tool error lines were unavailable."

    first_error = error_indexes[0]
    operation = next(
        (
            line for line in reversed(lines[:first_error])
            if line.startswith("pg_restore: creating ")
            or line.startswith("pg_restore: processing data for table ")
        ),
        None,
    )
    command_lines = [
        line for line in lines[first_error + 1:]
        if line.startswith("Command was:")
    ]
    description = object_description(
        command_lines[0] if command_lines else "",
        operation,
    )
    description = redact_postgres_diagnostics(description, urls)

    selected = []
    for line in lines[first_error:]:
        if line.startswith("pg_restore: error:") or line.startswith("Command was:"):
            selected.append(redact_postgres_diagnostics(line, urls)[:1000])
        if len(selected) >= 12:
            break
    if not selected:
        return f"Restore object/statement: {description}\nRestore tool error lines were unavailable."
    return (
        f"Restore object/statement: {description}\n"
        "Redacted restore tool details:\n"
        + "\n".join(f"  {line}" for line in selected)
    )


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
        """SELECT n.nspname AS schemaname, c.relname AS tablename
           FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE c.relkind IN ('r', 'p')
             AND n.nspname NOT IN ('pg_catalog', 'information_schema', '_system')
             AND n.nspname NOT LIKE 'pg_toast%'
             AND n.nspname NOT LIKE 'pg_temp_%'
             AND c.relname <> 'replit_database_migrations'
             AND NOT EXISTS (
               SELECT 1 FROM pg_depend d
               WHERE d.classid = 'pg_class'::regclass
                 AND d.objid = c.oid AND d.deptype = 'e'
             )
           ORDER BY n.nspname, c.relname"""
    )
    counts: dict[str, int] = {}
    for table in tables:
        schema = quote_identifier(table["schemaname"])
        name = quote_identifier(table["tablename"])
        count = await connection.fetchval(f"SELECT COUNT(*) FROM {schema}.{name}")
        counts[f"{table['schemaname']}.{table['tablename']}"] = int(count)
    return counts


async def target_inventory(connection: asyncpg.Connection) -> dict:
    schemas = await connection.fetch(
        """SELECT nspname
           FROM pg_namespace
           WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'public', '_system')
             AND nspname NOT LIKE 'pg_toast%'
             AND nspname NOT LIKE 'pg_temp_%'
           ORDER BY nspname"""
    )
    relations = await connection.fetch(
        """SELECT n.nspname AS schema_name, c.relname AS object_name, c.relkind
           FROM pg_class c
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', '_system')
             AND n.nspname NOT LIKE 'pg_toast%'
             AND n.nspname NOT LIKE 'pg_temp_%'
             AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
             AND c.relname <> 'replit_database_migrations'
             AND NOT EXISTS (
               SELECT 1 FROM pg_depend d
               WHERE d.classid = 'pg_class'::regclass
                 AND d.objid = c.oid AND d.deptype = 'e'
             )
           ORDER BY n.nspname, c.relname, c.relkind"""
    )
    routines = await connection.fetch(
        """SELECT n.nspname AS schema_name, p.proname AS object_name, p.prokind,
                  pg_get_function_identity_arguments(p.oid) AS identity_arguments
           FROM pg_proc p
           JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', '_system')
             AND n.nspname NOT LIKE 'pg_toast%'
             AND n.nspname NOT LIKE 'pg_temp_%'
             AND NOT EXISTS (
               SELECT 1 FROM pg_depend d
               WHERE d.classid = 'pg_proc'::regclass
                 AND d.objid = p.oid AND d.deptype = 'e'
             )
           ORDER BY n.nspname, p.proname, p.prokind, identity_arguments"""
    )
    foreign_keys = await connection.fetch(
        """SELECT n.nspname AS schema_name, c.relname AS table_name,
                  con.conname AS constraint_name
           FROM pg_constraint con
           JOIN pg_class c ON c.oid = con.conrelid
           JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE con.contype = 'f'
             AND n.nspname NOT IN ('pg_catalog', 'information_schema', '_system')
             AND n.nspname NOT LIKE 'pg_toast%'
             AND n.nspname NOT LIKE 'pg_temp_%'
             AND NOT EXISTS (
               SELECT 1 FROM pg_depend d
               WHERE d.classid = 'pg_constraint'::regclass
                 AND d.objid = con.oid AND d.deptype = 'e'
             )
           ORDER BY n.nspname, c.relname, con.conname"""
    )
    types = await connection.fetch(
        """SELECT n.nspname AS schema_name, t.typname AS object_name, t.typtype
           FROM pg_type t
           JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', '_system')
             AND n.nspname NOT LIKE 'pg_toast%'
             AND n.nspname NOT LIKE 'pg_temp_%'
             AND t.typtype IN ('d', 'e', 'c', 'r', 'm')
             AND t.typrelid = 0
             AND NOT EXISTS (
               SELECT 1 FROM pg_depend d
               WHERE d.classid = 'pg_type'::regclass
                 AND d.objid = t.oid AND d.deptype = 'e'
             )
           ORDER BY n.nspname, t.typname, t.typtype"""
    )
    extensions = await connection.fetch(
        """SELECT extname FROM pg_extension
           WHERE extname <> 'plpgsql'
           ORDER BY extname"""
    )
    large_objects = await connection.fetch(
        "SELECT oid::bigint AS oid FROM pg_largeobject_metadata ORDER BY oid"
    )
    counts = await table_counts(connection)
    return {
        "schemas": [row["nspname"] for row in schemas],
        "relations": [
            {
                "schema": row["schema_name"],
                "name": row["object_name"],
                "kind": row["relkind"],
            }
            for row in relations
        ],
        "routines": [
            {
                "schema": row["schema_name"],
                "name": row["object_name"],
                "kind": row["prokind"],
                "arguments": row["identity_arguments"],
            }
            for row in routines
        ],
        "foreign_keys": [
            {
                "schema": row["schema_name"],
                "table": row["table_name"],
                "name": row["constraint_name"],
            }
            for row in foreign_keys
        ],
        "types": [
            {
                "schema": row["schema_name"],
                "name": row["object_name"],
                "kind": row["typtype"],
            }
            for row in types
        ],
        "extensions": [row["extname"] for row in extensions],
        "large_objects": [int(row["oid"]) for row in large_objects],
        "table_counts": counts,
    }


def connection_fingerprint(url: str) -> str:
    host, port, database = connection_identity(url)
    identity = json.dumps([host, port, database], separators=(",", ":"))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def target_fingerprint(url: str) -> str:
    return connection_fingerprint(url)


def reset_manifest_path(fingerprint: str) -> Path:
    return RESET_MANIFEST_DIR / f"{fingerprint}.json"


def clear_reset_manifest(target_url: str) -> None:
    try:
        reset_manifest_path(target_fingerprint(target_url)).unlink()
    except FileNotFoundError:
        pass


def save_reset_manifest(source_url: str, target_url: str, inventory: dict) -> None:
    fingerprint = target_fingerprint(target_url)
    RESET_MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    destination = reset_manifest_path(fingerprint)
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(
            {
                "version": 1,
                "source_fingerprint": connection_fingerprint(source_url),
                "target_fingerprint": fingerprint,
                "inventory": inventory,
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    temporary.chmod(0o600)
    temporary.replace(destination)


def load_reset_manifest(source_url: str, target_url: str) -> dict:
    fingerprint = target_fingerprint(target_url)
    path = reset_manifest_path(fingerprint)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise MigrationError(
            "No failed-restore manifest exists for this target. "
            "Reset refused because the script cannot identify restore-created objects."
        ) from None
    except (OSError, json.JSONDecodeError):
        raise MigrationError(
            "The failed-restore manifest is unreadable. Reset refused."
        ) from None
    if (
        manifest.get("version") != 1
        or manifest.get("source_fingerprint") != connection_fingerprint(source_url)
        or manifest.get("target_fingerprint") != fingerprint
        or not isinstance(manifest.get("inventory"), dict)
    ):
        raise MigrationError("The failed-restore manifest does not match this target.")
    return manifest


def inventory_has_objects(inventory: dict) -> bool:
    return any(
        inventory.get(key)
        for key in (
            "schemas",
            "relations",
            "routines",
            "foreign_keys",
            "types",
            "extensions",
            "large_objects",
            "table_counts",
        )
    )


def print_target_inventory(inventory: dict) -> None:
    counts = inventory.get("table_counts", {})
    print("\nTarget table row counts:")
    if not counts:
        print("(no application tables found)")
    for table, count in sorted(counts.items()):
        print(f"{table}\t{count}")


def print_target_objects(inventory: dict) -> None:
    found = False
    for key, label in (
        ("schemas", "application schemas"),
        ("relations", "relations"),
        ("routines", "routines"),
        ("foreign_keys", "foreign-key constraints"),
        ("types", "types"),
        ("extensions", "extensions"),
        ("large_objects", "large objects"),
    ):
        objects = inventory.get(key, [])
        if objects:
            found = True
            print(f"\n{label}:")
            for obj in objects:
                print(f"  {obj}")
    print(f"\nApplication objects found: {'yes' if found else 'no'}")


def print_reset_plan(inventory: dict) -> None:
    print_target_inventory(inventory)
    for key, label in (
        ("schemas", "created schemas"),
        ("relations", "relations"),
        ("routines", "routines"),
        ("foreign_keys", "foreign-key constraints"),
        ("types", "types"),
        ("extensions", "extensions"),
        ("large_objects", "large objects"),
    ):
        objects = inventory.get(key, [])
        if objects:
            print(f"\n{label}:")
            for obj in objects:
                print(f"  {obj}")


def qualified_name(schema: str, name: str) -> str:
    return f"{quote_identifier(schema)}.{quote_identifier(name)}"


async def drop_manifest_objects(connection: asyncpg.Connection, inventory: dict) -> None:
    relation_order = {"v": 0, "m": 1, "f": 2, "r": 3, "p": 3, "S": 4}
    relation_commands = {
        "m": "MATERIALIZED VIEW",
        "v": "VIEW",
        "f": "FOREIGN TABLE",
        "r": "TABLE",
        "p": "TABLE",
        "S": "SEQUENCE",
    }
    for relation in sorted(
        inventory.get("relations", []),
        key=lambda item: (relation_order.get(item["kind"], 99), item["schema"], item["name"]),
    ):
        if relation["kind"] in {"m", "v"}:
            command = relation_commands[relation["kind"]]
            await connection.execute(
                f"DROP {command} IF EXISTS "
                f"{qualified_name(relation['schema'], relation['name'])}"
            )

    for foreign_key in inventory.get("foreign_keys", []):
        await connection.execute(
            f"ALTER TABLE "
            f"{qualified_name(foreign_key['schema'], foreign_key['table'])} "
            f"DROP CONSTRAINT IF EXISTS {quote_identifier(foreign_key['name'])}"
        )

    for routine in inventory.get("routines", []):
        kind = {"a": "AGGREGATE", "p": "PROCEDURE"}.get(
            routine["kind"], "FUNCTION"
        )
        await connection.execute(
            f"DROP {kind} IF EXISTS "
            f"{qualified_name(routine['schema'], routine['name'])}"
            f"({routine['arguments']})"
        )

    for relation in sorted(
        inventory.get("relations", []),
        key=lambda item: (relation_order.get(item["kind"], 99), item["schema"], item["name"]),
    ):
        if relation["kind"] in {"m", "v"}:
            continue
        command = relation_commands.get(relation["kind"])
        if command is None:
            raise MigrationError("Manifest contains an unsupported relation kind; reset refused.")
        await connection.execute(
            f"DROP {command} IF EXISTS "
            f"{qualified_name(relation['schema'], relation['name'])}"
        )

    for type_obj in inventory.get("types", []):
        command = "DOMAIN" if type_obj["kind"] == "d" else "TYPE"
        await connection.execute(
            f"DROP {command} IF EXISTS "
            f"{qualified_name(type_obj['schema'], type_obj['name'])}"
        )

    for extension in inventory.get("extensions", []):
        await connection.execute(
            f"DROP EXTENSION IF EXISTS {quote_identifier(extension)}"
        )

    for schema in inventory.get("schemas", []):
        await connection.execute(f"DROP SCHEMA IF EXISTS {quote_identifier(schema)}")

    for object_id in inventory.get("large_objects", []):
        await connection.fetchval("SELECT lo_unlink($1::oid)", object_id)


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
    source_url: str,
    target_url: str,
) -> None:
    for tool in ("pg_dump", "pg_restore"):
        if not shutil.which(tool):
            raise safe_failure(
                "dump" if tool == "pg_dump" else "restore",
                FileNotFoundError(tool),
            )

    with tempfile.TemporaryDirectory(
        prefix="railway-postgres-migration-",
        dir="/tmp",
    ) as private_dir:
        os.chmod(private_dir, 0o700)
        dump_fd, dump_filename = tempfile.mkstemp(
            prefix="snapshot-",
            suffix=".dump",
            dir=private_dir,
        )
        dump_path = Path(dump_filename)
        with (
            tempfile.TemporaryFile() as dump_stderr,
            tempfile.TemporaryFile() as restore_stderr,
        ):
            try:
                with os.fdopen(dump_fd, "wb") as dump_file:
                    dump_result = subprocess.run(
                        [
                            "pg_dump",
                            "--format=custom",
                            "--blobs",
                            "--exclude-schema=_system",
                            f"--exclude-table={INTERNAL_MIGRATION_TABLE}",
                            "--exclude-extension=neon*",
                            "--no-owner",
                            "--no-privileges",
                            "--no-comments",
                            f"--snapshot={snapshot_id}",
                        ],
                        env=source_env,
                        stdout=dump_file,
                        stderr=dump_stderr,
                        check=False,
                    )
            except Exception as exc:
                raise safe_failure("dump", exc) from None
            if dump_result.returncode != 0:
                raise safe_failure(
                    "dump",
                    PostgreSQLClientError(),
                    stderr_sqlstate(dump_stderr),
                )

            try:
                restore_result = subprocess.run(
                    pg_restore_command(target_env, dump_path),
                    env=target_env,
                    stdout=subprocess.DEVNULL,
                    stderr=restore_stderr,
                    check=False,
                )
            except Exception as exc:
                raise safe_failure("restore", exc) from None
            if restore_result.returncode != 0:
                if stderr_has_client_error(restore_stderr, "pg_restore"):
                    failure = safe_failure(
                        "restore",
                        PostgreSQLClientError(),
                        stderr_sqlstate(restore_stderr),
                    )
                    failure.args = (
                        f"{failure}\n"
                        f"{restore_diagnostics(restore_stderr, (source_url, target_url))}",
                    )
                    raise failure
                raise safe_failure(
                    "restore",
                    PostgreSQLClientError(),
                    stderr_sqlstate(restore_stderr),
                )


def pg_restore_command(
    target_env: dict[str, str], dump_path: Path
) -> list[str]:
    database_name = target_env.get("PGDATABASE")
    if not database_name:
        raise MigrationError("Target database name is missing from the parsed connection settings.")
    return [
        "pg_restore",
        "--dbname",
        database_name,
        "--exit-on-error",
        "--single-transaction",
        "--verbose",
        "--no-owner",
        "--no-privileges",
        "--no-comments",
        str(dump_path),
    ]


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


async def record_failed_restore(source_url: str, target_url: str) -> None:
    try:
        target = await asyncpg.connect(normalize_dsn(target_url))
        try:
            inventory = await target_inventory(target)
        finally:
            await target.close()
        if inventory_has_objects(inventory):
            save_reset_manifest(source_url, target_url, inventory)
            print(
                "\nA local reset manifest was saved for objects currently in the "
                "target. It contains object names and counts only, not connection details."
            )
        else:
            clear_reset_manifest(target_url)
            print(
                "\nThe target has no application objects after the failed "
                "single-transaction restore; no reset is needed."
            )
    except Exception as exc:
        print(
            "\nCould not safely record target objects for reset. "
            + str(safe_failure("check target after restore failure", exc)),
            file=sys.stderr,
        )


async def check_target_mode() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise MigrationError(
            "Run this check from an interactive terminal so the target URL "
            "can be entered without echo."
        )
    raw_target_url = getpass.getpass("Railway target database URL (hidden): ")
    if not raw_target_url:
        raise MigrationError("A target database URL is required.")
    target_url = clean_pasted_url(raw_target_url)
    print_redacted_url_check("Target", raw_target_url, target_url)
    target = await run_async_step(
        "connect to target", asyncpg.connect(normalize_dsn(target_url))
    )
    try:
        inventory = await run_async_step("check target", target_inventory(target))
    finally:
        await target.close()
    print_target_inventory(inventory)
    print_target_objects(inventory)
    manifest_available = reset_manifest_path(target_fingerprint(target_url)).is_file()
    print(
        "Failed-restore reset manifest available: "
        f"{'yes' if manifest_available else 'no'}"
    )
    print("\nRead-only check complete; no target data or schema was changed.")


async def reset_target_mode() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise MigrationError(
            "Run reset from an interactive terminal so database URLs can be "
            "entered without echo."
        )
    raw_source_url = getpass.getpass("Source database URL (hidden, comparison only): ")
    raw_target_url = getpass.getpass("Railway target database URL (hidden): ")
    if not raw_source_url or not raw_target_url:
        raise MigrationError("Both source and target URLs are required.")
    source_url = clean_pasted_url(raw_source_url)
    target_url = clean_pasted_url(raw_target_url)
    print_redacted_url_check("Source", raw_source_url, source_url)
    print_redacted_url_check("Target", raw_target_url, target_url)

    source_identity = connection_identity(source_url)
    target_identity = connection_identity(target_url)
    print(f"Target is the same database as source: {'yes' if target_identity == source_identity else 'no'}")
    if target_identity == source_identity:
        raise MigrationError("Reset refused because source and target are the same database.")

    manifest = load_reset_manifest(source_url, target_url)
    expected = manifest["inventory"]
    target = await run_async_step(
        "connect to target", asyncpg.connect(normalize_dsn(target_url))
    )
    try:
        current = await run_async_step("check target", target_inventory(target))
    finally:
        await target.close()
    if current != expected:
        raise MigrationError(
            "Target contents differ from the saved failed-restore manifest. "
            "Reset refused to avoid deleting unrelated or changed data."
        )

    print_reset_plan(expected)
    confirmation = input(
        "\nThis will drop only the unchanged objects recorded from the failed restore. "
        "Type RESET to continue: "
    )
    if confirmation != "RESET":
        print("Cancelled. The target was not changed.")
        return

    target = await run_async_step(
        "connect to target", asyncpg.connect(normalize_dsn(target_url))
    )
    transaction = target.transaction()
    await run_async_step("reset target", transaction.start())
    try:
        current = await run_async_step("check target", target_inventory(target))
        if current != expected:
            raise MigrationError(
                "Target contents changed after confirmation. Reset refused."
            )
        await drop_manifest_objects(target, expected)
        await transaction.commit()
    except MigrationError:
        await transaction.rollback()
        raise
    except Exception as exc:
        await transaction.rollback()
        raise safe_failure("reset target", exc) from None
    finally:
        await target.close()
    clear_reset_manifest(target_url)
    print("\nReset completed. Only the unchanged manifest objects were removed.")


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

        try:
            stream_dump_to_target(
                libpq_environment(source_url),
                libpq_environment(target_url),
                snapshot_id,
                source_url,
                target_url,
            )
        except MigrationError as exc:
            if getattr(exc, "step", None) == "restore":
                await record_failed_restore(source_url, target_url)
            raise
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
    clear_reset_manifest(target_url)
    print("\nMigration verified: all table row counts match.")
    print("The source database was only read; no source rows or schema were changed.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely copy a read-only production PostgreSQL snapshot to Railway."
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--check-target",
        action="store_true",
        help="Read-only list of Railway target tables and row counts.",
    )
    modes.add_argument(
        "--reset-target",
        action="store_true",
        help="Reset only unchanged objects recorded after a failed restore.",
    )
    return parser.parse_args()


def main() -> int:
    try:
        args = parse_args()
        if args.check_target:
            asyncio.run(check_target_mode())
        elif args.reset_target:
            asyncio.run(reset_target_mode())
        else:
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
