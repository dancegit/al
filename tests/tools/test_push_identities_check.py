"""`al check` validates `forge.pushIdentities`: every entry must compile with Python's `re`, the engine
the runtime's identity guard (kit/runtime/adw_modules/identity_guard.py) uses."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from conftest import AL, ROOT, al

DEFAULTS = [r"^[0-9]+\+[A-Za-z0-9-]+@users\.noreply\.github\.com$", r"^adw@localhost$", r"^noreply@github\.com$"]


def _tool():
    """tools/al loaded as a module (it has no .py suffix)."""
    loader = importlib.machinery.SourceFileLoader("al_tool_for_push_identities", str(AL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


def test_invalid_push_identity_is_a_problem() -> None:
    problems = _tool().push_identity_problems({"forge": {"pushIdentities": ["^ok@example\\.com$", "(unclosed"]}})
    assert len(problems) == 1
    assert problems[0].startswith("forge #:push-identities entry 2 is not a valid regular expression: ")


def test_valid_push_identities_have_no_problem() -> None:
    tool = _tool()
    assert tool.push_identity_problems({"forge": {"pushIdentities": DEFAULTS}}) == []
    assert tool.push_identity_problems({"forge": {"kind": "none"}}) == []


def test_check_layer_reports_an_invalid_push_identity(tmp_path: Path, monkeypatch) -> None:
    tool = _tool()
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    layer = tmp_path / "layer"
    layer.mkdir()
    ir = {"codebase": {"root": "../app"}, "commands": [], "hops": [], "adws": [], "environments": [],
          "forge": {"kind": "none", "pushIdentities": ["("]}}
    (layer / "agentic-layer.json").write_text(json.dumps(ir))
    monkeypatch.setattr(tool, "compile_layer", lambda _layer: ir)
    problems = tool.check_layer(layer)
    assert any(p.startswith("forge #:push-identities entry 1 is not a valid regular expression: ") for p in problems), problems


VOCABULARY_LAYER = """#lang al
(agentic-layer #:name "defaults"
  (codebase #:root "../app" #:languages (python) (cmd test "true"))
  (agent claude-code)
  (command plan #:template plan-chore #:model-set heavy #:output path)
  (adw plan (steps (run plan #:command plan #:args ("$prompt")))){forge})
"""

needs_racket = pytest.mark.skipif(shutil.which("racket") is None, reason="racket is not on PATH")


@needs_racket
def test_vocabulary_default_equals_the_runtime_default(tmp_path: Path) -> None:
    """A layer that declares no push-identities compiles to identity_guard.DEFAULT, the list the
    runtime falls back to, so the guard behaves the same whether or not the IR carries the key."""
    if str(ROOT / "kit" / "runtime") not in sys.path:
        sys.path.insert(0, str(ROOT / "kit" / "runtime"))
    from adw_modules import identity_guard
    (tmp_path / "agentic.rkt").write_text(VOCABULARY_LAYER.format(forge=""))
    ir = json.loads(al("compile", tmp_path).stdout)
    assert ir["forge"]["pushIdentities"] == list(identity_guard.DEFAULT)


@needs_racket
def test_declared_push_identities_reach_al_check(tmp_path: Path, monkeypatch) -> None:
    """`(forge none #:push-identities ("("))` in an agentic.rkt compiles to forge.pushIdentities, and
    `al check` reports the entry that does not compile."""
    tool = _tool()
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    (tmp_path / "agentic.rkt").write_text(VOCABULARY_LAYER.format(forge='\n  (forge none #:push-identities ("("))'))
    ir = json.loads(al("compile", tmp_path).stdout)
    assert ir["forge"]["pushIdentities"] == ["("]
    (tmp_path / "agentic-layer.json").write_text(json.dumps(ir))
    problems = tool.check_layer(tmp_path)
    assert any(p.startswith("forge #:push-identities entry 1 is not a valid regular expression") for p in problems), problems
