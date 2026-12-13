CREATE SCHEMA IF NOT EXISTS sabha_control;

CREATE TABLE IF NOT EXISTS sabha_control.accounts (
    id uuid PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE IF NOT EXISTS sabha_control.users (
    id uuid PRIMARY KEY,
    email text NOT NULL CHECK (btrim(email) <> ''),
    email_verified_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS users_email_unique ON sabha_control.users (lower(email));

CREATE TABLE IF NOT EXISTS sabha_control.account_memberships (
    account_id uuid REFERENCES sabha_control.accounts(id) ON DELETE CASCADE,
    user_id uuid REFERENCES sabha_control.users(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    PRIMARY KEY (account_id, user_id)
);

CREATE TABLE IF NOT EXISTS sabha_control.user_identities (
    issuer text NOT NULL,
    subject text NOT NULL,
    user_id uuid NOT NULL REFERENCES sabha_control.users(id) ON DELETE CASCADE,
    PRIMARY KEY (issuer, subject)
);

CREATE TABLE IF NOT EXISTS sabha_control.connectors (
    account_id uuid REFERENCES sabha_control.accounts(id) ON DELETE CASCADE,
    name text CHECK (name ~ '^[a-z][a-z0-9_]{0,31}$'),
    kind text NOT NULL CHECK (btrim(kind) <> ''),
    description text NOT NULL,
    version text NOT NULL,
    url text NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    credential_refs jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(credential_refs) = 'object'),
    allowed_tools text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (account_id, name)
);

ALTER TABLE sabha_control.connectors
    ADD COLUMN IF NOT EXISTS operator_approved boolean NOT NULL DEFAULT false;

UPDATE sabha_control.connectors SET operator_approved = true WHERE enabled AND NOT operator_approved;

CREATE TABLE IF NOT EXISTS sabha_control.workspace_settings (
    account_id uuid PRIMARY KEY REFERENCES sabha_control.accounts(id) ON DELETE CASCADE,
    agent_provider text NOT NULL DEFAULT 'sarvam' CHECK (agent_provider IN ('openai', 'sarvam')),
    speech_provider text NOT NULL DEFAULT 'sarvam' CHECK (speech_provider IN ('sarvam', 'openai', 'elevenlabs')),
    meeting_mode text NOT NULL DEFAULT 'facilitator' CHECK (meeting_mode IN ('facilitator', 'transcribe')),
    entra_tenant_id uuid
);

ALTER TABLE sabha_control.workspace_settings
    ALTER COLUMN agent_provider SET DEFAULT 'sarvam',
    ADD COLUMN IF NOT EXISTS transcription_provider text NOT NULL DEFAULT 'sarvam'
        CHECK (transcription_provider IN ('sarvam', 'openai'));

CREATE TABLE IF NOT EXISTS sabha_control.admin_sessions (
    token_hash bytea PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES sabha_control.users(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS sabha_control.teams_invites (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES sabha_control.accounts(id) ON DELETE CASCADE,
    title text NOT NULL,
    starts_at timestamptz NOT NULL,
    join_url text NOT NULL,
    UNIQUE (account_id, starts_at, join_url)
);
