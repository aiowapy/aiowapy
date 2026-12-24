from dataclasses import FrozenInstanceError

import pytest

from aiowapy.filters.command import CommandObject, parse_command


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/start", CommandObject("/", "start", None)),
        ("/start123", CommandObject("/", "start123", None)),
        ("/Start", CommandObject("/", "Start", None)),
        ("/echo hello", CommandObject("/", "echo", "hello")),
        ("/echo   a  b\n c  ", CommandObject("/", "echo", "a  b\n c")),
        ("/echo\nhello", CommandObject("/", "echo", "hello")),
        ("/echo   ", CommandObject("/", "echo", None)),
        ("/echo /start", CommandObject("/", "echo", "/start")),
        ("/привет мир", CommandObject("/", "привет", "мир")),
    ],
)
def test_parses_default_prefix(text: str, expected: CommandObject) -> None:
    assert parse_command(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "   ",
        "/",
        "/ start",
        "/\nstart",
        " /start",
        "say /start",
        "start",
        "!start",
        ".start",
    ],
)
def test_rejects_text_that_is_not_a_command(text: str | None) -> None:
    assert parse_command(text) is None


@pytest.mark.parametrize("prefix", ["/", "!", "."])
def test_accepts_configured_prefixes(prefix: str) -> None:
    prefixes = ("/", "!", ".")
    assert parse_command(f"{prefix}ban 42", prefixes=prefixes) == CommandObject(prefix, "ban", "42")
    assert parse_command(prefix, prefixes=prefixes) is None


def test_configured_prefixes_replace_the_default() -> None:
    assert parse_command("/start", prefixes=("!",)) is None


@pytest.mark.parametrize("prefixes", [("!", "!!"), ("!!", "!")])
def test_longest_prefix_wins(prefixes: tuple[str, ...]) -> None:
    assert parse_command("!!ban", prefixes=prefixes) == CommandObject("!!", "ban", None)
    assert parse_command("!!", prefixes=prefixes) is None


def test_rejects_invalid_prefix_configuration() -> None:
    with pytest.raises(ValueError, match="empty"):
        parse_command("start", prefixes=("",))
    with pytest.raises(TypeError, match="collection"):
        parse_command("/start", prefixes="/!")


def test_command_object_is_frozen_and_slotted() -> None:
    command = CommandObject("/", "start")
    with pytest.raises(FrozenInstanceError):
        command.command = "stop"  # type: ignore[misc]
    assert not hasattr(command, "__dict__")
