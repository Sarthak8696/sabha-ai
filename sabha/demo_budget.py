"""Bound how much model and speech work one demo run, and one day, can cause."""

import os

from fastapi import HTTPException

DEFAULT_RUN_UNIT_LIMIT = 80
RUN_LIMIT_VARIABLE = "SABHA_DEMO_RUN_UNIT_LIMIT"
# One unit is one provider round trip that Sabha AI or a teammate may make for an event.
ROOM_UNITS = {"messages": 1, "audio": 2, "speech": 1, "turn": 1, "silence": 1, "start": 1}


def configured_run_limit(environ=None):
    environ = os.environ if environ is None else environ
    value = environ.get(RUN_LIMIT_VARIABLE)
    if value is None:
        return DEFAULT_RUN_UNIT_LIMIT
    try:
        limit = int(value)
    except ValueError:
        limit = 0
    if not 1 <= limit <= 2_147_483_647:
        raise ValueError(f"Set {RUN_LIMIT_VARIABLE} to a positive whole number up to 2147483647.")
    return limit


def initialize_run_units(store):
    with store.connect() as db:
        db.execute(f"""CREATE TABLE IF NOT EXISTS {store.table('demo_run_units')} (
            workspace_id TEXT PRIMARY KEY, units INTEGER NOT NULL
        )""")


def room_units(endpoint, room):
    """Units an event costs. Starting a meeting that already started does no work, so it costs nothing."""
    if endpoint == "start" and room.meeting_mode() is not None:
        return 0
    return ROOM_UNITS.get(endpoint, 0)


def reserve_run_units(room, workspace_id, units, limit):
    """Add units to this run's count in the caller's transaction, or refuse and leave the count unchanged."""
    table = room.store.table("demo_run_units")
    used = room.execute(f"""INSERT INTO {table} AS run (workspace_id, units)
        SELECT ?, ? WHERE ? <= ?
        ON CONFLICT (workspace_id) DO UPDATE SET units = run.units + excluded.units
        WHERE run.units + excluded.units <= ? RETURNING units""",
                        (workspace_id, units, units, limit, limit)).fetchone()
    if used is None:
        raise HTTPException(429, "This demo run has used up its meeting time. The dashboard, tickets and "
                                 "release board stay available; start a new run to try the meeting again.")
