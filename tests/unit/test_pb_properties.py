"""Property-based tests for the protobuf helpers: round-trips and malformed messages."""

from __future__ import annotations

import contextlib

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from aiowapy.pb import (
    WIRE_32BIT,
    WIRE_64BIT,
    WIRE_LEN,
    WIRE_VARINT,
    ProtobufError,
    bytes_field,
    encode_varint,
    first_bytes,
    first_int,
    message_field,
    parse_fields,
    read_bytes,
    read_varint,
    skip,
    tag,
    varint_field,
    varint_field_explicit,
)

MAX_UINT64 = 2**64 - 1
# Every length of an encoded varint starts and ends at a multiple of 7 bits.
BOUNDARIES = sorted(
    {0, 1, 2**32 - 1, 2**32, 2**63 - 1, 2**63, MAX_UINT64}
    | {2**bits + offset for bits in range(7, 64, 7) for offset in (-1, 0)}
)

uint64 = st.sampled_from(BOUNDARIES) | st.integers(0, MAX_UINT64)
field_numbers = st.integers(1, 2**29 - 1)
blobs = st.binary(max_size=200)
fields = st.lists(st.tuples(field_numbers | st.integers(1, 4), uint64 | blobs), max_size=12)


def encode(items: list[tuple[int, int | bytes]]) -> bytes:
    return b"".join(
        varint_field_explicit(number, value)
        if isinstance(value, int)
        else message_field(number, value)
        for number, value in items
    )


