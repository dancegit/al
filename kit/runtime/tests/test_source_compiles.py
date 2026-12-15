"""Every Python file under kit/ compiles without a SyntaxWarning: an invalid escape sequence such as
`\\`` in a docstring is a warning on Python 3.12 and an error in a later release."""
from __future__ import annotations

import warnings
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
SKIP = {"__pycache__", ".venv", "node_modules", "shots"}


def test_kit_python_has_no_invalid_escape_sequences():
    problems, compiled = [], 0
    for path in sorted(KIT.rglob("*.py")):
        if SKIP & set(path.relative_to(KIT).parts):
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            try:
                compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
            except SyntaxError as e:
                problems.append(f"{path.relative_to(KIT)}:{e.lineno}: {e.msg}")
        compiled += 1
    assert compiled >= 100, f"only {compiled} Python files found under {KIT}"
    assert problems == []
