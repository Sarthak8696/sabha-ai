export const LIVE_REPLY_TYPE = "application/x-ndjson";

export async function* voiceEvents(response) {
  const decoder = new TextDecoder();
  const reader = response.body.getReader();
  let pending = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split("\n");
      pending = lines.pop();
      for (const line of lines) if (line) yield JSON.parse(line);
    }
    if (pending.trim()) throw new Error("The reply was interrupted. Try again.");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
