"""al's own generated layer (agentic/) is what `al gen` writes from the current kit.

It is here, and not only in tests/tools, because test-integration runs in full for every change under
kit/, tools/, racket/ or meta/: so the zero-touch gate cannot ship a kit change that leaves agentic/
stale. `al gen --check` writes nothing and reads no git objects (it only checks that the repository
root has a `.git`, which a worktree's `.git` file satisfies), so no git variable is restored here.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_own_layer_is_regenerated_from_the_current_kit() -> None:
    env = {k: v for k, v in os.environ.items() if k != "AL_APP_ROOT"}
    env["AL_SANDBOX_OFFLINE"] = "1"
    cp = subprocess.run([str(ROOT / "tools" / "al"), "gen", str(ROOT / "agentic"), "--check"],
                        capture_output=True, text=True, timeout=900, env=env)
    assert cp.returncode == 0, "agentic/ is stale: run tools/al gen agentic and include the result\n" + cp.stdout
