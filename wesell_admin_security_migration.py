"""Guarded migration for the Cars owner authentication table.

This is deliberately not called during application startup. Operators must first
verify the production database and schema in read-only mode, then explicitly run
with --apply and the verified identity values.
"""

import argparse
import json
import os
import sys

import psycopg2
from psycopg2 import sql


REQUIRED_COLUMNS = {
    "id", "password_hash", "session_version", "reset_token_hash",
    "reset_expires_at", "last_reset_request", "updated_at",
}


def inspect_target(conn, expected_database, expected_schema):
    """Read-only identity/schema preflight; return no credential material."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT current_database() AS database_name,
                   current_schema() AS schema_name,
                   current_schemas(true) AS search_schemas,
                   current_setting('search_path') AS search_path,
                   inet_server_addr()::text AS server_address,
                   inet_server_port() AS server_port,
                   to_regclass(%s)::text AS visible_relation
        """, (f"{expected_schema}.wesell_admin_security",))
        identity = cur.fetchone()
        database_name, schema_name, search_schemas, search_path, server_address, server_port, visible_relation = identity

        if database_name != expected_database:
            raise RuntimeError("Connected database does not match --expected-database")
        if schema_name != expected_schema:
            raise RuntimeError("Active schema does not match --expected-schema")
        if expected_schema not in search_schemas:
            raise RuntimeError("Expected schema is not visible on the active search path")

        cur.execute("""
            SELECT n.nspname, c.relkind
            FROM pg_class AS c
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE c.relname = 'wesell_admin_security'
            ORDER BY n.nspname
        """)
        relations = cur.fetchall()
        foreign = [schema for schema, kind in relations
                   if schema != expected_schema and kind in ("r", "p")]
        if foreign and not visible_relation:
            raise RuntimeError(
                "Owner security table exists outside the active application schema; refusing to shadow it"
            )

        columns = []
        exists = any(schema == expected_schema and kind in ("r", "p")
                     for schema, kind in relations)
        if exists:
            cur.execute("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = 'wesell_admin_security'
            """, (expected_schema,))
            columns = [row[0] for row in cur.fetchall()]
            missing = REQUIRED_COLUMNS.difference(columns)
            if missing:
                raise RuntimeError(
                    "Existing owner security table has an unexpected schema; refusing automatic alteration"
                )
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_constraint
                    WHERE conrelid = to_regclass(%s)::oid
                      AND contype = 'p'
                      AND conkey = ARRAY[(
                          SELECT attnum FROM pg_attribute
                          WHERE attrelid = to_regclass(%s)::oid
                            AND attname = 'id' AND NOT attisdropped
                      )]::smallint[]
                )
            """, (f"{expected_schema}.wesell_admin_security",
                  f"{expected_schema}.wesell_admin_security"))
            if not cur.fetchone()[0]:
                raise RuntimeError(
                    "Existing owner security table lacks the expected id primary key; refusing migration"
                )

    return {
        "database": database_name,
        "schema": schema_name,
        "search_path": search_path,
        "search_schemas": list(search_schemas),
        "server_address": server_address,
        "server_port": server_port,
        "table_exists": exists,
        "columns_valid": exists and REQUIRED_COLUMNS.issubset(columns),
    }


def apply_migration(conn, expected_database, expected_schema):
    """Create missing auth storage without overwriting any existing credentials."""
    report = inspect_target(conn, expected_database, expected_schema)
    table = sql.Identifier(expected_schema, "wesell_admin_security")

    if not report["table_exists"]:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("""
                CREATE TABLE {} (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    password_hash TEXT,
                    session_version BIGINT NOT NULL DEFAULT 0,
                    reset_token_hash TEXT,
                    reset_expires_at TIMESTAMPTZ,
                    last_reset_request TIMESTAMPTZ,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """).format(table))

    # A missing row cannot authenticate. The NULL hash does not grant access;
    # a previously existing owner row (and its hash/version) is never changed.
    with conn.cursor() as cur:
        cur.execute(sql.SQL("""
            INSERT INTO {} (id, password_hash, session_version)
            VALUES (1, NULL, 0)
            ON CONFLICT (id) DO NOTHING
        """).format(table))

    report["table_exists"] = True
    report["migration_applied"] = True
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="read-only identity/schema verification")
    mode.add_argument("--apply", action="store_true", help="apply guarded idempotent migration")
    parser.add_argument("--expected-database", required=True)
    parser.add_argument("--expected-schema", required=True)
    args = parser.parse_args(argv)

    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        parser.error("DATABASE_URL must be set in the regular terminal environment")

    conn = psycopg2.connect(dsn, connect_timeout=15)
    try:
        result = (inspect_target(conn, args.expected_database, args.expected_schema)
                  if args.check else apply_migration(conn, args.expected_database, args.expected_schema))
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
        print(json.dumps(result, sort_keys=True, indent=2))
        return 0
    except Exception as exc:
        conn.rollback()
        print(f"Owner security migration stopped: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
