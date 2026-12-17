# Codex session log

Add one row for every Codex session that changes or reviews this repository. Fill the settings columns from the run header the CLI prints at the start of a session. Write `unknown` when the header is not available, and do not fill a value in later from memory.

| Date | Task | Surface and version | Model | Reasoning effort | Why this setting | Commits or output | Verification |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-17 | Read-only review of the v0.2.0 claims, links and highest-risk code paths | CLI 0.174.0, `codex exec`, read-only sandbox. Started from a Claude Code session, which wrote the prompt. | `gpt-6.2-sol` | high | The review follows each claim across the docs, code, tests and CI and looks for paths the tests never reach. | [Run record](codex-runs/2026-12-17-review.md) | Confirmed the 67 Python and 6 JavaScript test counts. Reported four groups of overstated claims, stale links and three high-risk problems. Nothing was edited. |
| 2026-12-17 | Offline verification of the v0.2.0 snapshot in an isolated copy | CLI 0.174.0, `codex exec`, workspace-write sandbox. Started from a Claude Code session, which wrote the prompt. | `gpt-6.2-sol` | medium | The task is a fixed list of commands with expected results and needs no design judgment. | [Run record](codex-runs/2026-12-17-verify.md) | 60 passed and 7 skipped, and 6 of 6 JavaScript tests passed. Uvicorn could not bind a port in the sandbox, so the approval and isolation checks ran in process and passed. |
| 2026-12-17 | Fix the stale links the review found in the development evidence | CLI 0.174.0, `codex exec`, workspace-write sandbox. Started from a Claude Code session, which wrote the prompt, checked the diff and committed. | `gpt-6.2-sol` | medium | A mechanical edit against a written list, with each target checked against the source. | [Run record](codex-runs/2026-12-17-link-fixes.md) · commit `f8fbbbc` | Only link targets changed. Spot-checked the new line numbers and the anchor. 60 passed and 7 skipped afterwards. |

Notes for each row:

- **Task.** One sentence. Name the files or the behavior that was in scope.
- **Surface and version.** For example, CLI with the version shown in the header, or the desktop app.
- **Why this setting.** Say what the task needed. Read-only review across several modules and a mechanical edit call for different effort.
- **Commits or output.** Link the commits a session produced, or the review text it returned. Keep the raw run header or a screenshot of it with the session's output.
- **Verification.** The command run, and its result. Record a failing result as it was.
- **Runtime models.** Models that Sabha AI itself calls while running, such as Sarvam or OpenAI models, belong in [the development evidence](development-evidence.md), separate from this log.
