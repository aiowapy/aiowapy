# Quick start

## Try it offline first (optional)

If you want to try `aiowapy` without a WhatsApp account or pairing a phone, clone the
repository and run `examples/offline_demo.py` against a fresh, disposable session path:

```bash
git clone https://github.com/aiowapy/aiowapy
cd aiowapy
uv sync --group dev
uv run python examples/offline_demo.py /tmp/aiowapy-demo.session
```

Pass a path that does not exist yet: the script opens the SQLite session file with
`exist_ok=False` and exits with status `1` if the file already exists (for example on a
second run with the same path). Remove `/tmp/aiowapy-demo.session` or choose a new filename
before running it again.

After connecting and handling a simulated `/ping` from the scripted peer, the demo prints
its reply acknowledgement and session summary, including:

```text
  -> pong (acked=True, id=...)
  session: 2 messages stored in aiowapy-demo.session
```

Because `examples/offline_demo.py` uses an in-memory `ScriptedServer`, it does **not**
exercise device pairing (QR or pairing code), the Noise handshake, a live WebSocket
connection, or WhatsApp server validation — only the Signal session setup, WABinary
stanzas, router dispatch, and local `.session` SQLite storage run locally.

## 1. Link the device

A companion device has to be linked once. Two ways, both in `aiowapy.session`.

### QR code

```python
import asyncio

from aiowapy import Client
from aiowapy.pairing import PairingQr
from aiowapy.qr.render import render_ascii


def show_qr(item: object) -> None:
    assert isinstance(item, PairingQr)
    print(render_ascii(item.qr), flush=True)


async def main() -> None:
    client = Client("bot.session", qr_callback=show_qr)
    await client.connect()
    print("ready:", client.info.jid)
    await client.run()


asyncio.run(main())
```

Open WhatsApp → Linked devices → Link a device and scan. The callback is called
again with a fresh code when the current one expires.

`item.payload` is the string WhatsApp expects, for example to draw the code with another
library. `item.qr` is that string already encoded as a QR matrix, which `render_ascii`
prints in the terminal. `item.ttl` is how many seconds you may keep the code on screen.

### Pairing code

Typing a code on the phone is the alternative when a camera is not available:

```python
from aiowapy.protocol.pairing_code import generate_pairing_code
from aiowapy.protocol.transport import WhatsAppTransport
from aiowapy.session import ClientSession

code = generate_pairing_code()
print("type this on the phone:", code)

session = ClientSession(
    "bot.session",
    transport_factory=lambda: WhatsAppTransport(),
)
state = await session.pair_with_phone_number("+49123456789", code)
```

A complete runnable version with node logging: `examples/pair_code.py`.

Both flows write the credentials into the session file, so the next start logs in
directly.

## 2. Connect

```python
client = Client("bot.session")
info = await client.connect()      # returns ClientInfo(jid, lid, push_name)
...
await client.close()
```

`connect()` returns when the server accepts the login. Serving continues in the
background until `close()`. If you want to block, use `await client.run()`.

## 3. Send something

```python
await client.send_text("49123456789@s.whatsapp.net", "hello")
```

The recipient JID is the phone number followed by `@s.whatsapp.net`; groups end with
`@g.us`.

## 4. Handle messages

```python
from aiowapy import MessageEvent
from aiowapy.router import F


@client.router.message(F.text)
async def echo(event: MessageEvent) -> None:
    await client.send_text(event.chat_jid, event.text or "")
```

## Lifecycle notes

- **Reconnect** is automatic by default (`reconnect=True`): dropped sockets, keepalive
  timeouts, and `stream:error 515` restarts are retried with exponential backoff starting
  at `reconnect_delay=1.0` seconds and doubling after each attempt up to
  `max_reconnect_delay=30.0` seconds. A connection that stays up for at
  least 60 seconds resets the delay to `reconnect_delay`. Both delay parameters are in
  seconds.

  If you run the bot under your own process supervisor (such as `systemd` or a container
  orchestrator), disable built-in retries with `reconnect=False` so a dropped socket
  dispatches `DisconnectedEvent` and lets `client.run()` exit:

  ```python
  client = Client("bot.session", reconnect=False)
  ```

  To keep automatic retries with a custom capped backoff (for example, starting at 2
  seconds and capping at 60 seconds):

  ```python
  client = Client(
      "bot.session",
      reconnect_delay=2.0,
      max_reconnect_delay=60.0,
  )
  ```

  A **dropped socket** (network loss or `stream:error 515`) follows the `reconnect`
  setting above. A **revoked device** (`stream:error` `401`/`403`/`409` while connected,
  or `LoggedOutError` during login) always stops the client even when `reconnect=True` —
  re-pairing is a user decision.
- **Keepalive** is a node-level `<iq xmlns="w:p"><ping/></iq>` every 30 seconds; the
  connection counts as dead after 35 seconds of silence.
- **Closing**: `close()` can be called more than once, from any task or event handler. It
  does not dispatch `DisconnectedEvent`, which is reserved for connections that end on
  their own. A `connect()` that is still waiting raises `ClientError`.
- **Session file** is created with `0600` permissions. It contains the private keys:
  treat it like a password. See
  [Troubleshooting storage problems](storage.md#troubleshooting-storage-problems) for
  safe steps to diagnose and report storage errors without sharing the session.
