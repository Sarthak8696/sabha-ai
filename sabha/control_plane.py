"""Local administration commands for the Postgres control plane."""

import argparse
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from sabha.storage.control_plane import PostgresControlPlane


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
    grant = commands.add_parser("grant-access")
    grant.add_argument("account_id", type=UUID)
    grant.add_argument("email")
    grant.add_argument("--role", choices=("owner", "admin", "member"), default="admin")
    session = commands.add_parser("issue-admin-session")
    session.add_argument("user_id", type=UUID)
    args = parser.parse_args()

    db = PostgresControlPlane(os.environ["SABHA_CONTROL_DSN"])
    if args.command == "init":
        db.initialize()
    elif args.command == "create-account":
        db.create_account(args.account_id, args.name)
    elif args.command == "put-connector":
        db.put_connector(args.account_id, json.loads(args.file.read_text()))
    elif args.command == "grant-access":
        email = args.email.strip().lower()
        if "@" not in email:
            parser.error("Enter an email address.")
        print(db.grant_access(args.account_id, uuid4(), email, args.role))
    else:
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=8)
        db.issue_admin_session(args.user_id, sha256(token.encode()).digest(), expires)
        print(token)


if __name__ == "__main__":
    main()
