"""Run only the enumerated synthetic examples. Never run shell or live snippets."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"
SIMULATION = "usage/six-brokers.ko.md"
GUARD = """
import sys

def deny(event, args):
    if event.startswith('socket.') or event in ('builtins.input', 'subprocess.Popen'):
        raise RuntimeError('unexpected I/O from offline example')

sys.addaudithook(deny)
assert __debug__
"""


@pytest.mark.parametrize("guide,index,count", [
    ("usage/preflight.ko.md", 0, 2),
    ("usage/preflight.ko.md", 1, 2),
    ("usage/prepaper.ko.md", 0, 1),
    ("usage/streaming.ko.md", 0, 1),
    ("brokers/prepaper-accounts-2026-12-19.md", 0, 1),
    ("brokers/prepaper-orders-2026-12-19.md", 0, 1),
    (SIMULATION, 0, 2),
    (SIMULATION, 1, 2),
])
def test_keyless_python_examples(guide, index, count, tmp_path):
    source = (DOCS / guide).read_text(encoding="utf-8")
    blocks = re.findall(r"^```python\n(.*?)^```$", source, re.MULTILINE | re.DOTALL)
    assert len(blocks) == count
    native = guide == SIMULATION and index == 0
    if native:
        pytest.importorskip("_ktradelink_native")
    result = subprocess.run(
        [sys.executable, "-P", "-X", "utf8", "-c", GUARD + blocks[index]],
        cwd=tmp_path, capture_output=True, check=True, timeout=20, encoding="utf-8",
    )
    expected = [
        f"simulation {broker} 005930 71000"
        for broker in ("kis", "kiwoom", "ls", "db", "toss", "meritz")
    ] if native else []
    assert result.stdout.splitlines() == expected
