"""Property-based tests for the node codec: round-trips and malformed frames.

`decode_node()` reads bytes from the network, so whatever they are, it must return a node
or raise `DecodeError`.
"""

from __future__ import annotations

import zlib

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from aiowapy.protocol.wabinary import DecodeError, Node, decode_node, encode_node, tokens
from aiowapy.protocol.wabinary.decode import (
    MAX_INFLATED_SIZE,
    MAX_JID_DEPTH,
    MAX_NODE_DEPTH,
    _Reader,
)

PRESENCE = 0x1F  # single-byte token
LIST_OF_ONE = bytes([tokens.LIST_8, 1])
# A node "presence" whose content is one more node.
PARENT = bytes([tokens.LIST_8, 2, PRESENCE]) + LIST_OF_ONE
LEAF = bytes([tokens.LIST_8, 1, PRESENCE])

unicode_text = st.text(
    # "@" makes a string a JID; those are generated separately.
    alphabet=st.characters(exclude_categories=("Cs",), exclude_characters="@"),
    max_size=40,
)
numbers = st.text(alphabet="0123456789", min_size=1, max_size=20)
jids = st.one_of(
    st.tuples(numbers, st.sampled_from(["s.whatsapp.net", "g.us", "lid"])).map("@".join),
    st.tuples(numbers, st.integers(1, 99)).map(lambda part: f"{part[0]}:{part[1]}@lid"),
)
strings = st.one_of(
    unicode_text,
    jids,
    st.sampled_from(sorted(tokens.TOKENS)),
    st.text(alphabet="0123456789-.", max_size=130),
    st.text(alphabet="0123456789ABCDEF", max_size=130),
)
names = strings.filter(bool)
attributes = st.dictionaries(names, strings, max_size=4)
leaves = st.builds(Node, tag=names, attrs=attributes, content=st.none() | st.binary(max_size=300))
trees = st.recursive(
    leaves,
    lambda children: st.builds(
        Node, tag=names, attrs=attributes, content=st.lists(children, max_size=4)
    ),
    max_leaves=12,
)

# Mostly tag bytes, so that random frames get past the first few reads.
TAGS = [
    tokens.LIST_EMPTY,
    tokens.LIST_8,
    tokens.LIST_16,
    tokens.DICTIONARY_0,
    tokens.DICTIONARY_3,
    tokens.JID_PAIR,
    tokens.AD_JID,
    tokens.FB_JID,
    tokens.INTEROP_JID,
    tokens.BINARY_8,
    tokens.BINARY_20,
    tokens.BINARY_32,
    tokens.HEX_8,
    tokens.NIBBLE_8,
]
tag_soup = st.lists(
    st.sampled_from(TAGS) | st.integers(0, 4) | st.integers(0, 255), max_size=200
).map(bytes)


def assert_decodes_or_raises_decode_error(frame: bytes) -> None:
    try:
        node = decode_node(frame)
    except DecodeError:
        return
    assert isinstance(node, Node)


@settings(max_examples=100, derandomize=True, deadline=None)
@given(node=trees, compress=st.booleans())
def test_roundtrip_preserves_tree(node: Node, compress: bool) -> None:
    assert decode_node(encode_node(node, compress=compress)) == node


@settings(max_examples=100, derandomize=True, deadline=None)
@given(text=unicode_text)
def test_unicode_content_survives(text: str) -> None:
    content = decode_node(encode_node(Node(tag="body", content=text))).content
    # Only tokens and packed strings come back as `str`, other text comes back as bytes.
    assert (content.decode() if isinstance(content, bytes) else content) == text


@settings(max_examples=300, derandomize=True, deadline=None)
@given(frame=st.binary(max_size=300))
def test_arbitrary_bytes_decode_or_raise(frame: bytes) -> None:
    assert_decodes_or_raises_decode_error(frame)


