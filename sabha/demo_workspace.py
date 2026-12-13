"""Fictional workspace records and admin endpoints for the competition demo."""

from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, HTTPException

from sabha.admin import BlockerDependency, DashboardMarker, WorkspaceSettings
from sabha.storage.dashboard import DashboardItemNotFound, DependencyCycle, PendingDependencies, WorkspaceDashboard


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


def demo_tickets(demo_id, state, created_at, review_room_id):
    approvals = {item["title"]: item for item in state["approvals"]}
    tasks = {item["title"]: item for item in state["tasks"] if item["room_id"] == review_room_id}
    tickets = []
    for key, title, owner, status, description in TICKETS:
        blocker = tasks.get(title) or approvals.get(title)
        if blocker:
            status = {"waiting": "Blocked", "resolved": "Resolved", "ready_to_recheck": "Ready to verify"}.get(
                blocker["status"], status,
            )
        tickets.append({"id": key, "key": key, "title": title, "owner": owner, "status": status,
                        "description": description, "quote": description, "created_at": created_at,
                        "task_id": blocker["id"] if blocker else None,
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