@pytest.mark.parametrize("value", BOUNDARIES)
def test_varint_boundaries_roundtrip(value: int) -> None:
    encoded = encode_varint(value)
    assert len(encoded) == max(1, (value.bit_length() + 6) // 7)
    assert read_varint(encoded, 0) == (value, len(encoded))


@settings(max_examples=200, derandomize=True)
@given(value=uint64, before=st.binary(max_size=5), after=st.binary(max_size=5))
def test_varint_roundtrip_at_any_position(value: int, before: bytes, after: bytes) -> None:
    encoded = encode_varint(value)
    end = len(before) + len(encoded)
    assert read_varint(before + encoded + after, len(before)) == (value, end)


@settings(max_examples=100, derandomize=True)
@given(value=uint64, data=st.data())
def test_truncated_varint_raises(value: int, data: st.DataObject) -> None:
    encoded = encode_varint(value)
    end = data.draw(st.integers(0, len(encoded) - 1))
    with pytest.raises(ProtobufError, match="unexpected end of varint"):
        read_varint(encoded[:end], 0)


@settings(max_examples=100, derandomize=True)
@given(value=st.integers(0, 127), padding=st.integers(0, 8))
def test_varint_with_redundant_bytes_is_accepted(value: int, padding: int) -> None:
    # Protobuf allows a longer encoding than needed, up to ten bytes.
    encoded = bytes([value | 0x80]) + b"\x80" * padding + b"\x00"
    assert read_varint(encoded, 0) == (value, len(encoded))


@settings(max_examples=200, derandomize=True)
@given(
    head=st.binary(min_size=9, max_size=9),
    last=st.integers(2, 255),
    tail=st.binary(max_size=20),
)
@example(head=b"\xff" * 9, last=2, tail=b"")
@example(head=b"\xff" * 9, last=0x7F, tail=b"")
@example(head=b"\x80" * 9, last=0x80, tail=b"\x00")
def test_varint_above_64_bits_raises(head: bytes, last: int, tail: bytes) -> None:
    encoded = bytes(byte | 0x80 for byte in head) + bytes([last]) + tail
    with pytest.raises(ProtobufError, match="longer than 64 bits"):
        read_varint(encoded, 0)


@settings(max_examples=100, derandomize=True)
@given(value=st.integers(max_value=-1))
def test_negative_varint_raises(value: int) -> None:
    with pytest.raises(ProtobufError):
        encode_varint(value)


@settings(max_examples=200, derandomize=True)
@given(items=fields)
def test_fields_roundtrip_in_order(items: list[tuple[int, int | bytes]]) -> None:
    expected: dict[int, list[object]] = {}
    for number, value in items:
        expected.setdefault(number, []).append(value)
    assert parse_fields(encode(items)) == expected


@settings(max_examples=100, derandomize=True)
@given(items=fields, number=field_numbers, data=st.data())
def test_fixed_width_fields_are_skipped(
    items: list[tuple[int, int | bytes]], number: int, data: st.DataObject
) -> None:
    wire_type, width = data.draw(st.sampled_from([(WIRE_64BIT, 8), (WIRE_32BIT, 4)]))
    value = data.draw(st.binary(min_size=width, max_size=width))
    message = encode(items)
    fixed = tag(number, wire_type) + value
    assert parse_fields(fixed + message) == parse_fields(message + fixed) == parse_fields(message)
    with pytest.raises(ProtobufError, match="exceeds the message bounds"):
        parse_fields(message + fixed[:-1])


@settings(max_examples=100, derandomize=True)
@given(number=field_numbers, first=uint64, last=uint64, blob=blobs)
def test_last_duplicate_wins(number: int, first: int, last: int, blob: bytes) -> None:
    integers = parse_fields(encode([(number, first), (number, last)]))
    assert integers[number] == [first, last]
    assert first_int(integers, number) == last
    mixed = parse_fields(encode([(number, first), (number, blob)]))
    assert first_bytes(mixed, number) == blob
    with pytest.raises(ProtobufError, match="is not a varint"):
        first_int(mixed, number)
    with pytest.raises(ProtobufError, match="is not length-delimited"):
        first_bytes(integers, number)


@settings(max_examples=50, derandomize=True)
@given(number=field_numbers)
def test_explicit_zero_and_missing_field(number: int) -> None:
    assert varint_field(number, 0) == bytes_field(number, b"") == b""
    assert first_int({}, number) == 0
    assert first_bytes({}, number) == b""

    zero = parse_fields(varint_field_explicit(number, 0))
    assert zero == {number: [0]}
    assert first_int(zero, number) == 0
    empty = parse_fields(message_field(number, b""))
    assert empty == {number: [b""]}
    assert first_bytes(empty, number) == b""


@settings(max_examples=100, derandomize=True)
@given(number=field_numbers, blob=blobs, excess=st.integers(1, 2**63))
def test_length_beyond_the_message_raises(number: int, blob: bytes, excess: int) -> None:
    body = encode_varint(len(blob) + excess) + blob
    with pytest.raises(ProtobufError, match="exceeds the message bounds"):
        read_bytes(body, 0)
    with pytest.raises(ProtobufError, match="exceeds the message bounds"):
        skip(body, 0, WIRE_LEN)
    with pytest.raises(ProtobufError, match="exceeds the message bounds"):
        parse_fields(tag(number, WIRE_LEN) + body)


@settings(max_examples=50, derandomize=True)
@given(number=field_numbers, wire_type=st.sampled_from([3, 4, 6, 7]), rest=blobs)
def test_unsupported_wire_type_raises(number: int, wire_type: int, rest: bytes) -> None:
    with pytest.raises(ProtobufError, match="unsupported wire type"):
        parse_fields(tag(number, wire_type) + rest)


@settings(max_examples=500, derandomize=True)
@given(data=st.binary(max_size=300), number=st.integers(0, 31))
def test_arbitrary_bytes_parse_or_raise(data: bytes, number: int) -> None:
    for wire_type in (WIRE_VARINT, WIRE_64BIT, WIRE_LEN, WIRE_32BIT):
        with contextlib.suppress(ProtobufError):
            assert 0 < skip(data, 0, wire_type) <= len(data)
    try:
        parsed = parse_fields(data)
    except ProtobufError:
        return
    for values in parsed.values():
        assert all(isinstance(value, bytes) or value in range(2**64) for value in values)
    for read in (first_int, first_bytes):
        with contextlib.suppress(ProtobufError):
            read(parsed, number)
