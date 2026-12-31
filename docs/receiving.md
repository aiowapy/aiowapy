# Receiving

Incoming stanzas are decrypted, turned into events and handed to the router. Handlers can
be sync or async. `MessageEvent` uses first-match routing in registration order (at most one
handler runs per message); all other events fan out to every matching handler.

## Events

```python
from aiowapy import (
    ChatStateEvent,
    ConnectedEvent,
    DisconnectedEvent,
    EditEvent,
    HistorySyncEvent,
    MessageEvent,
    NotificationEvent,
    PresenceEvent,
    ReactionEvent,
    ReceiptEvent,
    RevokeEvent,
)

@client.router.on(ReceiptEvent)
async def on_receipt(event: ReceiptEvent) -> None:
    print(event.receipt_type, event.message_ids)
```

| Event | When |
|---|---|
| `MessageEvent` | live incoming text/attachment (not emitted for history sync chunks) |
| `ReactionEvent` | emoji reaction, `text` empty when retracted |
| `EditEvent` | someone edited a message |
| `RevokeEvent` | someone deleted a message for everyone |
| `HistorySyncEvent` | a history sync chunk was downloaded and stored in SQLite |
| `ReceiptEvent` | delivery/read confirmation |
| `PresenceEvent` | user came online/offline, last seen |
| `ChatStateEvent` | typing/recording indicator |
| `ConnectedEvent` / `DisconnectedEvent` | connection lifecycle |
| `NotificationEvent` | server notifications not modeled yet (device changes, ...) |

## Filters

`aiowapy.router.F` builds small predicates; combine them with `&`, `|`, `~`:

```python
from aiowapy.router import F

@client.router.message(F.text.startswith("/start"))
async def start(event: MessageEvent) -> None: ...

@client.router.message(F.text.contains("invoice") & F.chat("1203630@g.us"))
async def invoice(event: MessageEvent) -> None: ...

@client.router.message(F.incoming & F.media("image"))
async def photo(event: MessageEvent) -> None: ...

@client.router.message(F.custom(lambda e: len(e.text or "") > 500))
async def long_text(event: MessageEvent) -> None: ...
```

Available: `F.text` (`.contains`, `.startswith`, `.endswith`, `.equals`, `.regexp`),
`F.chat`, `F.chat_in`, `F.sender`, `F.sender_in`, `F.message_id`, `F.from_me`,
`F.incoming`, `F.outgoing`, `F.group`, `F.private`, `F.photo`, `F.video`, `F.audio`,
`F.voice`, `F.document`, `F.sticker`, `F.media(type)`, `F.custom(predicate)`.

### Several chats or senders

`F.chat_in` and `F.sender_in` match a message when its `chat_jid` or `sender_jid` is one
of the JIDs you pass. You can pass individual JIDs, a flat iterable such as a list, or
both:

```python
ADMINS = ["15550000001@s.whatsapp.net", "15550000002@s.whatsapp.net"]

@client.router.message(F.chat_in(["1203630@g.us", "1203631@g.us"]) & F.sender_in(ADMINS))
async def admin_command(event: MessageEvent) -> None: ...
```

JIDs are compared as whole strings, so list both forms of a user who may appear as
`@s.whatsapp.net` or `@lid`. Passing no JID, an empty collection or an empty string
raises `ValueError` when the filter is built. Non-string entries and nested collections
raise `TypeError`; pass a flat iterable of strings instead. Both filters match only
`MessageEvent`, while `F.chat` and `F.sender` also match other events that carry the
field, such as `ReceiptEvent`.

## Dispatch order

Handlers are evaluated in registration order:

- **`MessageEvent` (first-match):** dispatch runs only the first handler whose filters all
  pass — whether registered with `@client.router.message(...)` or
  `@client.router.on(MessageEvent, ...)` — and returns `0` or `1`. Register specific
  handlers (for example commands like `/cancel` or `/start`) before broader or catch-all
  handlers.
