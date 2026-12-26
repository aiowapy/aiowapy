"""Property-based round-trip tests for the JID codec."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from aiowapy.protocol.wabinary.jid import (
    WA_DOMAIN_HOSTED,
    WA_DOMAIN_HOSTED_LID,
    WA_DOMAIN_LID,
    WA_DOMAIN_WHATSAPP,
    FullJid,
    jid_decode,
    jid_encode,
    server_from_domain_type,
)

DIGITS = "0123456789"
# Servers whose name fixes the domain type, whatever the agent says.
FIXED_DOMAINS = {
    "lid": WA_DOMAIN_LID,
    "hosted": WA_DOMAIN_HOSTED,
    "hosted.lid": WA_DOMAIN_HOSTED_LID,
}

numbers = st.text(alphabet=DIGITS, min_size=1, max_size=20)
users = st.one_of(
    numbers,
    st.tuples(numbers, numbers).map("-".join),  # legacy group id
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=12),
)
servers = st.sampled_from(
    ["s.whatsapp.net", "c.us", "g.us", "broadcast", "newsletter", *FIXED_DOMAINS]
)
# Device and agent ids are one byte on the wire; zero is covered separately.
ids = st.none() | st.sampled_from([1, 255]) | st.integers(min_value=1, max_value=255)
zero_or_none = st.sampled_from([0, None])


def junk(alphabet: str) -> st.SearchStrategy[str]:
    """A numeric component with one character from `alphabet` in it."""
    digits = st.text(alphabet=DIGITS, max_size=3)
    return st.tuples(digits, st.sampled_from(alphabet), digits).map("".join)


BAD_CHARS = "abcxyz+-. _\u0663\u00b2"
bad_agents = junk(BAD_CHARS)
bad_devices = junk(BAD_CHARS + ":")


@settings(max_examples=100, derandomize=True)
@given(user=users, server=servers, device=ids, agent=ids)
def test_encode_then_decode_preserves_components(
    user: str, server: str, device: int | None, agent: int | None
) -> None:
    domain_type = FIXED_DOMAINS.get(server, WA_DOMAIN_WHATSAPP if agent is None else agent)
    encoded = jid_encode(user, server, device, agent)
    assert jid_decode(encoded) == FullJid(user, server, device, agent, domain_type)


@settings(max_examples=100, derandomize=True)
@given(user=users, server=st.sampled_from(list(FIXED_DOMAINS)), device=ids)
def test_domain_type_maps_back_to_server(user: str, server: str, device: int | None) -> None:
    decoded = jid_decode(jid_encode(user, server, device))
    assert decoded is not None
    assert server_from_domain_type("s.whatsapp.net", decoded.domain_type) == server


@settings(max_examples=100, derandomize=True)
@given(user=users, server=servers, device=zero_or_none, agent=zero_or_none)
def test_zero_and_none_components_are_omitted(
    user: str, server: str, device: int | None, agent: int | None
) -> None:
    assert jid_encode(user, server, device, agent) == f"{user}@{server}"


@settings(max_examples=100, derandomize=True)
@given(user=users, server=servers)
def test_explicit_zero_components_normalize_on_reencode(user: str, server: str) -> None:
    decoded = jid_decode(f"{user}_0:0@{server}")
    domain_type = FIXED_DOMAINS.get(server, WA_DOMAIN_WHATSAPP)
    assert decoded == FullJid(user, server, 0, 0, domain_type)
    assert jid_encode(user, server, decoded.device, decoded.agent) == f"{user}@{server}"


@settings(max_examples=100, derandomize=True)
@given(user=users, server=servers, bad=bad_devices)
def test_malformed_device_returns_none(user: str, server: str, bad: str) -> None:
    assert jid_decode(f"{user}:{bad}@{server}") is None


@settings(max_examples=100, derandomize=True)
@given(user=users, server=servers, bad=bad_agents, device=ids)
def test_malformed_agent_returns_none(user: str, server: str, bad: str, device: int | None) -> None:
    suffix = "" if device is None else f":{device}"
    assert jid_decode(f"{user}_{bad}{suffix}@{server}") is None
