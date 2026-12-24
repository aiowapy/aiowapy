import subprocess
import sys
from pathlib import Path

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"


def _run_example(tmp_path: Path, filename: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(EXAMPLES_DIR / filename)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_offline_routing_smoke(tmp_path: Path) -> None:
    result = _run_example(tmp_path, "offline_routing.py")

    assert result.returncode == 0, result.stderr
    assert "on_ping: ping" in result.stdout
    assert "'ping': 1 handler(s)" in result.stdout
    assert "'hello': 0 handler(s)" in result.stdout
    assert list(tmp_path.glob("*.session")) == []


def test_offline_history_smoke(tmp_path: Path) -> None:
    result = _run_example(tmp_path, "offline_history.py")

    assert result.returncode == 0, result.stderr
    assert "Chats:" in result.stdout
    assert "Bob (10000000002@s.whatsapp.net): 3 messages, last at 1700000010" in result.stdout
    assert "Alice (10000000001@s.whatsapp.net): 4 messages, last at 1700000004" in result.stdout
    assert "Newest messages with Alice:" in result.stdout
    assert "Next older page with Alice:" in result.stdout
    assert list(tmp_path.glob("*.session")) == []
