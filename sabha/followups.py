"""Extract blockers and deliver due follow-ups independently of the browser."""

import logging
from datetime import datetime, timedelta, timezone

from sabha.blocker_extraction import extract_blocker_changes
from sabha.storage.dependency_followups import publish_dependency_followups
from sabha.storage.followups import FollowupStore


logger = logging.getLogger(__name__)


def utc_now():
    return datetime.now(timezone.utc)


class FollowupWorker:
    def __init__(self, rooms, model, delay_seconds, clock=utc_now):
        self.store = FollowupStore(rooms)
        self.model = model
        self.delay = timedelta(seconds=delay_seconds)
        self.clock = clock

    def enqueue(self, room, event_id):
        self.store.enqueue(room, event_id, self.clock(), self.delay)

    def tick(self):
        for room_id, event_id in self.store.ready_turns(self.clock()):
            context = self.store.context(room_id, event_id)
            if context is None:
                continue
            utterance, recent, open_blockers, attempts = context
            try:
                changes = extract_blocker_changes(self.model(), utterance, recent, open_blockers)
            except Exception as error:
                logger.warning("Blocker extraction attempt %s failed (%s)", attempts + 1, type(error).__name__)
                self.store.retry(room_id, event_id, attempts, self.clock())
                continue
            self.store.finish(room_id, event_id, changes, self.clock())
        now = self.clock()
        publish_dependency_followups(self.store.rooms, now)
        for room_id, note_id in self.store.due_blockers(now):
            self.store.deliver(room_id, note_id, now)
