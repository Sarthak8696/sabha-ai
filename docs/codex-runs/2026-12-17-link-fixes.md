# Documentation link fixes from the review

Run header copied from the Codex CLI output. Local paths are shortened to `<repo>`, `<venv>` and `<export of v0.2.0>`.

```text
OpenAI Codex v0.174.0
--------
workdir: <repo>
model: gpt-6.2-sol
provider: openai
approval: on-request
sandbox: workspace-write [workdir, /tmp, $TMPDIR]
reasoning effort: medium
reasoning summaries: none
session id: 01a283d5-9c16-7fc2-81e0-21c8b5f7c859
--------
```

## Prompt

```text
An independent review of this repository (Sabha AI v0.2.0) found documentation link problems in docs/development-evidence.md. Fix only these. Do not change any claim, number or sentence meaning.

1. Line 45 links to #independent-review-findings. The heading's anchor is #independent-review-findings-on-v010. Correct the link.
2. Lines 18 and 32 link to code by line. The review says the current targets are sabha/demo.py:28 and :130, sabha/demo_workspace.py:36, and tests/test_demo_voice.py:138 and :404. Open each target and confirm the line really holds what the link text describes. Use the true current line where the review's number is off.
3. Lines 94 to 98 describe the v0.1.0 snapshot but link to the current tree, so the line numbers drifted. Re-point those links at the v0.1.0 tag on GitHub, in the form https://github.com/Sarthak8696/sabha-ai/blob/v0.1.0/<path>#L<line>. Confirm each line with `git show v0.1.0:<path>` before you use it.

Afterwards run the Python tests with <venv>/bin/python -m pytest -q -p no:cacheprovider to confirm nothing broke. Do not commit. Report each change as before and after, in under 250 words.
```

## Report

The text below is the session's final message, unedited apart from the path shortening.

Updated only the requested links in [docs/development-evidence.md](<repo>/docs/development-evidence.md). Verified the current targets in the working tree and each historical target with `git show v0.1.0:<path>`.

| Doc line | Before → After |
|---|---|
| 18 | `sabha/demo.py#L27` → `#L28` for the transcript and `#L130` for dependency seeding |
| 18 | `sabha/demo_workspace.py#L25` → `#L36` for the ticket view |
| 32 | `tests/test_demo_voice.py#L67` → `#L404` for workspace scope and `#L138` for speech scope |
| 45 | `#independent-review-findings` → `#independent-review-findings-on-v010` |

Each historical target changed from `../` to `https://github.com/Sarthak8696/sabha-ai/blob/v0.1.0/`.

| Doc line | Before → After |
|---|---|
| 94 | `sabha/demo_voice.py#L132` → tagged `#L132` |
| 95 | `sabha/demo_workspace.py#L25` → tagged `#L25`; `sabha/demo_voice.py#L132` → tagged `#L132` |
| 96 | `sabha/demo_voice.py#L158` → tagged `#L158`; `sabha/web_assets/admin-meetings.js#L85` → tagged `#L85` |
| 97 | `sabha/web_assets/admin-dashboard.js#L32` → tagged `#L38`; `#L115` → tagged `#L115` |
| 98 | `sabha/demo.py#L132` → tagged `#L144`; `#L169` → tagged `#L198` |

The requested pytest command exited successfully with **60 passed, 7 skipped, and 14 subtests passed**. Changes are uncommitted.
