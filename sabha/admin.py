"""Tenant-scoped workspace administration for the private beta."""

from contextlib import contextmanager
from hashlib import sha256
from os import environ
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import URLError
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, field_validator

from sabha.connectors.registry import ConnectorRegistration, build_jira
from sabha.storage.dashboard import DashboardItemNotFound, DependencyCycle, WorkspaceDashboard


COOKIE = "sabha_admin"
ROOM_COOKIE = "sabha_workspace"
ASSET = Path(__file__).with_name("web_assets") / "admin.html"
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
ToolName = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")]
MeetingTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Login(BaseModel):
    token: str = Field(min_length=43, max_length=43)


class MeetingDefaults(BaseModel):
    agent_provider: Literal["sarvam", "openai"] = "sarvam"
    transcription_provider: Literal["sarvam", "openai"] = "sarvam"
    speech_provider: Literal["sarvam", "openai", "elevenlabs"] = "sarvam"
    meeting_mode: Literal["facilitator", "transcribe"] = "facilitator"


class EntraDraft(BaseModel):
    entra_tenant_id: UUID | None = None


class WorkspaceSettings(MeetingDefaults, EntraDraft):
    pass


class DashboardMarker(BaseModel):
    marked: bool


class BlockerDependency(BaseModel):
    linked: bool


class ConnectorDraft(BaseModel):
    name: Identifier
    kind: Identifier
    description: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=1, max_length=40)
    url: str = Field(max_length=500)
    allowed_tools: list[ToolName] = Field(default_factory=list, max_length=30)


class EnableConnector(BaseModel):
    enabled: bool


class NewMeeting(BaseModel):
    title: MeetingTitle


class TeamsInvite(NewMeeting):
    starts_at: AwareDatetime
    join_url: str = Field(max_length=2400)

    @field_validator("join_url")
    @classmethod
    def teams_link(cls, value):
        url = urlsplit(value)
        if (any(character.isspace() for character in value) or "\\" in value
                or url.scheme != "https" or url.hostname not in {"teams.microsoft.com", "teams.live.com"}
                or url.username is not None or url.port not in {None, 443}
                or not url.path.startswith(("/l/meetup-join/", "/meet/"))):
            raise ValueError("Enter an official Microsoft Teams meeting link.")
        return value


def session_hash(token):
    return sha256(token.encode()).digest()


