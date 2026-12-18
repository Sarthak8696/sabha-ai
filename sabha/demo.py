"""Fictional dashboard, live room, and workspace questions for the workspace demo."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel

from sabha.connectors.demo_trackers import build_demo_registry
from sabha.demo_budget import (ROOM_UNITS, configured_run_limit, initialize_run_units, reserve_run_units,
                              room_units)
from sabha.demo_voice import (_reserve_provider_starts, configured_daily_limit, demo_voice_configuration_issue,
                              demo_voice_routes, initialize_demo_voice)
from sabha.demo_workspace import demo_tickets, demo_workspace_routes, project_blocker_status
from sabha.followups import publish_dependency_followups, utc_now
from sabha.providers.turn import end_of_turn, load_smart_turn
from sabha.room_realtime import room_realtime_routes
from sabha.realtime_voice import (SessionStarter, initialize_realtime, openai_call, openai_hangup,
                                  realtime_availability, realtime_routes, realtime_settings)
from sabha.storage.dashboard import PendingDependencies, WorkspaceDashboard, dashboard_item_id
from sabha.storage.demo_records import PEOPLE, DemoRecords
from sabha.storage.rooms import RoomNotFound, RoomStore
from sabha.web import (BrowserAssets, configured_model, configured_speech, configured_teammate_voices,
                       configured_transcriber, create_app)


ASSETS = Path(__file__).with_name("web_assets")
REVIEW = "Launch review"
APPROVALS = "Release board"
LIVE_ROOM = "Demo meeting room"
FIXTURE = (
    ("Checkout rollout", "Priya", "I can roll out Checkout as soon as Platform grants staging access.",
     "Staging access", "Lee", "Platform still needs to grant the Checkout team staging access."),
    ("Payments smoke test", "Lee", "The Payments smoke test has to wait for Security to sign off.",
     "Security sign-off", "Priya", "Security still needs to sign off on the Payments test."),
)
logger = logging.getLogger(__name__)


def create_demo_app(store=None, poll_seconds=0.3, *, voice_enabled=None, model=configured_model,
                    transcribe=configured_transcriber, speech=configured_speech, score_turn=end_of_turn,
                    teammate_voices=None, realtime_enabled=None, realtime_call=None, realtime_hangup=None):
    if store is None:
        data = Path(os.getenv("SABHA_DATA_DIR", ".sabha"))
        store = RoomStore(data / "competition-demo.sqlite3")
    disabled_reason = "Chat and voice are disabled for this demo."
    if voice_enabled is None:
        voice_enabled = False
        if os.getenv("SABHA_DEMO_VOICE") == "1":
            disabled_reason = demo_voice_configuration_issue()
            voice_enabled = disabled_reason is None
    if teammate_voices is None:
        # A teammate's line is spoken through the same metered speech endpoint, so it needs voice on.
        teammate_voices = configured_teammate_voices() if voice_enabled else {}
    realtime_on, realtime_reason = realtime_availability(realtime_enabled)
    realtime = realtime_settings() if realtime_on else None
    daily_limit = configured_daily_limit() if voice_enabled or realtime_on else None
    run_limit = configured_run_limit() if voice_enabled else None

    async def run_worker():
        while True:
            try:
                await asyncio.to_thread(publish_dependency_followups, store, utc_now())
            except Exception as error:
                logger.warning("Demo follow-up sweep failed (%s)", type(error).__name__)
            await asyncio.sleep(poll_seconds)

    async def warm_turn_detector():
        try:
            await asyncio.to_thread(load_smart_turn)
        except Exception as error:
            logger.warning("Smart Turn warmup failed (%s)", type(error).__name__)

    @asynccontextmanager
    async def lifespan(_):
        if not store.postgres_dsn:
            Path(store.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        store.initialize()
        DemoRecords.initialize(store)
        initialize_demo_voice(store)
        initialize_realtime(store)
        if voice_enabled:
            initialize_run_units(store)
        worker = asyncio.create_task(run_worker())
        warmup = asyncio.create_task(warm_turn_detector()) if voice_enabled and score_turn is end_of_turn else None
        try:
            yield
        finally:
            if warmup:
                warmup.cancel()
                with suppress(asyncio.CancelledError):
                    await warmup
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    app = FastAPI(title="Sabha AI · Workspace demo", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/assets", BrowserAssets(directory=ASSETS), name="assets")
    app.include_router(demo_workspace_routes(store, demo_state, {
        setting: os.getenv(variable, "sarvam") for setting, variable in (
            ("agent_provider", "SABHA_AGENT_PROVIDER"), ("transcription_provider", "SABHA_STT_PROVIDER"),
            ("speech_provider", "SABHA_TTS_PROVIDER"),
        )
    }))
    app.include_router(demo_voice_routes(
        store, voice_enabled, lambda demo_id: demo_room_ids(store, demo_id)[REVIEW],
        lambda demo_id: question_state(store, demo_id), model, transcribe, speech, score_turn, daily_limit,
        disabled_reason=disabled_reason,
    ))

    key = os.getenv("OPENAI_API_KEY", "")
    starter = SessionStarter(store, settings=realtime, daily_limit=daily_limit,
                             open_call=realtime_call or openai_call(key),
                             hang_up=realtime_hangup or openai_hangup(key)) if realtime_on else None
    app.include_router(realtime_routes(
        store, starter, enabled=realtime_on, disabled_reason=realtime_reason,
        room_for_demo=lambda demo_id: demo_room_ids(store, demo_id)[REVIEW],
        read_state=lambda demo_id: question_state(store, demo_id),
    ))

    def demo_rooms(demo_id):
        """The room that holds a run's session counts, and the meeting room the live call runs."""
        ids = demo_room_ids(store, demo_id)
        if LIVE_ROOM not in ids:
            raise HTTPException(404, "Demo run not found. Start a new run to continue.")
        return ids[REVIEW], ids[LIVE_ROOM]

    app.include_router(room_realtime_routes(
        store, starter, enabled=realtime_on, disabled_reason=realtime_reason, rooms_for_demo=demo_rooms,
        model=model, connectors=lambda room, workspace_id: build_demo_registry(room, workspace_id)
        if workspace_id else None, run_limit=run_limit,
    ))

    @app.exception_handler(RoomNotFound)
    async def missing_room(_, __):
        return JSONResponse({"detail": "Meeting not found in this workspace."}, status_code=404)

    @app.get("/")
    def index(request: Request):
        if "room" in request.query_params:
            html = (ASSETS / "index.html").read_text(encoding="utf-8")
            room_stylesheet = '<link rel="stylesheet" href="/assets/room.css">'
            return HTMLResponse(html.replace(
                room_stylesheet,
                '<link rel="stylesheet" href="/assets/demo-theme.css">\n  ' + room_stylesheet,
                1,
            ), headers={"Cache-Control": "no-store"})
        if "view" in request.query_params:
            return FileResponse(ASSETS / "demo.html", headers={"Cache-Control": "no-store"})
        return RedirectResponse("/admin")

    @app.get("/admin")
    def admin_page():
        html = (ASSETS / "admin.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace('<html lang="en"', '<html lang="en" data-demo="true"', 1),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/demos", status_code=201)
    def start_demo():
        demo_id = str(uuid4())
        room = store.create(workspace_id=demo_id, title=LIVE_ROOM, participants=[
            {"name": name, "kind": "teammate", "person_id": person_id, "role": role}
            for person_id, name, role, _ in PEOPLE])
        review = store.create(workspace_id=demo_id, title=REVIEW)
        approvals = store.create(workspace_id=demo_id, title=APPROVALS)
        board = WorkspaceDashboard(store, demo_id)
        for task, speaker, quote, dependency, reviewer, status in FIXTURE:
            blocker_id = record_fixture_blocker(store, review, task, speaker, quote)
            approval_id = record_fixture_blocker(store, approvals, dependency, reviewer, status)
            board.set_dependency(blocker_id, approval_id, True)
        delivery = store.create(workspace_id=demo_id, title="Weekly delivery")
        for speaker, text in (
            ("Priya", "Search p95 in staging dropped from 900 to 230 milliseconds after we restored query caching. We have not scheduled the production rollout."),
            ("Lee", "I am drafting the support handoff checklist. Priya will review it after the Checkout rollout is confirmed."),
            ("Priya", "The release decision is to verify Checkout in staging before confirming the rollout to Support."),
        ):
            board.mark(record_fixture_note(store, delivery, text, speaker, text, kind="note"), True)
        DemoRecords(store, demo_id).bootstrap(store.workspace_meeting(demo_id, review)["created_at"])
        return {"id": demo_id, "room_id": room}

    @app.post("/api/demos/{demo_id}/join")
    def join_demo(demo_id: UUID, request: JoinRequest):
        name = request.name.strip()
        if not 1 <= len(name) <= MAX_NAME or not name.isprintable():
            raise HTTPException(422, f"Use 1 to {MAX_NAME} printable characters for your name.")
        if name.casefold() in RESERVED_NAMES:
            raise HTTPException(409, "That name belongs to the meeting assistant. Pick another.")
        room_id = {meeting["title"]: meeting["id"] for meeting in store.workspace_meetings(str(demo_id))}.get(LIVE_ROOM)
        if room_id is None:
            raise HTTPException(404, "Demo run not found. Start a new run to continue.")
        with store.turn(room_id) as room:
            participants, _ = room.details()
            known = next((person for person in participants if person["name"].casefold() == name.casefold()), None)
            if known is None:
                if len(participants) >= MAX_PARTICIPANTS:
                    raise HTTPException(409, "This meeting room is full.")
                known = room.add_participant(name, "human", position=1)
            elif known.get("kind") == "teammate":
                raise HTTPException(409, "That name belongs to a teammate in this meeting. Pick another.")
        return {"room_id": room_id, "participant_id": known["id"]}

    @app.get("/api/demos/{demo_id}")
    def read_demo(demo_id: UUID, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return demo_state(store, str(demo_id))

    @app.put("/api/demos/{demo_id}/approvals/{blocker_id}", status_code=204)
    def approve(demo_id: UUID, blocker_id: UUID):
        state = demo_state(store, str(demo_id))
        if str(blocker_id) not in {item["id"] for item in state["approvals"]}:
            raise HTTPException(404, "Approval not found in this demo.")
        try:
            WorkspaceDashboard(store, demo_id).mark(blocker_id, True, require_clear_dependencies=True)
        except PendingDependencies:
            raise HTTPException(409, "Resolve this blocker's open prerequisites first.") from None

    def room_access(request, room_id, workspace_id):
        if not workspace_id or request.query_params.get("demoRun") != workspace_id:
            raise RoomNotFound
        # The meeting room shares the public demo's provider budget, and each run has its own smaller one.
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint not in ROOM_UNITS:
            return
        if not voice_enabled:
            raise HTTPException(503, disabled_reason)
        with store.turn(room_id) as room:
            if units := room_units(endpoint, room):
                reserve_run_units(room, workspace_id, units, run_limit)
                _reserve_provider_starts(room, daily_limit, units)

    def reserve_room_voice(room):
        try:
            _reserve_provider_starts(room, daily_limit, 1)
        except HTTPException as error:
            if error.status_code == 429:
                return False
            raise
        return True

    app.mount("/", create_app(store, model=model, transcribe=None if transcribe is configured_transcriber else transcribe,
                              speech=speech, score_turn=score_turn, followup_delay=0, demo_access=room_access,
                              reserve_voice=reserve_room_voice, teammate_voices=teammate_voices,
                              connectors=lambda room, workspace_id: build_demo_registry(room, workspace_id)
                              if workspace_id else None))
    return app


def record_fixture_blocker(store, room_id, title, speaker, quote):
    return record_fixture_note(store, room_id, title, speaker, quote, kind="blocker")


def record_fixture_note(store, room_id, title, speaker, quote, *, kind):
    event_id = str(uuid4())
    with store.turn(room_id) as room:
        person = next(person for person in room.details()[0] if person["name"] == speaker)
        room.append(event_id, person["id"], speaker, "chat", quote)
        note_id = room.add_note(event_id, kind, title)
    return dashboard_item_id(room_id, note_id)


def demo_room_ids(store, demo_id):
    room_ids = {meeting["title"]: meeting["id"] for meeting in store.workspace_meetings(demo_id)}
    if REVIEW not in room_ids or APPROVALS not in room_ids:
        raise HTTPException(404, "Demo run not found. Start a new run to continue.")
    return room_ids


MAX_NAME = 40
MAX_PARTICIPANTS = 12
RESERVED_NAMES = {"sabha", "sabha ai", "sabha-ai"}


class JoinRequest(BaseModel):
    name: str


def demo_state(store, demo_id):
    room_ids = demo_room_ids(store, demo_id)
    board = WorkspaceDashboard(store, demo_id)
    review = store.workspace_meeting(demo_id, room_ids[REVIEW])
    records = DemoRecords(store, demo_id)
    records.bootstrap(review["created_at"])
    with store.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if store.postgres_dsn else "BEGIN")
        items = board.items(db, include_evidence=True)
        edges = store.execute(db, f"""SELECT blocker_id, waits_for_id FROM {board.dependencies}
            WHERE workspace_id = ? ORDER BY blocker_id, waits_for_id""", (demo_id,)).fetchall()
        ticket_records = records.tickets(db)
        people = records.people(db)
    tasks, approvals = [], []
    for item in sorted(items.values(), key=lambda item: (item["created_at"], item["id"])):
        if item["kind"] != "blocker" or not item["event_id"]:
            continue
        group = approvals if item["room_id"] == room_ids[APPROVALS] else tasks
        group.append({
            "id": item["id"], "title": item["body"], "room_id": item["room_id"],
            "event_id": item["event_id"], "speaker": item["speaker"],
            "quote": item["quote"], "resolved_at": item["marked_at"],
        })
    state = {
        "tasks": tasks, "approvals": approvals,
        "edges": [{"task_id": task, "approval_id": approval} for task, approval in edges],
        "followups": review["followups"],
        "room_id": room_ids.get(LIVE_ROOM, room_ids[REVIEW]),
        "people": people,
    }
    project_blocker_status(state)
    state["tickets"] = demo_tickets(demo_id, state, ticket_records, room_ids[REVIEW])
    return state


def question_state(store, demo_id):
    state = demo_state(store, demo_id)
    state["workspace_url"] = f"/admin?run={demo_id}"
    state["updates"] = updates = []
    for entry in store.workspace_meetings(demo_id)[:4]:
        meeting = store.workspace_meeting(demo_id, entry["id"])
        for message in [item for item in meeting["messages"] if item["participant_id"]][-8:]:
            updates.append({"id": message["id"], "event_id": message["id"], "room_id": entry["id"],
                            "title": entry["title"], "speaker": message["speaker"],
                            "quote": message["body"][:500], "created_at": message["created_at"]})
    return state


app = create_demo_app()