@settings(max_examples=500, derandomize=True, deadline=None)
@given(payload=tag_soup, compress=st.booleans())
@example(payload=bytes([tokens.LIST_8, 1, tokens.NIBBLE_8, 0x80]), compress=False)
@example(payload=PARENT * 1000, compress=False)
@example(payload=LIST_OF_ONE + bytes([tokens.JID_PAIR]) * 2000, compress=True)
def test_arbitrary_payload_decodes_or_raises(payload: bytes, compress: bool) -> None:
    frame = b"\x02" + zlib.compress(payload) if compress else b"\x00" + payload
    assert_decodes_or_raises_decode_error(frame)


@settings(max_examples=200, derandomize=True, deadline=None)
@given(node=trees, compress=st.booleans(), data=st.data())
def test_damaged_frame_decodes_or_raises(node: Node, compress: bool, data: st.DataObject) -> None:
    frame = bytearray(encode_node(node, compress=compress))
    position = data.draw(st.integers(0, len(frame) - 1))
    frame[position] = data.draw(st.integers(0, 255))
    assert_decodes_or_raises_decode_error(bytes(frame))


@settings(max_examples=100, derandomize=True, deadline=None)
@given(node=trees, compress=st.booleans(), data=st.data())
def test_truncated_frame_raises(node: Node, compress: bool, data: st.DataObject) -> None:
    frame = encode_node(node, compress=compress)
    with pytest.raises(DecodeError):
        decode_node(frame[: data.draw(st.integers(0, len(frame) - 1))])


@pytest.mark.parametrize("tag", [tokens.NIBBLE_8, tokens.HEX_8])
def test_empty_odd_packed_string_raises(tag: int) -> None:
    with pytest.raises(DecodeError, match="odd packed string is empty"):
        decode_node(b"\x00" + LIST_OF_ONE + bytes([tag, 0x80]))


def test_node_nesting_is_limited() -> None:
    node = decode_node(b"\x00" + PARENT * MAX_NODE_DEPTH + LEAF)
    for _ in range(MAX_NODE_DEPTH):
        assert isinstance(node.content, list)
        node = node.content[0]
    assert node == Node(tag="presence")
    with pytest.raises(DecodeError, match="nodes are nested too deeply"):
        decode_node(b"\x00" + PARENT * (MAX_NODE_DEPTH + 1) + LEAF)


def test_sibling_nodes_do_not_count_as_nesting() -> None:
    parent = Node(tag="item", content=[Node(tag="presence", content=[])])
    node = Node(tag="iq", content=[parent] * (MAX_NODE_DEPTH * 2))
    assert decode_node(encode_node(node)) == node


def test_jid_nesting_is_limited() -> None:
    def frame(depth: int) -> bytes:
        # The user of every JID pair is the next JID pair; every server is "presence".
        pairs = bytes([tokens.JID_PAIR]) * depth
        return b"\x00" + LIST_OF_ONE + pairs + bytes([PRESENCE]) * (depth + 1)

    assert decode_node(frame(MAX_JID_DEPTH)).tag == "@".join(["presence"] * (MAX_JID_DEPTH + 1))
    with pytest.raises(DecodeError, match="JIDs are nested too deeply"):
        decode_node(frame(MAX_JID_DEPTH + 1))


def test_nested_interop_jids_do_not_backtrack_exponentially() -> None:
    reads = 0

    class CountingReader(_Reader):
        def read_string(self, tag: int) -> str:
            nonlocal reads
            reads += 1
            return super().read_string(tag)

    # Every interop JID here has an invalid server, so its bytes are read a second time.
    interop = bytes([tokens.JID_PAIR, tokens.INTEROP_JID, PRESENCE, 0, 1, 0, 1])
    payload = LIST_OF_ONE + interop * 14
    with pytest.raises(DecodeError):
        CountingReader(payload).read_node()
    assert reads < 1000  # about 50,000 without a limit


def test_inflated_size_is_limited() -> None:
    def frame(size: int) -> bytes:
        header = bytes([tokens.LIST_8, 2, PRESENCE, tokens.BINARY_32]) + size.to_bytes(4, "big")
        return b"\x02" + zlib.compress(header + bytes(size))

    largest = MAX_INFLATED_SIZE - 8
    content = decode_node(frame(largest)).content
    assert isinstance(content, bytes)
    assert len(content) == largest
    with pytest.raises(DecodeError, match="inflated frame is larger"):
        decode_node(frame(largest + 1))
