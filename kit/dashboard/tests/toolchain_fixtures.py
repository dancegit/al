"""A layer for the dashboard's Toolchain tests, written as code so every byte is reviewable:

  agentic-layer.json               fixtures.IR, with the codebase cmd `test` declared
                                   #:interpreter (host-tool py): its IR carries "hostTool": "py"
  agents/settings/toolchain.json   only with `tools` (written by the dashboard's own write_toolchain_setting)

Nothing here is real: invented names; tool directories are the tests' temporary directories.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import dashboard
import fixtures

NAME = "demo-shop"
TOOL = "py"


def build_toolchain_site(root: Path, *, tools: dict[str, str] | None = None) -> dict:
    """root/demo-shop.al: the layer whose cmd `test` uses host tool `py`, and its toolchain.json when given."""
    layer = Path(root) / "demo-shop.al"
    ir = copy.deepcopy(fixtures.IR)
    for cmd in ir["codebase"]["commands"]:
        if cmd["name"] == "test":
            cmd["hostTool"] = TOOL
    fixtures.write(layer / "agentic-layer.json", json.dumps(ir, indent=2))
    if tools is not None:
        dashboard.write_toolchain_setting(layer, tools)
    return {"layer": layer}
