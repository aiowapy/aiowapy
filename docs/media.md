# Media

Attachments are encrypted locally, uploaded to a WhatsApp media host and only the
metadata travels through the chat socket.

## Sending

```python
await client.send_image(chat, picture_bytes, caption="look")
await client.send_video(chat, video_bytes, caption="clip", seconds=12)
await client.send_audio(chat, ogg_bytes, voice_note=True, seconds=8)
await client.send_document(
    chat, pdf_bytes, file_name="report.pdf", mime_type="application/pdf"
)
```

Or the generic form:

```python
from aiowapy.protocol.media import MEDIA_IMAGE

await client.send_media(
    chat,
    data,
    MEDIA_IMAGE,
    caption="text",
    mime_type="image/jpeg",
    width=1280,
    height=720,
)
```

What happens under the hood:

1. A random 32-byte media key is generated.
2. The file is encrypted with AES-256-CBC and an HMAC-SHA256 truncated to 10 bytes;
   the key is expanded with HKDF using `WhatsApp Image Keys` (or Video/Audio/Document).
3. `file_sha256` and `file_enc_sha256` are computed.
4. The encrypted blob is POSTed to a media host obtained from `<iq xmlns="w:m">`.
5. The message contains url, direct path, media key, hashes and size.

### Audio file vs. voice note

`send_audio` toggles between a regular audio attachment (`voice_note=False`, the default)
and a push-to-talk voice note (`voice_note=True`):

```python
# Regular audio file (media type MEDIA_AUDIO, default MIME "audio/ogg")
await client.send_audio(chat, mp3_bytes, voice_note=False, mime_type="audio/mpeg", seconds=42)

# Push-to-talk voice note (media type MEDIA_PTT, default MIME "audio/ogg; codecs=opus")
await client.send_audio(chat, ogg_opus_bytes, voice_note=True, seconds=8)
```

`aiowapy` does **not** transcode or inspect the audio bytes you pass — `voice_note` only selects
whether the upload is labeled as `MEDIA_AUDIO` or `MEDIA_PTT`, and `mime_type` overrides the
default MIME string (`"audio/ogg"` when `voice_note=False`, `"audio/ogg; codecs=opus"` when
`voice_note=True`). Always match `mime_type` to the format of your `data` bytes (for example
`"audio/mpeg"` for MP3), and pass `seconds` explicitly when you want duration metadata attached.

### MIME types

`mime_type` accepts a `MimeType` member or any string. Common values are listed in
`MimeType` and hinted as literals, so editors can suggest them:

```python
from aiowapy import MimeType

await client.send_document(
    chat, pdf_bytes, file_name="report.pdf", mime_type=MimeType.APPLICATION_PDF
)
await client.send_image(chat, webp_bytes, mime_type="image/webp")
```

The list is not a restriction. Vendor types and types with parameters are sent as
written:

```python
await client.send_document(
    chat,
    sheet_bytes,
    file_name="data.xlsx",
    mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
await client.send_document(
    chat, csv_bytes, file_name="data.csv", mime_type="text/csv; charset=utf-8"
)
```

## Receiving

Incoming attachments arrive as metadata in the `MessageEvent`; the bytes are downloaded
on demand:

```python
@client.router.message(F.media("image"))
async def on_photo(event: MessageEvent) -> None:
    data = await event.download()  # bytes

@client.router.message(F.media("document"))
async def on_document(event: MessageEvent) -> None:
    path = await event.download(f"downloads/{event.message_id}.bin")  # Path
```

With a destination the file is written there and its `Path` is returned. An existing file is
never overwritten (`FileExistsError`) and the parent directory must already exist. Choose the
name yourself: the attachment's `file_name`, and the message id, come from the other side.

`download_media` fetches the encrypted blob, verifies its MAC, decrypts it and checks
`file_sha256` against the metadata. A mismatch is an error, not silent corruption.

Messages read back from the session file work the same way:

```python
for message in await client.get_chat_history(chat, limit=20):
    if message.media:
        data = await client.download_stored(message)
```

