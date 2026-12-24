import asyncio

from aiowapy import F, MessageEvent, Router
from aiowapy.events import AnyEvent
from aiowapy.filters import parse_command
from aiowapy.router import Filter


def command(name: str) -> Filter:
    """Match a message whose text is the command `name`, with or without arguments."""

    def matches(event: AnyEvent) -> bool:
        parsed = parse_command(event.text) if isinstance(event, MessageEvent) else None
        return parsed is not None and parsed.command == name

    return F.custom(matches)


async def main() -> None:
    router = Router()

    @router.message(command("start"))
    async def on_start(event: MessageEvent) -> None:
        print(f"on_start: {event.text!r}")

    @router.message(command("echo"))
    async def on_echo(event: MessageEvent) -> None:
        parsed = parse_command(event.text)
        print(f"on_echo: {event.text!r} args={parsed.args if parsed else None!r}")

    # Only the first matching handler runs, so this never sees /start or /echo.
    @router.message(F.incoming & F.text.regexp(r"#\d+"))
    async def on_order(event: MessageEvent) -> None:
        print(f"on_order: {event.text!r}")

    texts = ("/start", "/echo track #7", "where is order #42?", "/start123", "hello")
    for number, text in enumerate(texts, start=1):
        event = MessageEvent(
            chat_jid="demo@example.invalid",
            sender_jid="demo@example.invalid",
            message_id=f"offline-{number}",
            text=text,
        )
        if not await router.dispatch(event):
            print(f"no handler: {text!r}")


if __name__ == "__main__":
    asyncio.run(main())
