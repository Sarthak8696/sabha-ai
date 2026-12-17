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
