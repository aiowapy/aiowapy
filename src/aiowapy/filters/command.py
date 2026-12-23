from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CommandObject:
    """A command parsed from the start of a message text.

    `command` keeps the case the sender typed. `args` is `None` when nothing but
    whitespace follows the command name.
    """

    prefix: str
    command: str
    args: str | None = None


def parse_command(text: str | None, *, prefixes: Collection[str] = ("/",)) -> CommandObject | None:
    """Parse a prefixed command, or return `None` when `text` is not one.

    The prefix must be the very first character(s) of the text and must be followed
    directly by the command name, which runs up to the first whitespace: `/start123` is
    the command `start123`, never `start`. Whitespace inside the arguments is preserved,
    while whitespace around them is dropped.

    Pass `prefixes` to accept others, e.g. `parse_command(text, prefixes=("/", "!", "."))`.
    When several prefixes match, the longest one wins.
    """
    # A bare string would silently be read as one prefix per character.
    if isinstance(prefixes, str):
        raise TypeError("prefixes must be a collection of strings, not a single string")
    if not all(prefixes):
        raise ValueError("prefixes must not contain an empty string")
    if not text:
        return None
    prefix = max((item for item in prefixes if text.startswith(item)), key=len, default=None)
    if prefix is None:
        return None
    body = text[len(prefix) :]
    if not body or body[0].isspace():
        return None
    command, *rest = body.split(maxsplit=1)
    return CommandObject(prefix=prefix, command=command, args=rest[0].rstrip() if rest else None)
