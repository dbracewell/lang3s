status: approved
approved_by: David Bracewell
approved_hash: 23e2af58cb86f85a2bd5c05e7f9d4c9fbf80ffac3e2ea6be7cdd9ecbce3710f8

# 027-sse-session-lifecycle Live event streams end when the session ends and back off on reconnect
Depends on: none

## User story
As a Lang3s user, I want my live event stream to stop when I log out, my session is revoked, or I'm banned, and to reconnect politely, so that nobody else at my browser sees my events and the server isn't flooded with retries.

## Acceptance criteria
- [ ] `routes/api/stream/+server.ts` re-checks the session at least every 60 seconds and closes the stream when the session is gone, revoked, or the user is banned. No further events are sent for that user.
- [ ] After a logout in any tab, the shared SSE worker closes its EventSource and opens a new one only when a signed-in tab asks for it. Events for the old user are never delivered to a tab of a different user.
- [ ] On connection errors, the worker and `sse-client.svelte.ts` reconnect with exponential backoff starting at 2 seconds and capped at 60 seconds, with jitter, and reset the delay after a successful connection.
- [ ] A 401 or 403 from the stream stops reconnecting until a new login. A 503 (at capacity) uses the backoff.
- [ ] Worker ports whose tabs closed without sending `unload` are removed, and the EventSource closes when no ports remain.
- [ ] Frontend tests cover each criterion above with fake timers.

## Out of scope
- Changing the event types or payloads.
- Replacing SSE with WebSockets.
