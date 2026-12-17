import assert from "node:assert/strict";
import test from "node:test";

import { nextTeammateTurn, placeActions, spokenSince, trackerName } from "../sabha/web_assets/room-logic.mjs";

const line = (id, position, source, participant_id = null, speaker = "Someone") => ({ id, position, source, participant_id, speaker, body: id });
const ticket = (event_id, key) => ({ event_id, tool: "jira_create_issue", payload: { key, tracker: "jira" } });

test("a teammate is asked to speak only when the floor is theirs and this moment has not been tried", () => {
  const room = { floor: { participant_id: "maya", reason: "standup" }, messages: [line("a", 4, "agent")] };
  assert.deepEqual(nextTeammateTurn(room, new Set()), { participantId: "maya", key: "maya:4" });
  assert.equal(nextTeammateTurn({ ...room, floor: null }, new Set()), null);
  assert.equal(nextTeammateTurn(room, new Set(["maya:4"])), null);
  const later = { ...room, messages: [...room.messages, line("b", 5, "chat", "alex")] };
  assert.equal(nextTeammateTurn(later, new Set(["maya:4"])).key, "maya:5");
  assert.equal(nextTeammateTurn(undefined, new Set()), null);
  assert.deepEqual(nextTeammateTurn({ floor: { participant_id: "lee", reason: "asked" }, messages: [] }, new Set()),
    { participantId: "lee", key: "lee:0" });
});

test("an action card follows Sabha's reply to the message that caused it", () => {
  const messages = [line("e1", 1, "chat", "alex"), line("r1", 2, "agent"), line("e2", 3, "chat", "alex"), line("r2", 4, "agent")];
  const placed = placeActions(messages, [ticket("e1", "REL-300"), ticket("e2", "PLAT-12"), ticket("e1", "REL-301")]);
  assert.deepEqual([...placed.after.keys()], ["r1", "r2"]);
  assert.deepEqual(placed.after.get("r1").map(action => action.payload.key), ["REL-300", "REL-301"]);
  assert.deepEqual(placed.after.get("r2").map(action => action.payload.key), ["PLAT-12"]);
  assert.deepEqual(placed.loose, []);
});

test("an action card follows the request itself when Sabha stayed silent, and is never dropped", () => {
  const messages = [line("e1", 1, "chat", "alex"), line("t1", 2, "teammate", "maya", "Maya"), line("e2", 3, "chat", "alex")];
  const placed = placeActions(messages, [ticket("e1", "REL-300"), ticket("gone", "REL-9")]);
  assert.deepEqual([...placed.after.keys()], ["e1"]);
  assert.deepEqual(placed.loose.map(action => action.payload.key), ["REL-9"]);
  assert.equal(placeActions([], []).after.size, 0);
});

test("only Sabha and teammates with a voice are spoken, in order, and only the new ones", () => {
  const messages = [
    line("old", 1, "agent"), line("h", 2, "chat", "alex"), line("m", 3, "teammate", "maya"),
    line("p", 4, "teammate", "priya"), line("s", 5, "agent"),
  ];
  const room = { messages, voiced_participants: ["maya"] };
  assert.deepEqual(spokenSince(room, 1).map(entry => entry.id), ["m", "s"]);
  assert.deepEqual(spokenSince(room, 0).map(entry => entry.id), ["old", "m", "s"]);
  assert.deepEqual(spokenSince(room, 5), []);
  assert.deepEqual(spokenSince({ messages }, 0).map(entry => entry.id), ["old", "s"]);
  assert.deepEqual(spokenSince(undefined, 0), []);
});

test("trackers have readable names", () => {
  assert.equal(trackerName("jira"), "Jira");
  assert.equal(trackerName("gitlab"), "GitLab");
  assert.equal(trackerName("other"), "Other");
});
