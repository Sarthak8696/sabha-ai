"""Meeting note-taking skill."""

from sabha.agent import STRING, Tool, schema


class MeetingNotes:
    def __init__(self, room, event_id, *, on_save=None):
        self.room = room
        self.event_id = event_id
        self.on_save = on_save

    def tools(self):
        return [Tool(
            "save_meeting_note",
            "Save a requested note or blocker from the current turn or recent transcript. "
            "Save one item per call. If the information is missing or ambiguous, ask the speaker. "
            "A note-taking request does not advance the standup.",
            schema({"kind": {"type": "string", "enum": ["note", "blocker"]}, "body": STRING},
                   "kind", "body"),
            self.save,
        )]

    def save(self, context, kind, body):
        if kind not in ("note", "blocker") or not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000:
            raise ValueError("Invalid meeting note")
        body = body.strip()
        self.room.add_note(self.event_id, kind, body)
        if self.on_save is not None:
            self.on_save(context)
        return {"saved": True, "kind": kind, "body": body}


class Scratchpad:
    def __init__(self, room):
        self.room = room

    def tools(self):
        return [
            Tool("write_scratchpad", "Save or replace a useful internal working note under a short title. "
                 "Use it to remember decisions, open questions, or context for later turns in this room. "
                 "Use save_meeting_note for a note the participants want to see.",
                 schema({"title": STRING, "body": STRING}, "title", "body"), self.write),
            Tool("read_scratchpad", "Read an internal note by exact title, or list recent titles if omitted. "
                 "Use relevant facts without posting scratchpad contents verbatim.",
                 schema({"title": STRING}), self.read),
        ]

    def write(self, context, title, body):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError("Invalid scratchpad title")
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 4000:
            raise ValueError("Invalid scratchpad note")
        self.room.write_scratchpad(title.strip(), body.strip())
        return {"saved": True, "title": title.strip()}

    def read(self, context, title=None):
        if title is not None and not isinstance(title, str):
            raise ValueError("Invalid scratchpad title")
        return self.room.read_scratchpad(title.strip() if title is not None else None)
