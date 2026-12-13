"""Fictional workspace records and admin endpoints for the competition demo."""

from uuid import UUID

from fastapi import APIRouter, HTTPException

from sabha.admin import DashboardMarker, WorkspaceSettings
from sabha.storage.dashboard import DashboardItemNotFound, WorkspaceDashboard


TICKETS = (
    ("REL-218", "Checkout rollout", "Priya", "Blocked", "The build passed preliminary checks. Once staging access is marked resolved, Priya should run the staging rollout verification and record the outcome before confirming the rollout."),
    ("PLAT-71", "Staging access", "Lee", "In progress", "Platform is waiting on approval for the staging service account."),
    ("PAY-104", "Payments smoke test", "Lee", "Blocked", "The test is ready to run once Security signs off."),
    ("SEC-56", "Security sign-off", "Priya", "In review", "Review the sandbox test permissions before running the Payments smoke test."),
    ("SEARCH-32", "Search latency regression", "Priya", "Done", "Staging search p95 fell from 900 ms to 230 ms after restoring query caching. Production rollout has no recorded date."),
    ("SUP-19", "Support handoff", "Lee", "In progress", "Lee is drafting the support checklist. Priya will review it after the Checkout rollout is confirmed."),
)
VERIFICATION_STEPS = {
    "REL-218": "Run the Checkout staging verification and record the outcome.",
    "PAY-104": "Run the Payments smoke test and record the outcome.",
}


def demo_tickets(demo_id, state, created_at):
    approvals = {item["title"]: item for item in state["approvals"]}
    tasks = {item["title"]: item for item in state["tasks"]}
    markers = {item["id"]: bool(item["resolved_at"]) for item in approvals.values()}
    tickets = []
    for key, title, owner, status, description in TICKETS:
        if title in approvals and approvals[title]["resolved_at"]:
            status = "Resolved"
        elif title in tasks:
            task = tasks[title]
            links = [edge["approval_id"] for edge in state["edges"] if edge["task_id"] == task["id"]]
            if task["resolved_at"]:
                status = "Resolved"
            elif links and all(markers.get(item) for item in links):
                status = "Ready to verify"
        tickets.append({"id": key, "key": key, "title": title, "owner": owner, "status": status,
                        "description": description, "quote": description, "created_at": created_at,
                        "task_id": tasks[title]["id"] if title in tasks else None,
                        "verification_step": VERIFICATION_STEPS.get(key),
                        "url": f"/admin?run={demo_id}&ticket={key}#overview"})
    return tickets


def demo_workspace_routes(store, read_state, voice_config):
    router = APIRouter(prefix="/api/demos/{demo_id}/workspace")

    @router.get("")
    def workspace(demo_id: UUID):
        state = read_state(store, str(demo_id))
        return {"id": str(demo_id), "name": "Launch workspace", "role": "Fictional workspace",
                "settings": WorkspaceSettings(**voice_config), "room_id": state["room_id"]}

    @router.get("/dashboard")
    def dashboard(demo_id: UUID):
        read_state(store, str(demo_id))
        return WorkspaceDashboard(store, demo_id).read()

    @router.get("/tickets")
    def tickets(demo_id: UUID):
        state = read_state(store, str(demo_id))
        return state["tickets"]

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
            WorkspaceDashboard(store, demo_id).mark(item_id, marker.marked)
        except DashboardItemNotFound:
            raise HTTPException(404, "Workspace item not found.") from None

    return router
