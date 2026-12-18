// The browser remembers one demo run and reopens it on every visit. A run only allows so many
// questions, so once it is used up, starting a new run is the only way to keep asking.
export const RUN_KEY = "sabhaDemoRun";

// The server tags each 429 with the limit it hit. A new run helps with the run's own limit,
// but not with the daily limit, which every run shares.
export const offersFreshRun = limit => limit === "run";

export function startFreshRun({ storage, navigate }) {
  try { storage.removeItem(RUN_KEY); } catch { /* Storage may be restricted; the page then starts a new run anyway. */ }
  navigate("/admin#ask");
}

// A run's room is unused until a meeting starts or anything is said in it.
const untouched = room => !room?.meeting && (room?.messages?.length ?? 0) === 0;

/**
 * Where "Open demo room" goes, so that each visit begins a new standup. The current run's room is kept while
 * nothing has happened in it, which also keeps the dashboard as the visitor left it. After that a new run is
 * started and remembered, so the dashboard follows the room. Reloading the room itself resumes it.
 * `request(path, options)` returns parsed JSON and throws on a failed response.
 */
export async function openStandupRoom({ run, roomId, request, storage, navigate }) {
  let target = { run, room: roomId };
  const current = await request(`/api/rooms/${roomId}?${new URLSearchParams({ demoRun: run })}`).catch(() => null);
  if (!current || !untouched(current)) {
    const created = await request("/api/demos", { method: "POST" });
    target = { run: created.id, room: created.room_id };
    try { storage.setItem(RUN_KEY, target.run); } catch { /* Storage may be restricted; the dashboard then starts its own run. */ }
  }
  navigate(`/?${new URLSearchParams({ room: target.room, demoRun: target.run })}`);
}
