"""Postgres repository for accounts and connector registrations."""

import re
from pathlib import Path

from sabha.connectors.registry import ConnectorRegistration


class PostgresControlPlane:
    def __init__(self, dsn):
        self.dsn = dsn

    def connect(self):
        import psycopg
        return psycopg.connect(self.dsn, connect_timeout=5)

    def initialize(self):
        sql = Path(__file__).with_name("sql") / "control_plane.sql"
        with self.connect() as connection:
            connection.execute(sql.read_text())

    def create_account(self, account_id, name):
        with self.connect() as connection:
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
        with self.connect() as connection:
            connection.execute("""
                INSERT INTO sabha_control.connectors
                    (account_id, name, kind, description, version, url, enabled, credential_refs,
                     allowed_tools, operator_approved)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true)
                ON CONFLICT (account_id, name) DO UPDATE SET
                    kind = excluded.kind, description = excluded.description, version = excluded.version,
                    url = excluded.url, enabled = excluded.enabled, credential_refs = excluded.credential_refs,
                    allowed_tools = excluded.allowed_tools, operator_approved = true
                """, (account_id, registration.name, registration.kind, registration.description,
                      registration.version, registration.url, registration.enabled, Jsonb(refs), allowed))

    def connectors(self, account_id):
        from psycopg.rows import dict_row

        with self.connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("SELECT 1 FROM sabha_control.accounts WHERE id = %s", (account_id,))
            if cursor.fetchone() is None:
                raise ValueError("Unknown Sabha AI account")
            cursor.execute("""
                SELECT name, kind, description, version, url, enabled,
                       credential_refs AS credentials, allowed_tools AS allowed
                FROM sabha_control.connectors WHERE account_id = %s ORDER BY name
                """, (account_id,))
            return cursor.fetchall()

    def grant_access(self, account_id, user_id, email, role):
        with self.connect() as connection:
            user = connection.execute("""
                INSERT INTO sabha_control.users (id, email) VALUES (%s, %s)
                ON CONFLICT (lower(email)) DO UPDATE SET email = sabha_control.users.email
                RETURNING id
                """, (user_id, email)).fetchone()[0]
            connection.execute("""
                INSERT INTO sabha_control.account_memberships (account_id, user_id, role)
                VALUES (%s, %s, %s) ON CONFLICT (account_id, user_id) DO UPDATE SET role = excluded.role
                """, (account_id, user, role))
            return user

    def issue_admin_session(self, user_id, token_hash, expires_at):
        with self.connect() as connection:
            if not connection.execute("""
                INSERT INTO sabha_control.admin_sessions (token_hash, user_id, expires_at)
                SELECT %s, %s, %s WHERE EXISTS (
                    SELECT 1 FROM sabha_control.account_memberships
                    WHERE user_id = %s AND role IN ('owner', 'admin')
                )
                RETURNING user_id
                """, (token_hash, user_id, expires_at, user_id)).fetchone():
                raise ValueError("The user needs an owner or admin membership.")

    def admin_account(self, connection, token_hash, account_id):
        return connection.execute("""
            SELECT a.id FROM sabha_control.admin_sessions AS s
            JOIN sabha_control.account_memberships AS m ON m.user_id = s.user_id
            JOIN sabha_control.accounts AS a ON a.id = m.account_id
            WHERE s.token_hash = %s AND s.expires_at > now() AND a.id = %s
              AND m.role IN ('owner', 'admin')
            FOR SHARE OF s, m
            """, (token_hash, account_id)).fetchone()

    def admin_workspaces(self, token_hash):
        from psycopg.rows import dict_row

        with self.connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                SELECT a.id, a.name, m.role FROM sabha_control.admin_sessions AS s
                JOIN sabha_control.account_memberships AS m ON m.user_id = s.user_id
                JOIN sabha_control.accounts AS a ON a.id = m.account_id
                WHERE s.token_hash = %s AND s.expires_at > now() AND m.role IN ('owner', 'admin')
                ORDER BY a.name, a.id
                """, (token_hash,))
            return cursor.fetchall()

    def revoke_admin_session(self, token_hash):
        with self.connect() as connection:
            connection.execute("DELETE FROM sabha_control.admin_sessions WHERE token_hash = %s", (token_hash,))

    def workspace_settings(self, connection, account_id):
        from psycopg.rows import dict_row

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                SELECT agent_provider, transcription_provider, speech_provider, meeting_mode, entra_tenant_id
                FROM sabha_control.workspace_settings WHERE account_id = %s
                """, (account_id,))
            return cursor.fetchone()

    def put_meeting_defaults(self, connection, account_id, settings):
        connection.execute("""
            INSERT INTO sabha_control.workspace_settings
                (account_id, agent_provider, transcription_provider, speech_provider, meeting_mode)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (account_id) DO UPDATE SET
                agent_provider = excluded.agent_provider, transcription_provider = excluded.transcription_provider,
                speech_provider = excluded.speech_provider,
                meeting_mode = excluded.meeting_mode
            """, (account_id, settings["agent_provider"], settings["transcription_provider"],
                  settings["speech_provider"], settings["meeting_mode"]))

    def put_entra_draft(self, connection, account_id, tenant_id):
        connection.execute("""
            INSERT INTO sabha_control.workspace_settings (account_id, entra_tenant_id) VALUES (%s, %s)
            ON CONFLICT (account_id) DO UPDATE SET entra_tenant_id = excluded.entra_tenant_id
            """, (account_id, tenant_id))

    def admin_connectors(self, connection, account_id):
        from psycopg.rows import dict_row

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                SELECT name, kind, description, version, url, enabled, allowed_tools, operator_approved
                FROM sabha_control.connectors WHERE account_id = %s ORDER BY name
                """, (account_id,))
            return cursor.fetchall()

    def dashboard_jira(self, connection, account_id, name):
        return connection.execute("""
            SELECT url, description, version, credential_refs FROM sabha_control.connectors
            WHERE account_id = %s AND name = %s AND kind = 'jira' AND enabled AND operator_approved
            """, (account_id, name)).fetchone()

    def put_connector_draft(self, connection, account_id, registration, allowed_tools):
        result = connection.execute("""
            INSERT INTO sabha_control.connectors (account_id, name, kind, description, version, url, allowed_tools)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (account_id, name) DO UPDATE SET
                kind = excluded.kind, description = excluded.description, version = excluded.version,
                url = excluded.url, allowed_tools = excluded.allowed_tools
            WHERE NOT sabha_control.connectors.operator_approved
            """, (account_id, registration.name, registration.kind, registration.description,
                  registration.version, registration.url, allowed_tools))
        return result.rowcount == 1

    def set_connector_enabled(self, connection, account_id, name, enabled):
        result = connection.execute("""
            UPDATE sabha_control.connectors SET enabled = %s
            WHERE account_id = %s AND name = %s AND operator_approved
            """, (enabled, account_id, name))
        return result.rowcount == 1

    def teams_invites(self, connection, account_id):
        from psycopg.rows import dict_row

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("""
                SELECT id, title, starts_at, join_url FROM sabha_control.teams_invites
                WHERE account_id = %s ORDER BY starts_at, id
                """, (account_id,))
            return cursor.fetchall()

    def put_teams_invite(self, connection, account_id, invite_id, invite):
        connection.execute("""
            INSERT INTO sabha_control.teams_invites (id, account_id, title, starts_at, join_url)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (account_id, starts_at, join_url) DO UPDATE SET title = excluded.title
            """, (invite_id, account_id, invite["title"], invite["starts_at"], invite["join_url"]))

    def remove_teams_invite(self, connection, account_id, invite_id):
        return connection.execute("""
            DELETE FROM sabha_control.teams_invites WHERE account_id = %s AND id = %s
            """, (account_id, invite_id)).rowcount == 1
