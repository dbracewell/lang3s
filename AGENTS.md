# Project conventions

Replace this section with the project's real conventions. Keep it short.

## Stack
- Language and framework: <fill in>
- Test command: see workflow.env

## Rules for every agent
- Work only on the story branch the driver creates (story/<id>). Never commit to or merge into main.
- Never merge, approve, or force-push. Humans make those decisions through pull requests.
- Never set `status`, `approved_by`, or `approved_hash` in a story, and never edit a story once approved. Only a human runs `scripts/approve-story.sh`.
- Stories live in backlog/. Tests live in tests/. Handoff notes go in handoff/.
- Never edit test files to make them pass. If a test is wrong, say so in the handoff note.
- Follow existing patterns in the codebase before introducing new ones.

The full delivery process is in PROCESS.md. Read it before starting a story.

## Security baseline
- No secrets in code or config files. Use environment variables.
- Validate all input at trust boundaries.
- Use parameterized queries and escape output.
- Return generic error messages to clients.
