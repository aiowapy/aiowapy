import subprocess
import sys
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "offline_commands.py"


def test_offline_commands_reports_the_matching_handler(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(EXAMPLE)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "on_start: '/start'",
        "on_echo: '/echo track #7' args='track #7'",
        "on_order: 'where is order #42?'",
        "no handler: '/start123'",
        "no handler: 'hello'",
    ]
    assert list(tmp_path.iterdir()) == []
