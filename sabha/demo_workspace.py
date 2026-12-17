"""Fictional workspace records and admin endpoints for the competition demo."""

from collections import defaultdict
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from sabha.admin import BlockerDependency, DashboardMarker, EnableConnector, Identifier, WorkspaceSettings
from sabha.storage.dashboard import DashboardItemNotFound, DependencyCycle, PendingDependencies, WorkspaceDashboard
from sabha.storage.demo_records import DemoRecords, PersonNotFound, ReportingCycle


class ReportingLine(BaseModel):
    manager_id: str | None


def project_blocker_status(state):
    records = {item["id"]: item for item in (*state["tasks"], *state["approvals"])}
    dependencies = defaultdict(list)
    for edge in state["edges"]:
        if edge["approval_id"] in records:
            dependencies[edge["task_id"]].append(edge["approval_id"])
    for item in records.values():
        linked = dependencies[item["id"]]
        pending = [item_id for item_id in linked if not records[item_id]["resolved_at"]]
        if pending:
            status = "waiting"
        elif item["resolved_at"]:
            status = "resolved"
        else:
            status = "ready_to_recheck" if linked else "open"
        item.update(status=status, waiting_for=pending, dependency_ids=linked)


def demo_tickets(demo_id, state, ticket_records, review_room_id):
    approvals = {item["title"]: item for item in state["approvals"]}
    tasks = {item["title"]: item for item in state["tasks"] if item["room_id"] == review_room_id}
    tickets = []
    for ticket in ticket_records:
        key, title, status = ticket["key"], ticket["title"], ticket["status"]
        blocker = tasks.get(title) or approvals.get(title)
        if blocker:
            status = {"waiting": "Blocked", "resolved": "Resolved", "ready_to_recheck": "Ready to verify"}.get(
                blocker["status"], status,
            )
        tickets.append({**ticket, "id": key, "status": status, "quote": ticket["description"],
                        "task_id": blocker["id"] if blocker else None,
                        "url": f"/admin?run={demo_id}&ticket={quote(key, safe='')}#tickets"})
    return tickets


def demo_workspace_routes(store, read_state, voice_config):
    router = APIRouter(prefix="/api/demos/{demo_id}/workspace")

    @router.get("")
    def workspace(demo_id: UUID):
        state = read_state(store, str(demo_id))
        return {"id": str(demo_id), "name": "Demo workspace", "role": "Fictional workspace",
                "settings": WorkspaceSettings(**voice_config), "room_id": state["room_id"]}

    @router.get("/dashboard")
    def dashboard(demo_id: UUID):
        read_state(store, str(demo_id))
        return WorkspaceDashboard(store, demo_id).read()

    @router.get("/tickets")
    def tickets(demo_id: UUID):
        state = read_state(store, str(demo_id))
        return state["tickets"]

    @router.get("/connectors")
    def connectors(demo_id: UUID):
        read_state(store, str(demo_id))
        with store.connect() as db:
            return DemoRecords(store, str(demo_id)).connectors(db)

    @router.put("/connectors/{name}/enabled", status_code=204)
    def set_connector(demo_id: UUID, name: Identifier, setting: EnableConnector):
        read_state(store, str(demo_id))
        if not DemoRecords(store, str(demo_id)).set_connector_enabled(name, setting.enabled):
            raise HTTPException(404, "Connector not found in this workspace.")

    @router.get("/people")
    def people(demo_id: UUID):
        return read_state(store, str(demo_id))["people"]

    @router.put("/people/{person_id}/manager", status_code=204)
    def set_manager(demo_id: UUID, person_id: str, line: ReportingLine):
        read_state(store, str(demo_id))
        try:
            DemoRecords(store, str(demo_id)).set_manager(person_id, line.manager_id)
        except PersonNotFound:
            raise HTTPException(404, "Person not found in this workspace.") from None
        except ReportingCycle as error:
            raise HTTPException(409, str(error)) from None

    @router.get("/meetings")
    def meetings(demo_id: UUID):
        read_state(store, str(demo_id))
        return store.workspace_meetings(str(demo_id))

    @router.get("/meetings/{room_id}")
    def meeting(demo_id: UUID, room_id: UUID):
        return store.workspace_meeting(str(demo_id), str(room_id))

    @router.put("/dashboard/items/{item_id}", status_code=204)
    def mark_item(demo_id: UUID, item_id: UUID, marker: DashboardMarker):
        read_state(store, str(demo_id))
        try:
            WorkspaceDashboard(store, demo_id).mark(item_id, marker.marked, require_clear_dependencies=True)
        except DashboardItemNotFound:
            raise HTTPException(404, "Workspace item not found.") from None
        except PendingDependencies:
            raise HTTPException(409, "Resolve this blocker's open prerequisites first.") from None

    @router.put("/dashboard/dependencies/{blocker_id}/{waits_for_id}", status_code=204)
    def link_blockers(demo_id: UUID, blocker_id: UUID, waits_for_id: UUID, link: BlockerDependency):
        read_state(store, str(demo_id))
        try:
            WorkspaceDashboard(store, demo_id).set_dependency(blocker_id, waits_for_id, link.linked)
        except DashboardItemNotFound:
            raise HTTPException(404, "Both blockers must be open in this workspace.") from None
        except DependencyCycle as error:
            raise HTTPException(409, str(error)) from None

    return router
