# Sending

Every send goes through `Messenger`: it enumerates the recipient's devices, encrypts one
Signal message per device, wraps everything into a `<message>` stanza and waits for the
server ack.

## Text

```python
result = await client.send_text("49123456789@s.whatsapp.net", "hello")
print(result.message_id, result.sent, result.failed, result.acked)
```

`SendResult` has four fields:

| Field | Meaning |
|---|---|
| `message_id` | id of the stanza, also stored in the session file |
| `sent` | device JIDs the payload was encrypted for, your own other devices included |
| `failed` | `(device_jid, reason)` for devices that could not be encrypted |
| `acked` | `True`/`False` for the server ack, `None` if not awaited |

`wait_for_message=False` returns immediately after the frame is on the wire.

### What a result proves

A send goes through three stages, and `SendResult` covers only the first two:

1. **Encryption, per device.** `sent` and `failed` are filled before anything reaches the
   server. A device in `sent` has a copy addressed to it; it has not confirmed anything.
   Failures of single devices are reported, not raised.
2. **Server ack.** `acked` says whether the server confirmed the message:
    - `True`: the ack arrived. The server has the message, the recipient may not.
    - `False`: no ack arrived within 5 seconds, or the connection closed first. The
      message was already sent and may still arrive, so sending it again can duplicate it.
    - `None`: you passed `wait_for_message=False`, so nobody waited.
3. **Receipts.** Only a `ReceiptEvent` from the other side shows that the message was
   delivered or read. It arrives later, or never, for example when the recipient has read
   receipts turned off. See [delivery and read receipts](receiving.md#receipts-for-your-messages).

`MessagingError` is raised, and nothing is sent, when no device is known for the
recipient or when encryption failed for every device. Your own other devices count here:
if only they could be encrypted, the call returns and the recipient's devices are all in
`failed`.

## Replies

```python
await client.send_text(chat, "answer", quote=message_id)
```

The quoted message is looked up in the session file, so its text, sender and id are
attached as `ContextInfo`. A reply to a message the bot never saw still works, just
without the quoted body.

Attachments take the same `quote=`, on `send_media()` and on `send_image()`,
`send_video()`, `send_audio()` (voice notes too) and `send_document()`:

```python
await client.send_image(chat, picture_bytes, caption="here it is", quote=message_id)
```

## Mentions

```python
await client.send_text(group_jid, "hi @491234567890", mentions=["491234567890@s.whatsapp.net"])
await client.send_image(group_jid, data, caption="look @491234567890", mentions=[user_jid])
await event.reply("got it @491234567890", mentions=[event.sender_jid])
```

Pass `mentions` as an iterable of user JIDs (phone `@s.whatsapp.net` or LID `@lid`) to
`send_text()`, `send_group_text()`, `edit_message()`, `send_media()`, `send_image()`,
`send_video()`, `send_document()`, `MessageEvent.answer()`, or `MessageEvent.reply()`.
Device suffixes are stripped and duplicates are removed while preserving order; passing a
bare string or a non-user JID raises `MessageError`. When combined with `quote=`, both
share a single `ContextInfo`. Incoming mentions are exposed as `event.mentions`.

## Reactions

```python
await client.send_reaction(chat, message_id, "👍")
await client.send_reaction(chat, message_id, "")      # retract
```

Reactions are stored per sender; read them with `await client.reactions(chat, message_id)`.
Your own, whichever device sent them, are listed under your account JID, without the
device number that `client.info.jid` carries. Only incoming reactions are dispatched as
`ReactionEvent`.

## Edit and delete

```python
await client.edit_message(chat, message_id, "corrected text")
await client.revoke_message(chat, message_id)
```

Edits update the stored row; revokes blank its text and media and mark it deleted. This
applies to your own edits and revokes as well as incoming ones. Only incoming ones produce
`EditEvent` and `RevokeEvent`.

`revoke_message()` asks WhatsApp to delete one message for everyone in the chat. To clear
only your local copy of a whole chat, without sending anything, use
[`delete_chat_history()`](storage.md#delete-the-history-of-a-chat).

## Message types in the stanza

The `type` attribute of `<message>` is set per content: `text`, `reaction`, `image`,
`video`, `audio`, `ptt`, `document`, `sticker`. Group messages add a single
`<enc type="skmsg">` next to the per-device `<participants>` block.

## Send results are stored

Every outgoing message is written to `.session` with `outgoing=True`, so
[history](storage.md) returns the conversation as a whole. Media descriptions are stored
too, which is what `download_stored()` uses.
