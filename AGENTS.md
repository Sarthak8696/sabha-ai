# Working on Sabha AI

- Use **Sabha AI** as the product and assistant name in all user-facing text and examples.
- Accept **Sabha** and **Sabha AI** as forms of address. Use contextual intent to distinguish direct requests from ordinary mentions.
- Build and verify one end-to-end workflow at a time. Start with the browser ticket flow and a separate Teams transport proof.
- Enable spoken replies by default in the browser demo and keep a chat-only toggle. Running a standup and choosing an output mode are independent choices.
- In Facilitator mode, open the meeting and call on each present participant by name. Move to the next participant after quiet and keep missing updates open. Keep openings and handoffs brief, and recap only on request. In Transcribe mode, save the conversation and relevant notes without public replies.
- Default to Sarvam for the agent loop, transcription, and speech output. Keep the provider choices independently configurable.
- Keep assistant replies calm and direct. Use one short sentence for routine confirmations, ask follow-ups only when needed, and offer actions only when an available tool can perform them.
- Check whether a request is directed at Sabha AI. Ask for clarification when the referenced topic is ambiguous. Show the conversation excerpt behind each draft.
- Require approval before creating an issue. Make approval safe to retry.
- Use fictional meeting data in public demos and tests. Keep credentials and private meeting data out of the repository and Evidence Pack.
- Record lifecycle decisions, verification results, and the Codex model and reasoning effort when known. Add a row to [the Codex session log](docs/codex-session-log.md) for every session, copying the settings from the run header and writing `unknown` when it is not shown. Record Sabha AI runtime model evaluations separately.
- Maintain [the design checklist](docs/design-checklist.md) as requirements evolve. Check off an item once its behavior has been verified.
- Update [the architecture document](docs/architecture.md), including the affected Mermaid diagrams, in the same change as any new module boundary, data flow, provider default, or persistence change. Describe planned components in the design checklist.
