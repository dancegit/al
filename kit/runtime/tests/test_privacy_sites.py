"""No ungated push in the runtime: every function that runs `git push` to a remote calls the privacy
gate first, and ship and the handoff (protected: ship.py) are gated from their callers."""
from __future__ import annotations

import ast
from pathlib import Path

MODULES = Path(__file__).resolve().parents[1] / "adw_modules"
PROTECTED = {"ship.py", "gitsafe.py", "envs.py", "review.py"}   # read by the gate, never edited
# functions that hold a push and are gated elsewhere, each with why
EXCEPTIONS = {
    ("promotion.py", "_push"): "the one helper every promotion push goes through: every caller gates first",
    ("shipapproval.py", "_fast_forward"): "pushes to `.`, the same repository: nothing leaves the machine",
}
GATES = {"before_push", "_gate_push"}


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _own_nodes(function: ast.AST):
    """The nodes of a function, without those of functions nested in it."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _pushes(function: ast.AST) -> bool:
    return any(isinstance(node, ast.List) and any(isinstance(item, ast.Constant) and item.value == "push"
                                                  for item in node.elts) for node in _own_nodes(function))


def _called(function: ast.AST) -> set[str]:
    names = set()
    for node in _own_nodes(function):
        if isinstance(node, ast.Call):
            names.add(node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", ""))
    return names


def _callers(tree: ast.AST, name: str) -> list[ast.AST]:
    return [function for function in _functions(tree) if name in _called(function)]


def test_every_push_in_the_runtime_is_gated():
    ungated, seen = [], set()
    for path in sorted(MODULES.glob("*.py")):
        if path.name in PROTECTED:
            continue
        for function in _functions(ast.parse(path.read_text(encoding="utf-8"))):
            if not _pushes(function):
                continue
            key = (path.name, function.name)
            seen.add(key)
            if key not in EXCEPTIONS and not (_called(function) & GATES):
                ungated.append(f"{path.name}:{function.lineno} {function.name}")
    assert ungated == [], f"git push without the privacy gate: {ungated}"
    assert set(EXCEPTIONS) <= seen, "an exception that no longer pushes must be removed from the list"
    assert {name for name, _function in seen} >= {"delivery.py", "promotion.py", "shipapproval.py", "selfrun.py"}
    # the exception `promotion._push`: each caller gates before it calls, unless it only deletes a ref
    promotion = ast.parse((MODULES / "promotion.py").read_text(encoding="utf-8"))
    for caller in _callers(promotion, "_push"):
        refspecs = [ast.unparse(node.args[2]) for node in _own_nodes(caller)
                    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_push"]
        if all(spec.lstrip("f")[1:].startswith(":refs/") for spec in refspecs):
            continue   # `:refs/heads/…` deletes a ref on the remote: nothing is sent
        assert "_gate_push" in _called(caller), f"promotion.{caller.name} calls _push without _gate_push"


def test_ship_and_handoff_are_gated_from_their_callers():
    for module, gate, guarded in (("steps.py", "before_ship", "ship"), ("runner.py", "before_handoff", "handoff")):
        tree = ast.parse((MODULES / module).read_text(encoding="utf-8"))
        callers = [function for function in _functions(tree) if any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == guarded
            and getattr(node.func.value, "id", "") == "ship" for node in _own_nodes(function))]
        assert callers, f"{module} no longer calls ship.{guarded}"
        for function in callers:
            lines = {node.func.attr: node.lineno for node in _own_nodes(function)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                     and getattr(node.func.value, "id", "") in ("privacy", "ship")}
            assert gate in lines and lines[gate] < lines[guarded], f"{module}:{function.name} calls ship.{guarded} ungated"
    forge = ast.parse((MODULES / "forge.py").read_text(encoding="utf-8"))
    [get_client] = [function for function in _functions(forge) if function.name == "get_client"]
    assert "guard" in _called(get_client), "forge.get_client returns an unguarded client"
