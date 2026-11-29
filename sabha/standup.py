"""Standup is an attachable skill with its own product state."""

from sabha.agent import STRING, Tool, schema


class Standup:
    def __init__(self, store):
        self.store = store

    def tools(self):
        return [
            Tool("standup_start", "Start a standup on explicit request; returns the first speaker.",
                 schema({}), self.start),
            Tool("standup_update", "Record the current speaker's update and blocker. "
                 "If the result has current_speaker, call on only that person. "
                 "If complete is true, give the wrap-up from updates and end the round.",
                 schema({"update": STRING, "blocker": STRING}, "update"), self.update),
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
        def change(state):
            if not state or not state["active"]:
                return None, {"error": "No active standup"}
            if state["remaining"][0] != context.speaker:
                return None, {"error": "Waiting for " + state["remaining"][0]}
            state["remaining"].pop(0)
            state["updates"].append({"speaker": context.speaker, "update": update, "blocker": blocker})
            state["active"] = bool(state["remaining"])
            if state["active"]:
                return state, {"current_speaker": state["remaining"][0]}
            return state, {"complete": True, "updates": state["updates"]}
        return self.store.change_standup(context.session, change)

    def end(self, context):
        def change(state):
            if not state:
                return None, {"error": "No standup in this session"}
            state["active"] = False
            return state, {"updates": state["updates"], "skipped": state["remaining"]}
        return self.store.change_standup(context.session, change)
