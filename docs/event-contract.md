# Event dispatch contract (A1 baseline)

Status: characterization of current runtime behavior plus proposals for
maintainer approval. No runtime changes are part of this step. Exact behavior
is pinned by
`tests/unit/test_client.py::test_event_handler_does_not_block_reconnect_or_close`
and
`tests/unit/test_client.py::test_close_cancels_a_pending_disconnect_handler`.

## Current behavior

### Message and other incoming events

- `Client._emit()` creates an untracked task named `wapy-dispatch-event` that
  runs `router.dispatch(event)` and returns immediately. The processing loop
  does not wait for handlers.
- The task is not stored on `Client`; `close()` and `_shutdown()` do not cancel
  or await it. A slow handler can still be running after `close()` returns and
  after a reconnect.
- The `_track()` done callback only logs non-cancellation exceptions. Handler
  exceptions are already reported by `Router.dispatch()` through
  `router.on_error` or the logger.
- Exceptions raised by handlers do not stop the message processing loop.
- Within one `router.dispatch(event)` call, matching handlers run sequentially
  in registration order and each result is awaited before the next handler.
  Separate emitted events get separate tasks, so their handlers can run
  concurrently and have no completion-order guarantee.
- Each emitted event produces one dispatch attempt. In the characterization
  scenario a message received before a dropped connection is delivered once,
  and stays delivered once after reconnect; reconnect does not replay it.

### Connected and disconnected events

- `Client._serve_connected()` awaits
  `router.dispatch(ConnectedEvent(...))` directly inside the connection runner.
  `_ready` is set before this dispatch, so `connect()` can return before a
  connected handler finishes. The handler still blocks the following presence
  announcement and waits for the stream to close.
- `Client._connection_loop()` awaits `router.dispatch(DisconnectedEvent(...))`
  directly before deciding whether to reconnect and before the reconnect
  delay. A blocked disconnected handler delays reconnect and further connection
  attempts.
- Because connected and disconnected dispatch run inside the connection runner
  task, `Client.close()` cancels an in-flight connected or disconnected handler
  via `_shutdown()` cancelling `_runner`. By contrast, detached incoming-event
  handler tasks survive `close()`.
- Observed notification order when a disconnected handler is delayed across a
  reconnect is:
  `connected`, `disconnected-start`, `disconnected-end`, `connected`.
  Reconnect starts only after the disconnected handler returns.
- `LoggedOutError` also awaits `DisconnectedEvent` dispatch directly before
  stopping the connection loop.

## Proposals for maintainer approval

These are proposed contracts for the later refactor. They are not implemented
in this change.

1. **Router compatibility (#122):** keep `client.router` as a temporary adapter
   over the new dispatch path. When both the legacy `router` registration and a
   new registration path are present, prevent double delivery. For alpha,
   reject the conflict at client startup instead of silently merging or
   deduplicating handlers.
2. **Handler lifetime:** decide and document whether handler tasks are owned by
   the connection or by the client. Recommended: track all dispatch tasks and
   make `close()` cancel and await them, so no handler outlives the closed
   client. Keep cancellation visible to handlers.
3. **Control-event ordering:** preserve sequential ordering for connected,
   disconnected, and reconnect notifications, but decide whether disconnect
   handlers may block reconnect. Recommended: keep awaited disconnect dispatch
   for alpha so notification completion is deterministic, and document that a
   handler must return promptly or be cancelled by `close()`.
4. **Event delivery:** preserve one dispatch attempt per emitted event; do not
   replay already emitted events on reconnect. Serialize per-connection events
   if stable cross-event ordering is required.
5. **Error handling:** keep `router.on_error`/logging isolation so one failing
   handler does not stop later handlers or the processing loop.
6. **Ownership of an already-open client:** separate decision needed for the
   new API/wrapper: who closes a client the user opened themselves? Recommended
   default: a wrapper or connection helper closes only clients it created, and
   leaves a caller-supplied already-open client open unless explicit ownership
   is requested. Record the chosen rule in the public API docs before changing
   behavior.