- **All other events (fan-out):** every matching handler runs in registration order, and
  `dispatch()` returns the total number of handlers called.

Upgrading from 0.3? See [Migrating to 0.4.0](migration.md).

## Offline routing

Try the [standalone offline example][offline-routing].

[offline-routing]: https://github.com/aiowapy/aiowapy/blob/main/examples/offline_routing.py

After installing dependencies with `uv sync`, from the repository root run:

```bash
uv run --offline --no-sync python examples/offline_routing.py
```

Expected output:

```text
on_ping: ping
'ping': 1 handler(s)
'hello': 0 handler(s)
```

`ping` invokes `on_ping` while `hello` matches no handler. The example uses synthetic
events and needs no connected client, credentials or session file.

The `uv` flags avoid dependency downloads and environment synchronization; they do
not provide OS-level network isolation.

## Reading a message

```python
@client.router.message(F.text)
async def handler(event: MessageEvent) -> None:
    print(event.chat_jid)      # where it came from
    print(event.sender_jid)    # who wrote it (group participant for groups)
    print(event.message_id)
    print(event.text)
    print(event.timestamp)     # unix seconds from the server
    print(event.media)         # MediaInfo or None
    print(event.from_me)
    print(event.raw)           # the original Node, if you need more
```

## Read and delivery receipts

Incoming messages are acknowledged automatically (`receipt type="delivery"`), which is
what makes your bot look online. Turn it off with `auto_receipts=False` and send your
own:

```python
from aiowapy import ReceiptType

await client.mark_read(event)                # receipt type="read"
await client.mark_read(event, receipt_type=ReceiptType.DELIVERY)
```

An event the client dispatched knows its client, so a handler can call the shortcut
instead. It sends the same receipt:

```python
await event.mark_read()
await event.mark_read(receipt_type=ReceiptType.DELIVERY)
```

`receipt_type` takes a `ReceiptType` member or the string `"delivery"` or `"read"`; anything
else raises `ReceiptError`.

