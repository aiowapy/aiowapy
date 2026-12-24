from hypothesis import given, settings
from hypothesis import strategies as st

from aiowapy.filters.command import CommandObject, parse_command

prefix = st.text(max_size=5, min_size=1)
prefixes = st.lists(prefix, min_size=1, max_size=5, unique=True).map(tuple)
command_name = st.text(
    alphabet=st.characters().filter(lambda ch: not ch.isspace()), min_size=1, max_size=24
)
whitespace = st.text(alphabet=" \t\n\r\u00a0\u2003", min_size=1, max_size=6)


@settings(max_examples=100, derandomize=True)
@given(text=st.text(max_size=64), configured=prefixes)
def test_arbitrary_text_respects_configured_prefixes(
    text: str, configured: tuple[str, ...]
) -> None:
    parsed = parse_command(text, prefixes=configured)
    matching = [candidate for candidate in configured if text.startswith(candidate)]
    if not matching:
        assert parsed is None
    elif parsed is not None:
        assert parsed.prefix in configured
        assert parsed.prefix in matching
        assert len(parsed.prefix) == max(map(len, matching))
        assert parsed.command
        assert not any(ch.isspace() for ch in parsed.command)
        assert parsed.command == parsed.command.strip()


@settings(max_examples=100, derandomize=True)
@given(stem=prefix, suffix=prefix, name=command_name, space=whitespace, args=st.text(max_size=32))
def test_longest_overlap_wins_in_either_order(
    stem: str, suffix: str, name: str, space: str, args: str
) -> None:
    longer = stem + suffix
    expected = CommandObject(longer, name, args.strip() or None)
    text = longer + name + space + args + space
    assert parse_command(text, prefixes=(stem, longer)) == expected
    assert parse_command(text, prefixes=(longer, stem)) == expected


@settings(max_examples=100, derandomize=True)
@given(configured=prefixes, free_text=st.text(max_size=48))
def test_nonmatching_text_is_rejected(configured: tuple[str, ...], free_text: str) -> None:
    # Pick a first character unequal to every configured prefix's first character.
    marker = next(chr(code) for code in range(128) if all(p[0] != chr(code) for p in configured))
    assert parse_command(marker + free_text, prefixes=configured) is None


@settings(max_examples=100, derandomize=True)
@given(configured=prefix, space=whitespace, name=command_name)
def test_whitespace_after_prefix_is_rejected(configured: str, space: str, name: str) -> None:
    assert parse_command(configured + space + name, prefixes=(configured,)) is None
    assert parse_command(configured, prefixes=(configured,)) is None
