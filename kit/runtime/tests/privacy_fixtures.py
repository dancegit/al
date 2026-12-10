"""Stand-ins for the privacy gate's two inputs (adw_modules/privacy.py): a fake gitleaks and a
temporary denylist. Tests use invented words only; no test reads a person's own denylist."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable
from fake_exec import write_executable

NEVER_MATCHES = "zzqx-never-matches-zzqx"

_SCRIPT = """#!{python}
import json, sys
FINDINGS = json.loads({findings!r})
EXIT = {exit_code!r}
RECORD = {record!r}
OUTPUT = {output!r}
argv = sys.argv[1:]
if "stdin" in argv[:1]:
    sys.stdin.read()
if RECORD:
    with open(RECORD, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(argv) + "\\n")
if "--report-path" in argv:
    with open(argv[argv.index("--report-path") + 1], "w", encoding="utf-8") as handle:
        json.dump(FINDINGS, handle)
if OUTPUT:
    print(OUTPUT)
    print(OUTPUT, file=sys.stderr)
sys.exit(EXIT if EXIT is not None else (1 if FINDINGS else 0))
"""


def finding(rule: str, file: str, line: int, commit: str = "", **extra: Any) -> dict[str, Any]:
    """One row of a gitleaks report, as gitleaks writes it with --redact."""
    return {"RuleID": rule, "File": file, "StartLine": line, "Commit": commit, "Secret": "REDACTED", **extra}


def fake_gitleaks(directory: Path, findings: Iterable[dict[str, Any]] = (), exit_code: int | None = None,
                  record: Path | None = None, output: str = "") -> Path:
    """An executable `gitleaks` in `directory`: writes `findings` to its --report-path as JSON, appends
    its arguments as one JSON line to `record`, prints `output` (stdout and stderr) and exits
    `exit_code`, else 1 with findings and 0 without."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "gitleaks"
    write_executable(path, _SCRIPT.format(python=sys.executable, findings=json.dumps(list(findings)), exit_code=exit_code,
                                          record=str(record) if record else "", output=output))
    return path


def denylist(directory: Path, *patterns: str) -> Path:
    """A denylist file in `directory` with one pattern per line."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "private-denylist.txt"
    path.write_text("".join(f"{pattern}\n" for pattern in patterns), encoding="utf-8")
    return path
