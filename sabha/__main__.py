"""Run a local Sabha agent with a persistent session."""

import argparse
import importlib
import json
import os
from pathlib import Path
from uuid import UUID

from sabha.agent import Agent, Context
from sabha.connectors import OpenAIModel
from sabha.control_plane import PostgresControlPlane
from sabha.registry import load_connectors
from sabha.standup import Standup
from sabha.storage import AgentMemory, ProductStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("message")
    parser.add_argument("--session", required=True)
    parser.add_argument("--speaker", required=True)
    parser.add_argument("--participant", action="append", default=[])
    args = parser.parse_args()

    state = Path(os.getenv("SABHA_DATA_DIR", ".sabha"))
    state.mkdir(parents=True, exist_ok=True)
    model = OpenAIModel(os.environ["OPENAI_API_KEY"], os.environ["OPENAI_MODEL"])
    memory = AgentMemory(state / "agent.sqlite3", model.summarize)
    skills = [Standup(ProductStore(state / "product.sqlite3"))]
    session = args.session
    dsn = os.getenv("SABHA_CONTROL_DSN")
    if dsn:
        account_id = UUID(os.environ["SABHA_ACCOUNT_ID"])
        connector_config = PostgresControlPlane(dsn).connectors(account_id)
        session = f"{account_id}:{session}"
    else:
        connector_config = json.loads(os.getenv("SABHA_CONNECTORS", "[]"))
    connectors = load_connectors(connector_config, os.environ)
    for plugin in filter(None, os.getenv("SABHA_SKILLS", "").split(",")):
        module, factory = plugin.split(":", 1)
        skills.append(getattr(importlib.import_module(module), factory)())

    context = Context(session, args.speaker, tuple(args.participant or [args.speaker]))
    reply = Agent(model, skills, connectors=connectors).run(context, args.message, memory.context(session))
    memory.record(session, args.speaker, args.message, reply)
    print(reply)


if __name__ == "__main__":
    main()
