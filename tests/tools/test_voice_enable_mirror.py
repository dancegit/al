"""The dashboard (standard library only, no import of tools/al) mirrors what `al voice LAYER enable` writes and
when it refuses: VOICE_ENABLE_PATHS, VOICE_ENABLE_REQUEST and promoted_stage must be equal in both files."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

from conftest import AL, KIT, ROOT, al
from test_al_voice import PROMOTED


def load_tool():
    loader = importlib.machinery.SourceFileLoader("al_tool_for_voice_mirror", str(AL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


def load_dashboard():
    spec = importlib.util.spec_from_file_location("al_dashboard_for_voice_mirror", KIT / "dashboard" / "dashboard.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def compiled(layer: Path) -> dict:
    return json.loads((layer / "agentic-layer.json").read_text())


def test_dashboard_mirrors_al_voice_enable(sibling, in_repo) -> None:
    tool, dash = load_tool(), load_dashboard()
    assert tuple(dash.VOICE_ENABLE_PATHS) == tuple(tool.VOICE_ENABLE_PATHS)
    assert dash.VOICE_ENABLE_REQUEST == tool.VOICE_ENABLE_REQUEST
    plain_in_repo = compiled(in_repo)
    (in_repo / "agentic.rkt").write_text(PROMOTED.format(root="..", placement='(layer in-repo #:dir "agentic")'))
    al("gen", in_repo)
    promoted = compiled(in_repo)
    own = json.loads((ROOT / "agentic" / "agentic-layer.json").read_text())
    cases = {"sibling": compiled(sibling), "in-repo without stages": plain_in_repo, "promoted in-repo": promoted,
             "al's own layer": own, "an older IR": {"name": "old"}, "not a dict": []}
    for name, ir in cases.items():
        assert dash.promoted_stage(ir) == tool.promoted_stage(ir), name
    assert tool.promoted_stage(promoted) == {"stage": "main", "from": "integration", "branch": "main"}
    assert tool.promoted_stage(compiled(sibling)) is None and tool.promoted_stage(plain_in_repo) is None