Like `event.reply()`, it raises `RuntimeError` on an event you built yourself without a
client. To change the chat's read marker rather than send a receipt, use
`client.mark_chat_read()`: see
[`mark_read` vs `mark_chat_read`](appstate.md#read-markers-mark_read-vs-mark_chat_read).

### Receipts for your messages

When a recipient's device answers a message you sent, the client dispatches a
`ReceiptEvent`. Match `message_ids` with the `message_id` of the
[send result](messages.md#what-a-result-proves):

```python
@client.router.on(ReceiptEvent)
async def on_receipt(event: ReceiptEvent) -> None:
    if my_message_id in event.message_ids:
        print(event.sender_jid, event.receipt_type or "no type")
```

`receipt_type` is the type from the server, such as `read`. It is an empty string when
the receipt carries none.

## Retry receipts

If decryption fails, the library asks the sender to resend (`receipt type="retry"`),
and from the second attempt it includes a fresh one-time prekey so the sender can start
a new session. Five attempts is the ceiling.

If *our* outgoing message fails on the other side, they send us a retry request; the
library drops the broken session and resends the stored payload from its outbox.

## Handler errors

`router.on_error` receives `(exception, event)`; without it the traceback is logged.

- If a filter raises, the error is reported and the router keeps checking later handlers.
- On `MessageEvent`, once a matching handler is selected, an exception in that handler is
  reported without trying any later handler.
- On non-message events (fan-out), a broken handler never silences the rest.
- `asyncio.CancelledError` always propagates.

## Removing a temporary handler

Keep a reference to the handler you register. When you no longer need it,
pass just that handler to `router.remove()`.

<!-- aiowapy:smoke-example temporary-handler -->

```python
async def temporary(event: MessageEvent) -> None:
    print(event.text)

client.router.on(MessageEvent)(temporary)
# ... later, e.g. after the expected reply arrived ...
client.router.remove(temporary)
```

`remove` returns `None`. If the only registrations on a router are two copies
of `temporary`, a single call removes both. A second call returns `None` and
removes nothing.

The router checks registrations across all event types and filters. It keeps
an entry if `registered_handler != handler` is true. A dispatch already in
progress uses the list of handlers it started with.

## History sync vs. live messages

Archived messages imported during history sync do **not** dispatch `MessageEvent`.
Instead, `Client._store_history` writes the chunk's chats and messages into the SQLite
session file and emits one `HistorySyncEvent` per chunk. Its `chats` and `messages`
fields are summary counters for that chunk (alongside `sync_type`, `chunk_order`, and
`has_more`), not individual message objects.

To inspect newly imported messages for a chat, handle `HistorySyncEvent` and read from
the local session store rather than treating imported rows like live traffic to auto-reply to:

```python
TARGET_CHAT = "49123456789@s.whatsapp.net"

@client.router.on(HistorySyncEvent)
async def on_history(event: HistorySyncEvent) -> None:
    print(f"chunk {event.chunk_order}: {event.chats} chats, {event.messages} messages")
    recent = await client.get_chat_history(TARGET_CHAT, limit=20)
    for message in recent:
        print(message.timestamp, message.message_id, message.text)
```

Do not send automated replies for imported history messages. See
[Storage and history](storage.md#history-sync) for the session schema and chunk table details.

## Parsing commands

`parse_command(text, prefixes=("/",))` splits a message such as `/echo hello` into its
parts. It returns a `CommandObject`, or `None` when the text is not a command.

```python
from aiowapy.filters import parse_command

parse_command("/start")       # CommandObject(prefix='/', command='start', args=None)
parse_command("/echo hello")  # CommandObject(prefix='/', command='echo', args='hello')
parse_command("hello")        # None
```

| Field | Value |
|---|---|
| `prefix` | the prefix that matched, such as `/` |
| `command` | the name after the prefix, up to the first whitespace; case is kept |
| `args` | the rest without surrounding whitespace, or `None` if there is none |

The result is `None` when:

- `text` is `None` or empty;
- the text does not start with one of the prefixes (`hello`, or ` /start` with a leading
  space);
- no command name follows the prefix directly (`/` or `/ start`).

Pass `prefixes` to choose your own. They replace the default, so include `/` if you still
want it. When several prefixes match, the longest one wins:

```python
parse_command("!ban 42", prefixes=("!", "!!"))   # CommandObject(prefix='!', command='ban', args='42')
parse_command("!!ban 42", prefixes=("!", "!!"))  # CommandObject(prefix='!!', command='ban', args='42')
parse_command("/start", prefixes=("!",))         # None
```

`prefixes` must be a collection such as a tuple: a single string raises `TypeError`, and
an empty prefix raises `ValueError`.

The parser is standalone. It does not register anything with the router or change handler
signatures: handlers still receive only the event. Call it in a filter and again in the
handler:

```python
from aiowapy import F, MessageEvent
from aiowapy.filters import parse_command

def is_echo(event: MessageEvent) -> bool:
    parsed = parse_command(event.text)
    return parsed is not None and parsed.command == "echo"

@client.router.message(F.incoming & F.custom(is_echo))
async def echo(event: MessageEvent) -> None:
    parsed = parse_command(event.text)
    if parsed is None or parsed.args is None:
        await event.answer("Usage: /echo <text>")
    else:
        await event.answer(parsed.args)
```

## Offline commands

[`examples/offline_commands.py`][offline-commands] combines `parse_command()` with router
filters: `/start` and `/echo` each get a handler, and `F.incoming & F.text.regexp(...)`
picks up order numbers in other messages. It also needs no connection or session file:

[offline-commands]: https://github.com/aiowapy/aiowapy/blob/main/examples/offline_commands.py

```bash
uv run --offline --no-sync python examples/offline_commands.py
```

Expected output:

```text
on_start: '/start'
on_echo: '/echo track #7' args='track #7'
on_order: 'where is order #42?'
no handler: '/start123'
no handler: 'hello'
```

`/start123` is a different command from `/start`, so no handler runs for it.
