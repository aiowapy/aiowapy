# Migrating to 0.4.0

0.4.0 changes how `MessageEvent` is routed. Check your code if more than one of your
message handlers can match the same message.

| | 0.3 | 0.4.0 |
|---|---|---|
| `MessageEvent` | every matching handler runs | only the first matching handler runs |
| `dispatch()` for a message | number of handlers called | `0` or `1` |
| Other events | every matching handler runs | unchanged |

Handlers are checked in the order you registered them. This applies to
`@router.message(...)` and `@router.on(MessageEvent, ...)` alike.

## Before

This catch-all is registered first. In 0.3, `/start` ran both handlers:

```python
@client.router.message()
async def log_message(event: MessageEvent) -> None:
    print("got", event.message_id)

@client.router.message(F.text.equals("/start"))
async def start(event: MessageEvent) -> None:
    print("starting")
```

In 0.4.0, `log_message` matches every message, so `start` never runs.

## After

Register specific handlers first and the catch-all last. If some work must happen for
every message, move it into a function and call it from each handler:

```python
def log(event: MessageEvent) -> None:
    print("got", event.message_id)

@client.router.message(F.text.equals("/start"))
async def start(event: MessageEvent) -> None:
    log(event)
    print("starting")

@client.router.message()
async def fallback(event: MessageEvent) -> None:
    log(event)
```

`/start` now runs only `start`, and every other message runs `fallback`.

The same order applies between specific handlers: put `F.text.equals("/start")` above
`F.text.startswith("/")`, and both above `F.text`.

## Errors

If a filter raises, the error is reported and the router checks the next handler. If the
selected handler raises, the error is reported and no later handler is tried, so do not
rely on a catch-all as a backup.

## Other events

Receipts, reactions, edits and all other non-message events still go to every matching
handler, so their handlers need no changes:

```python
@client.router.on(ReceiptEvent)
async def store_receipt(event: ReceiptEvent) -> None:
    print("store", event.message_ids)

@client.router.on(ReceiptEvent)
async def count_receipt(event: ReceiptEvent) -> None:
    print("count", event.message_ids)
```

Both handlers run for each receipt, and `dispatch()` returns `2`.
