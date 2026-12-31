from __future__ import annotations

from pathlib import Path
from typing import get_args

import mypy.api
import pytest

import aiowapy
from aiowapy import ReceiptType, ReceiptTypeLike
from aiowapy.enums import ReceiptTypeLiteral
from aiowapy.protocol.receipts import ReceiptError, build_receipt
from aiowapy.protocol.wabinary import Node

MESSAGE = Node(tag="message", attrs={"id": "M-1", "from": "1@s.whatsapp.net"})


def test_enum_literal_and_exports_match() -> None:
    assert {member.value for member in ReceiptType} == set(get_args(ReceiptTypeLiteral))
    assert aiowapy.ReceiptType is ReceiptType
    assert aiowapy.ReceiptTypeLike == ReceiptTypeLike
    assert {"ReceiptType", "ReceiptTypeLike"} <= set(aiowapy.__all__)


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        (ReceiptType.DELIVERY, "delivery"),
        (ReceiptType.READ, "read"),
        ("delivery", "delivery"),
        ("read", "read"),
    ],
)
def test_receipt_type_is_sent_as_a_plain_string(given: ReceiptTypeLike, sent: str) -> None:
    receipt_type = build_receipt(MESSAGE, receipt_type=given).attrs["type"]

    assert receipt_type == sent
    assert type(receipt_type) is str


@pytest.mark.parametrize("given", ["retry", "played", ""])
def test_other_receipt_types_are_still_rejected(given: str) -> None:
    with pytest.raises(ReceiptError):
        build_receipt(MESSAGE, receipt_type=given)  # type: ignore[arg-type]


def test_mypy_checks_the_receipt_type(tmp_path: Path) -> None:
    snippet = tmp_path / "receipt_calls.py"
    snippet.write_text(
        "\n".join(
            [
                "from aiowapy import Client, MessageEvent, ReceiptType",
                "async def calls(c: Client, event: MessageEvent) -> None:",
                "    await c.mark_read(event)",
                '    await c.mark_read(event, receipt_type="delivery")',
                "    await c.mark_read(event, receipt_type=ReceiptType.READ)",
                "    await event.mark_read(receipt_type=ReceiptType.DELIVERY)",
                '    await c.mark_read(event, receipt_type="retry")',
                '    await event.mark_read(receipt_type="played")',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    stdout, stderr, code = mypy.api.run(
        ["--strict", "--cache-dir", str(tmp_path / ".mypy_cache"), str(snippet)]
    )
    errors = [line for line in stdout.splitlines() if ": error:" in line]
    assert code == 1, f"mypy accepted an invalid call:\n{stdout}\n{stderr}"
    assert [line.split(":")[1] for line in errors] == ["7", "8"], stdout