## Media transport

`Client` moves media bytes over HTTP through a `MediaTransport`. It is a protocol with two
async methods, so any object that has them works, no base class needed:

```python
class MediaTransport(Protocol):
    async def post(self, url: str, data: bytes, headers: dict[str, str]) -> bytes: ...

    async def get(self, url: str) -> bytes: ...
```

Pass your own with `Client("bot.session", media_transport=...)`. It is used for uploads,
downloads and history sync downloads, not for the chat socket.

`MediaStorage` does the encryption, MAC check, hashing and media host lookup. The transport
only moves bytes:

- `post` receives the already encrypted blob and the headers to send. It returns the response
  body, which must be a JSON object with non-empty `url` and `direct_path` strings.
- `get` returns the response body unchanged, still encrypted. It gets no headers, and the
  default transport adds `Origin: https://web.whatsapp.com` itself.
- Raise `MediaTransferError` (from `aiowapy.messaging.media`) when a request fails, including
  on an HTTP error status, as the default transport does.

### Defaults

Without `media_transport`, the client uses `UrllibMediaTransport`, which runs blocking
`urllib` calls in a thread. Its timeout is 60 seconds and can be changed:

```python
from aiowapy import Client
from aiowapy.messaging.media import UrllibMediaTransport

client = Client("bot.session", media_transport=UrllibMediaTransport(timeout=120))
```

The timeout applies to each blocking socket operation, such as connecting or waiting for the
next piece of data. It is not a limit on the whole transfer.

Proxies follow [`urllib.request`](https://docs.python.org/3/library/urllib.request.html).
Media URLs are HTTPS, so set `HTTPS_PROXY` (or `https_proxy`) and use `NO_PROXY` to exclude
hosts. If no proxy environment variables are set, Windows and macOS fall back to the system
proxy settings. `urlopen` reads these settings once, on its first use in the process, so set
them before that.

### Custom transport example

This in-memory transport is illustrative, for tests. It never touches the network: it records
each request and serves back what was uploaded.

```python
import json
from urllib.parse import urlsplit

from aiowapy import Client
from aiowapy.messaging.media import MediaTransferError


class MemoryTransport:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []
        self.blobs: dict[str, bytes] = {}

    async def post(self, url: str, data: bytes, headers: dict[str, str]) -> bytes:
        self.requests.append(("POST", url))
        path = urlsplit(url).path
        self.blobs[path] = data
        reply = {"url": f"https://media.example{path}", "direct_path": path}
        return json.dumps(reply).encode()

    async def get(self, url: str) -> bytes:
        self.requests.append(("GET", url))
        try:
            return self.blobs[urlsplit(url).path]
        except KeyError:
            raise MediaTransferError("nothing was uploaded at this path") from None


client = Client("bot.session", media_transport=MemoryTransport())
```

The transport only replaces the HTTP requests. `send_media` and `download_media` still need a
connected client, because the media host list comes over the chat socket.

A `requests` or `httpx` adapter has the same two methods and makes the real calls inside them.
`requests` is synchronous, so run its calls with `asyncio.to_thread()` to avoid blocking the
event loop, or use `httpx.AsyncClient` and await the requests directly.

## Types and field mapping

| Media type | Message field | HKDF info |
|---|---|---|
| `image` | `ImageMessage` | `WhatsApp Image Keys` |
| `video` | `VideoMessage` | `WhatsApp Video Keys` |
| `audio` / `ptt` | `AudioMessage` | `WhatsApp Audio Keys` |
| `document` | `DocumentMessage` | `WhatsApp Document Keys` |
| `sticker` | `StickerMessage` | `WhatsApp Image Keys` |

Captions, file names, durations (`seconds`), dimensions and the voice-note flag are
carried in the same protobuf and round-trip through the session file.

## Thumbnails and streaming

JPEG thumbnails, video sidecars and streaming metadata are not produced. Clients show a
placeholder instead of a preview until the file is downloaded.
