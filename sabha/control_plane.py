"""Postgres repository and local administration for control-plane data."""

import argparse
import json
import os
import re
from pathlib import Path
from uuid import UUID

from sabha.registry import ConnectorRegistration


class PostgresControlPlane:
    def __init__(self, dsn):
        self.dsn = dsn

    def _connect(self):
        import psycopg
        return psycopg.connect(self.dsn, connect_timeout=5)

    def initialize(self):
        sql = Path(__file__).with_name("sql") / "control_plane.sql"
        with self._connect() as connection:
            connection.execute(sql.read_text())

    def create_account(self, account_id, name):
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO sabha_control.accounts (id, name) VALUES (%s, %s)",
                (account_id, name),
            )

    def put_connector(self, account_id, entry):
        from psycopg.types.json import Jsonb

        fields = dict(entry)
        refs = fields.pop("credentials", {})
        allowed = fields.pop("allowed", [])
        registration = ConnectorRegistration(**fields)
        if not isinstance(refs, dict) or not all(
            isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", value)
            for value in refs.values()
        ):
            raise ValueError("Connector credentials must reference environment variable names")
        if not isinstance(allowed, list) or not all(isinstance(name, str) for name in allowed):
            raise ValueError("Connector allowed tools must be a list of names")
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO sabha_control.connectors
                    (account_id, name, kind, description, version, url, enabled, credential_refs, allowed_tools)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (account_id, name) DO UPDATE SET
                    kind = excluded.kind, description = excluded.description, version = excluded.version,
                    url = excluded.url, enabled = excluded.enabled, credential_refs = excluded.credential_refs,
                    allowed_tools = excluded.allowed_tools
                """, (account_id, registration.name, registration.kind, registration.description,
                      registration.version, registration.url, registration.enabled, Jsonb(refs), allowed))

    def connectors(self, account_id):
        from psycopg.rows import dict_row

        with self._connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("SELECT 1 FROM sabha_control.accounts WHERE id = %s", (account_id,))
            if cursor.fetchone() is None:
                raise ValueError("Unknown Sabha account")
            cursor.execute("""
                SELECT name, kind, description, version, url, enabled,
                       credential_refs AS credentials, allowed_tools AS allowed
                FROM sabha_control.connectors WHERE account_id = %s ORDER BY name
                """, (account_id,))
            return cursor.fetchall()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    account = commands.add_parser("create-account")
    account.add_argument("account_id", type=UUID)
    account.add_argument("name")
    connector = commands.add_parser("put-connector")
    connector.add_argument("account_id", type=UUID)
    connector.add_argument("file", type=Path)
    args = parser.parse_args()

    db = PostgresControlPlane(os.environ["SABHA_CONTROL_DSN"])
    if args.command == "init":
        db.initialize()
    elif args.command == "create-account":
        db.create_account(args.account_id, args.name)
    else:
        db.put_connector(args.account_id, json.loads(args.file.read_text()))


if __name__ == "__main__":
    main()
