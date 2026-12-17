"""Standup is an attachable skill with its own product state."""

from sabha.agent import STRING, Tool, schema


def normalize(text):
    return " ".join(text.casefold().split()).strip(" .!?,")


class Standup:
    def __init__(self, store, *, event_id=None):
        self.store = store
        self.event_id = event_id

    def tools(self):
        return [
            Tool("standup_start", "Only call when someone explicitly asks to begin or facilitate a round "
                 "of updates. A status update or blocker alone does not authorize this. Returns the first speaker.",
                 schema({}), self.start),
            Tool("standup_update", "Record the current speaker's update and blocker. "
                 "If the result has current_speaker, call on only that person. "
                 "If complete is true, close briefly. Only recap the updates if someone asks.",
                 schema({"update": STRING, "blocker": {"type": "string",
                         "description": "What prevents progress, including a dependency the speaker says "
                                        "they are waiting on. Omit if there are no blockers."}}, "update"),
                 self.update),
            Tool("standup_end", "End the standup and retrieve all recorded updates.",
                 schema({}), self.end),
        ]

    def start(self, context):
        def change(state):
            if state and state["active"]:
                return None, {"current_speaker": state["remaining"][0], "already_active": True}
            if not context.participants:
                return None, {"error": "No participants are available"}
            state = {"active": True, "remaining": list(dict.fromkeys(context.participants)), "updates": []}
            return state, {"current_speaker": state["remaining"][0]}
        return self.store.change_standup(context.session, change)

    def update(self, context, update, blocker=""):
        blocker = (blocker or "").strip()  # models send null for "no blocker"
        if blocker.lower().rstrip(".! ") in {"no blockers", "no blocker", "none", "n/a"}:
            blocker = ""
        ignored = None
        if blocker and context.utterance and normalize(blocker) not in normalize(context.utterance):
            blocker, ignored = "", "The blocker was not a quote from the speaker's latest message, so it was not saved."
        elif blocker and normalize(blocker) in map(normalize, self.store.open_blocker_titles()):
            blocker, ignored = "", "That blocker is already open in this workspace, so it was not saved again."

        def change(state):
            if not state or not state["active"]:
                return None, {"error": "No active standup"}
            expected = state["remaining"] if state.get("waiting") else state["remaining"][:1]
            if context.speaker not in expected:
                return None, {"error": "Waiting for " + state["remaining"][0]}
            state["remaining"].remove(context.speaker)
            state.pop("waiting", None)
            state.pop("idle_attempts", None)
            state.pop("held_for_update", None)
            entry = {"speaker": context.speaker, "update": update, "blocker": blocker}
            if blocker and self.event_id:
                self.store.add_note(self.event_id, "blocker", blocker)
                entry["blocker_event_id"] = self.event_id
            state["updates"].append(entry)
            state["active"] = bool(state["remaining"])
            result = ({"current_speaker": state["remaining"][0]} if state["active"]
                      else {"complete": True, "updates": state["updates"]})
            if ignored:
                result["blocker_ignored"] = ignored
            return state, result
        return self.store.change_standup(context.session, change)

    def hold_for_update(self, context):
        def change(state):
            if not state or not state["active"] or state["remaining"][0] != context.speaker:
                return None, False
            if state.get("held_for_update"):
                return None, True
            state["held_for_update"] = True
            return state, True

        return self.store.change_standup(context.session, change)

    def on_silence(self, session):
        def change(state):
            if not state or not state["active"] or state.get("waiting") or state.get("held_for_update"):
                return None, None
            name = state["remaining"][0]
            attempts = state.setdefault("idle_attempts", {})
            attempts[name] = 1
            remaining = state["remaining"]
            next_index = next((i for i, person in enumerate(remaining[1:], 1)
                               if person not in attempts), None)
            if next_index is None:
                state["waiting"] = True
                return state, {"waiting": remaining.copy()}
            state["remaining"] = remaining[next_index:] + remaining[:next_index]
            return state, {"current_speaker": state["remaining"][0]}

        return self.store.change_standup(session, change)

    def end(self, context):
        def change(state):
            if not state:
                return None, {"error": "No standup in this session"}
            state["active"] = False
            state.pop("held_for_update", None)
            return state, {"updates": state["updates"], "skipped": state["remaining"]}
        return self.store.change_standup(context.session, change)
