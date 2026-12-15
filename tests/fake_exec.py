"""Write a test's stand-in program (a fake curl, podman, ssh, test.sh …) so it can be exec'd at once.

A file the test process opens for writing can be inherited by a child that another thread forks
during the write (a dashboard server's workers start subprocesses in the background). Until that
child execs, it holds a writable descriptor on the file, and the kernel refuses to exec the file
(ETXTBSY, "Text file busy"). Renaming a file written in-process does not help: the descriptor refers
to the inode, not the name. So executables are written by a short child process, under a temporary
name, made executable and renamed into place; the test process never holds a writable descriptor on
them. The rename also gives an overwritten file a fresh inode, so a program still running from the
old file does not block the write."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# taken when the module is imported: a test that empties PATH (to control which tools are found) still
# gets its fakes written, by this sh with cat, chmod and mv from the PATH the suite started with
_PATH = os.environ.get("PATH") or os.defpath
_SH = shutil.which("sh", path=_PATH) or "/bin/sh"


def write_executable(path: Path, content: str | bytes, mode: int = 0o755) -> Path:
    path = Path(path)
    data = content.encode("utf-8") if isinstance(content, str) else content
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_SH, "-c", 'cat > "$1.tmp" && chmod "$2" "$1.tmp" && mv -f "$1.tmp" "$1"',
                    "sh", str(path), format(mode, "o")],
                   input=data, env={"PATH": _PATH}, check=True, capture_output=True, timeout=30)
    return path
