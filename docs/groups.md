# Groups

Group messages do not use per-device Signal sessions for the body. The sender creates a
**sender key** — a symmetric chain shared by the group members — encrypts once and signs
the ciphertext. The key distribution message (SKDM) travels pairwise to every member
device, attached to the same stanza.

## Sending

```python
await client.send_text("120363000000000001@g.us", "hello everyone")
await client.send_text(group_jid, "hi @492222222222", mentions=["492222222222@s.whatsapp.net"])
await client.send_image(group_jid, data, caption="look @492222222222", mentions=[user_jid])
```

Nothing special is needed: `send_text`/`send_media` detect `@g.us` and switch to the
group pipeline. Passing `mentions` attaches `ContextInfo.mentionedJid` with normalised
user JIDs (phone or LID, device suffix stripped, duplicates removed). Under the hood one
stanza contains:

- `<participants>` with one `<enc type="pkmsg">` per member device (the SKDM),
- a single `<enc type="skmsg">` with the encrypted body,
- a `phash` attribute summarizing the participant list.

## Querying

```python
info = await client.group_info(group_jid)
print(info.subject, info.owner_jid, info.is_locked, info.disappearing_timer)
for participant in info.participants:
    print(participant.jid, participant.is_admin, participant.is_super_admin)

groups = await client.joined_groups()
```

Three methods list or describe groups, and they do not use the same source:

| Method | Returns | Source |
|---|---|---|
| `get_groups(limit=1000)` | `list[Peer]` | session file only, never the server |
| `joined_groups()` | `list[GroupInfo]` | the server, on every call |
| `group_info(jid)` | `GroupInfo` | an answer up to 5 minutes old from the session file, otherwise the server |
| `group_info(jid, refresh=True)` | `GroupInfo` | the server |

- **`get_groups()`** lists the groups the client has seen, most recently updated first.
  It does not show that you are still a member: a group you left stays in the list. A
  `Peer` has the JID and names, not the participants.
- **`joined_groups()`** is the one to use for current membership. Its answers also fill
  the cache that `group_info()` reads.
- **`group_info()`** asks the server when it has no recent answer, and after a change
  made through this client with `update_group_participants()` or `leave_group()`. A
  change made elsewhere can take up to 5 minutes to show, unless you pass `refresh=True`.

## Managing

```python
group = await client.create_group("Team", [jid1, jid2])

await client.update_group_participants(group, "add", [jid3])
await client.update_group_participants(group, "remove", [jid3])
await client.update_group_participants(group, "promote", [jid4])
await client.update_group_participants(group, "demote", [jid4])

await client.leave_group(group)
```

Participant JIDs are stripped of their device suffix before they are sent: group
membership is per user, not per device.

## Receiving

A group message arrives with `from` set to the group and `participant` set to the
sender. The library:

1. decrypts the pairwise `<enc>` entries, which carry the sender key distribution,
2. stores the sender key under `(group, sender)`,
3. decrypts the `<enc type="skmsg">` payload,
4. dispatches `MessageEvent` with `chat_jid` = group, `sender_jid` = participant, and
   `mentions` set to the tuple of mentioned user JIDs (empty when none are present).

Out-of-order delivery is handled: skipped iterations are cached and replayed, up to 2000
messages ahead. A message older than the chain is rejected.

## Not implemented

- joining by invite link (`chat.whatsapp.com/...`),
- invite link creation and revocation,
- community/sub-group operations,
- privacy tokens for adding contacts you have never talked to.