def admin_routes(control, rooms, *, allow_local_http=False):
    router = APIRouter()

    def repository():
        if control is None:
            raise HTTPException(503, "Workspace administration needs SABHA_CONTROL_DSN on the server.")
        return control

    def login_required(token):
        if not token or len(token) != 43:
            raise HTTPException(401, "Enter a valid workspace access code.")
        return session_hash(token)

    def allow_http(request):
        return allow_local_http and request.url.hostname in {"localhost", "127.0.0.1", "::1"}

    def set_room_cookie(request, response, token):
        if request.url.scheme == "https" or allow_http(request):
            response.set_cookie(ROOM_COOKIE, token, httponly=True, secure=request.url.scheme == "https",
                                samesite="strict", path="/api/rooms", max_age=8 * 3600)

    @contextmanager
    def workspace(account_id, token):
        db = repository()
        digest = login_required(token)
        with db.connect() as connection:
            if not db.admin_account(connection, digest, account_id):
                raise HTTPException(404, "Workspace not found.")
            yield db, connection

    @router.get("/admin", include_in_schema=False)
    def admin_page():
        return FileResponse(ASSET, headers={"Cache-Control": "no-cache"})

    @router.post("/api/admin/session", status_code=204)
    def login(form: Login, request: Request, response: Response):
        db = repository()
        if request.url.scheme != "https" and not allow_http(request):
            raise HTTPException(403, "Open workspace administration over HTTPS.")
        if not db.admin_workspaces(session_hash(form.token)):
            raise HTTPException(401, "This workspace access code is invalid or expired.")
        response.set_cookie(COOKIE, form.token, httponly=True, secure=request.url.scheme == "https",
                            samesite="strict", path="/api/admin", max_age=8 * 3600)
        set_room_cookie(request, response, form.token)
        response.headers["Cache-Control"] = "no-store"

    @router.delete("/api/admin/session", status_code=204)
    def logout(response: Response, sabha_admin: Annotated[str | None, Cookie()] = None):
        if sabha_admin and len(sabha_admin) == 43:
            repository().revoke_admin_session(session_hash(sabha_admin))
        response.delete_cookie(COOKIE, path="/api/admin")
        response.delete_cookie(ROOM_COOKIE, path="/api/rooms")

    @router.get("/api/admin/workspaces/{account_id}/meetings")
    def meeting_list(account_id: UUID, request: Request, response: Response,
                     sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            response.headers["Cache-Control"] = "no-store"
            set_room_cookie(request, response, sabha_admin)
            return rooms.workspace_meetings(str(account_id))

    @router.post("/api/admin/workspaces/{account_id}/meetings", status_code=201)
    def create_meeting(account_id: UUID, meeting: NewMeeting, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            return {"id": rooms.create(workspace_id=str(account_id), title=meeting.title)}

    @router.get("/api/admin/workspaces/{account_id}/meetings/{room_id}")
    def meeting_details(account_id: UUID, room_id: UUID, response: Response,
                        sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            response.headers["Cache-Control"] = "no-store"
            return rooms.workspace_meeting(str(account_id), str(room_id))

    @router.get("/api/admin/workspaces/{account_id}/dashboard")
    def read_dashboard(account_id: UUID, response: Response,
                       sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            response.headers["Cache-Control"] = "no-store"
            return WorkspaceDashboard(rooms, account_id).read()

    @router.put("/api/admin/workspaces/{account_id}/dashboard/items/{item_id}", status_code=204)
    def mark_dashboard_item(account_id: UUID, item_id: UUID, marker: DashboardMarker,
                            sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            try:
                WorkspaceDashboard(rooms, account_id).mark(item_id, marker.marked)
            except DashboardItemNotFound:
                raise HTTPException(404, "Dashboard item not found.") from None

    @router.put("/api/admin/workspaces/{account_id}/dashboard/dependencies/{blocker_id}/{waits_for_id}", status_code=204)
    def set_blocker_dependency(account_id: UUID, blocker_id: UUID, waits_for_id: UUID, dependency: BlockerDependency,
                               sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin):
            if blocker_id == waits_for_id:
                raise HTTPException(422, "Choose two different blockers.")
            try:
                WorkspaceDashboard(rooms, account_id).set_dependency(blocker_id, waits_for_id, dependency.linked)
            except DashboardItemNotFound:
                raise HTTPException(404, "Both blockers must be open in this workspace.") from None
            except DependencyCycle as error:
                raise HTTPException(409, str(error)) from None

    @router.get("/api/admin/workspaces/{account_id}/dashboard/tickets/{name}")
    def recent_tickets(account_id: UUID, name: Identifier, response: Response,
                       sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            entry = db.dashboard_jira(connection, account_id, name)
        if entry is None:
            raise HTTPException(404, "Enable an approved Jira connector in this workspace.")
        url, description, version, credentials = entry
        try:
            registration = ConnectorRegistration(name=name, kind="jira", enabled=True,
                                                 url=url, description=description, version=version)
            jira = build_jira(registration, {"credentials": credentials}, environ)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(503, "Check the Jira connector configuration and credentials.") from None
        try:
            issues = jira.recent_issues()
        except (URLError, TimeoutError, ValueError, KeyError, TypeError):
            raise HTTPException(502, "Couldn’t load recent Jira tickets. Try again.") from None
        response.headers["Cache-Control"] = "no-store"
        return issues

    @router.get("/api/admin/workspaces/{account_id}/teams-invites")
    def teams_invites(account_id: UUID, response: Response, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            response.headers["Cache-Control"] = "no-store"
            return db.teams_invites(connection, account_id)

    @router.post("/api/admin/workspaces/{account_id}/teams-invites", status_code=204)
    def save_invite(account_id: UUID, invite: TeamsInvite, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            db.put_teams_invite(connection, account_id, uuid4(), invite.model_dump())

    @router.delete("/api/admin/workspaces/{account_id}/teams-invites/{invite_id}", status_code=204)
    def remove_invite(account_id: UUID, invite_id: UUID, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            if not db.remove_teams_invite(connection, account_id, invite_id):
                raise HTTPException(404, "Invitation not found.")

    @router.get("/api/admin/workspaces")
    def workspaces(response: Response, sabha_admin: Annotated[str | None, Cookie()] = None):
        rows = repository().admin_workspaces(login_required(sabha_admin))
        if not rows:
            raise HTTPException(401, "Sign in with a current workspace access code.")
        response.headers["Cache-Control"] = "no-store"
        return rows

    @router.get("/api/admin/workspaces/{account_id}")
    def overview(account_id: UUID, response: Response, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            settings = db.workspace_settings(connection, account_id)
            response.headers["Cache-Control"] = "no-store"
            return {"settings": WorkspaceSettings.model_validate(settings or {}),
                    "connectors": db.admin_connectors(connection, account_id)}

    @router.put("/api/admin/workspaces/{account_id}/defaults", status_code=204)
    def save_defaults(account_id: UUID, settings: MeetingDefaults,
                      sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            db.put_meeting_defaults(connection, account_id, settings.model_dump())

    @router.put("/api/admin/workspaces/{account_id}/entra-draft", status_code=204)
    def save_entra_draft(account_id: UUID, draft: EntraDraft,
                         sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            db.put_entra_draft(connection, account_id, draft.entra_tenant_id)

    @router.put("/api/admin/workspaces/{account_id}/connector-drafts", status_code=204)
    def save_connector(account_id: UUID, draft: ConnectorDraft, sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            try:
                registration = ConnectorRegistration(**draft.model_dump(exclude={"allowed_tools"}))
                if not registration.url.startswith("https://"):
                    raise ValueError("Connector endpoints must use HTTPS.")
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if not db.put_connector_draft(connection, account_id, registration, draft.allowed_tools):
                raise HTTPException(409, "An operator manages the approved connector with this name.")

    @router.put("/api/admin/workspaces/{account_id}/connectors/{name}/enabled", status_code=204)
    def set_connector(account_id: UUID, name: Identifier, settings: EnableConnector,
                      sabha_admin: Annotated[str | None, Cookie()] = None):
        with workspace(account_id, sabha_admin) as (db, connection):
            if not db.set_connector_enabled(connection, account_id, name, settings.enabled):
                raise HTTPException(409, "This connector needs operator approval before it can be enabled.")

    return router
