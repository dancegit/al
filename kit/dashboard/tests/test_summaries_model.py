"""The dashboard's side of the summaries of a run's documents (dashboard.Summaries, tests/summaries_fixtures.py):
cached records are read and served without a call, what is missing is queued and never waited for, a failure
is a note that is not retried at once, the reasons summaries are off, which file is a step's artefact, and
that the cache folder is no document of the run. The call into the layer is replaced by a counting fake."""
from __future__ import annotations

import json
import threading
import time

import dashboard as d
import summaries_fixtures as sf

RUN = sf.RUN


class FakeCall:
    """Stands in for summarise_via_layer: counts, optionally blocks on `gate`, and answers by writing the
    record the runtime would write (`answer` None: a failure with `error`)."""

    def __init__(self, error: str = "", gate: threading.Event | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error, self.gate = error, gate

    def __call__(self, layer, run_id, relative):
        self.calls.append((run_id, relative))
        if self.gate is not None:
            assert self.gate.wait(20)
        if self.error:
            return {"status": "failed", "error": self.error}
        sf.write_summary(layer.path, run_id, relative, f"line of {relative}", [f"summary of {relative}"])
        return {"status": "ok"}


def site(fx, *, enabled: bool = True, call: FakeCall | None = None, **model_options):
    layer_dir = fx["layer"]
    sf.build_run(layer_dir)
    if enabled:
        sf.enable(layer_dir)
    model = d.Model([layer_dir], [], **model_options)
    model.discover()
    fake = call or FakeCall()
    model.run_summaries.call = fake
    return model, model.layers[sf.NAME], fake


def view(model, layer, path: str = "", run: str = RUN) -> dict:
    state = d.read_json(layer.path / "agents" / run / "state.json")
    return model.run_summaries.view(model, layer, run, state, d.run_documents(layer, run, state), path=path)


def settled(model, layer, path: str = "", timeout: float = 10) -> dict:
    """The view once nothing is pending."""
    deadline = time.monotonic() + timeout
    while True:
        seen = view(model, layer, path)
        states = [e["state"] for e in [*seen["documents"].values(), *seen["steps"].values()]]
        if "pending" not in states:
            return seen
        assert time.monotonic() < deadline, seen
        time.sleep(0.02)


def test_cached_summary_is_served_without_a_call(fx):
    model, layer, fake = site(fx)
    sf.summarise_all(fx["layer"])
    seen = view(model, layer, path=sf.PLAN)
    assert seen["off"] == ""
    assert seen["documents"][sf.PLAN] == {"state": "ready", "line": sf.LINES["plan-chore"],
                                         "summary": sf.SUMMARY["plan-chore"], "truncated": False, "model": sf.MODEL}
    assert seen["steps"]["ship"] == {"path": sf.PR, "state": "ready", "line": sf.LINES["ship"],
                                     "summary": sf.SUMMARY["ship"], "truncated": False, "model": sf.MODEL}
    assert {step: e["state"] for step, e in seen["steps"].items()} == {step: "ready" for step in sf.RAN}
    assert seen["documents"][sf.PR]["state"] == "ready"
    # a listed document that is no step's artefact is not made unless it is the one being viewed
    assert seen["documents"][sf.DECISION] == {"state": "none"}
    time.sleep(0.2)
    assert fake.calls == [] and not model.run_summaries.pending


def test_first_view_queues_and_never_waits(fx):
    gate = threading.Event()
    model, layer, fake = site(fx, call=FakeCall(gate=gate))
    started = time.monotonic()
    seen = view(model, layer)
    assert time.monotonic() - started < 1.0
    assert {step: e["state"] for step, e in seen["steps"].items()} == {step: "pending" for step in sf.RAN}
    assert seen["steps"]["test"]["path"] == sf.ARTEFACTS["test"]
    assert seen["documents"][sf.PLAN] == {"state": "pending"} and seen["documents"][sf.DECISION] == {"state": "none"}
    assert view(model, layer)["steps"]["build"]["state"] == "pending"           # asked again: still one queue entry
    assert view(model, layer, path=sf.DECISION)["documents"][sf.DECISION] == {"state": "pending"}   # the open document
    gate.set()
    seen = settled(model, layer)
    assert {step: e["state"] for step, e in seen["steps"].items()} == {step: "ready" for step in sf.RAN}
    assert seen["steps"]["lint"]["line"] == f"line of {sf.ARTEFACTS['lint']}"
    assert seen["documents"][sf.DECISION]["state"] == "ready"
    assert sorted(fake.calls) == sorted((RUN, path) for path in [*sf.ARTEFACTS.values(), sf.DECISION])   # one call each
    settled(model, layer)
    assert len(fake.calls) == len(sf.ARTEFACTS) + 1


def test_first_view_queues_at_most_twenty_step_artefacts(fx, monkeypatch):
    monkeypatch.setattr(d, "SUMMARY_AUTO_MAX", 3)
    gate = threading.Event()
    model, layer, _fake = site(fx, call=FakeCall(gate=gate))
    seen = view(model, layer, path=sf.PR)
    states = [e["state"] for e in seen["steps"].values()]
    assert states.count("pending") == 4 and states.count("none") == len(sf.RAN) - 4   # three, and the open document
    assert seen["steps"]["ship"]["state"] == "pending"
    gate.set()
    settled(model, layer)
    assert d.SUMMARY_AUTO_MAX == 3 and d.parse_args(["--layer", "x"]).no_summaries is False


def test_changed_document_is_pending_again_and_the_old_summary_is_not_shown(fx):
    gate = threading.Event()
    model, layer, fake = site(fx, call=FakeCall(gate=gate))
    sf.summarise_all(fx["layer"])
    assert view(model, layer)["steps"]["ship"]["line"] == sf.LINES["ship"]
    (fx["layer"] / sf.PR).write_text("# Round the cart total\n\nRewritten: the gate handed it to a person.\n")
    seen = view(model, layer)
    assert seen["steps"]["ship"] == {"path": sf.PR, "state": "pending"} and seen["documents"][sf.PR] == {"state": "pending"}
    assert sf.LINES["ship"] not in json.dumps(seen)
    assert seen["steps"]["build"]["state"] == "ready"
    gate.set()
    seen = settled(model, layer)
    assert seen["steps"]["ship"]["line"] == f"line of {sf.PR}" and fake.calls == [(RUN, sf.PR)]


def test_failure_is_a_note_and_is_not_retried_at_once(fx):
    model, layer, fake = site(fx, call=FakeCall(error="the agent is not logged in\n" + "x" * 500))
    sf.summarise_all(fx["layer"])
    plan = fx["layer"] / sf.PLAN
    plan.write_text(plan.read_text() + "\none more step\n")
    view(model, layer)
    seen = settled(model, layer)
    entry = seen["steps"]["plan-chore"]
    assert entry["state"] == "failed" and entry["note"].startswith("no summary: the agent is not logged in x")
    assert len(entry["note"]) <= len("no summary: ") + 300
    assert seen["documents"][sf.PLAN] == {k: v for k, v in entry.items() if k != "path"}
    assert seen["steps"]["build"]["state"] == "ready" and fake.calls == [(RUN, sf.PLAN)]
    for _ in range(3):                                         # the same content is not tried again at once
        assert settled(model, layer, path=sf.PLAN)["documents"][sf.PLAN]["state"] == "failed"
    assert len(fake.calls) == 1
    fake.error = ""
    plan.write_text(plan.read_text() + "\nand another\n")      # changed content is another artefact
    view(model, layer)
    assert settled(model, layer)["steps"]["plan-chore"]["line"] == f"line of {sf.PLAN}"
    assert fake.calls == [(RUN, sf.PLAN), (RUN, sf.PLAN)]
    # after SUMMARY_RETRY the same content is tried again
    fake.error = "still broken"
    build = fx["layer"] / sf.ARTEFACTS["build"]
    build.write_text("changed\n")
    view(model, layer)
    assert settled(model, layer)["steps"]["build"]["note"] == "no summary: still broken"
    with model.run_summaries.lock:
        model.run_summaries.failed = {k: (when - d.SUMMARY_RETRY - 1, why)
                                      for k, (when, why) in model.run_summaries.failed.items()}
    fake.error = ""
    assert view(model, layer)["steps"]["build"]["state"] == "pending"
    assert settled(model, layer)["steps"]["build"]["state"] == "ready"
    # a call that raises is a failure too, and the worker goes on
    def broken(_layer, _run, _relative):
        raise RuntimeError("no launcher")
    model.run_summaries.call = broken
    build.write_text("changed again\n")
    view(model, layer)
    assert settled(model, layer)["steps"]["build"]["note"] == "no summary: RuntimeError: no launcher"


def test_off_reasons_still_serve_cached_summaries(fx):
    cases = (({"read_only": True}, True, "the dashboard was started with --read-only"),
             ({"no_summaries": True}, True, "the dashboard was started with --no-summaries"),
             ({"in_container": True}, True, "the dashboard runs in a container"),
             ({}, False, "this layer was generated before summaries: run `al gen demo-shop`"))
    sf.build_run(fx["layer"])
    sf.write_summary(fx["layer"], RUN, sf.PLAN, sf.LINES["plan-chore"], sf.SUMMARY["plan-chore"])
    for options, enabled, reason in cases:
        model, layer, fake = site(fx, enabled=enabled, **options)
        if not enabled:
            (fx["layer"] / "adws" / "adw_modules" / "summaries.py").unlink(missing_ok=True)
        assert d.summaries_off(model, layer) == reason
        seen = view(model, layer, path=sf.PR)
        assert seen["off"] == reason
        assert seen["steps"]["plan-chore"]["state"] == "ready" and seen["documents"][sf.PLAN]["line"] == sf.LINES["plan-chore"]
        assert seen["steps"]["ship"] == {"path": sf.PR, "state": "off", "note": f"no summary: {reason}"}
        assert seen["documents"][sf.PR] == {"state": "off", "note": f"no summary: {reason}"}
        time.sleep(0.1)
        assert fake.calls == [] and not model.run_summaries.pending and model.run_summaries.worker is None
    model, layer, _fake = site(fx)
    assert d.summaries_off(model, layer) == ""
    (fx["layer"] / "adws" / "dispatch.py").unlink()            # the module without a launcher: an older layer too
    assert "generated before summaries" in d.summaries_off(model, layer)


def test_step_artefacts_name_one_file_per_step(fx):
    model, layer, _fake = site(fx)
    state = d.read_json(layer.path / "agents" / RUN / "state.json")
    documents = d.run_documents(layer, RUN, state)
    found = d.step_artefacts(layer, RUN, state, documents)
    assert found == sf.ARTEFACTS and list(found) == sf.RAN
    assert found["plan-chore"] == sf.PLAN                                      # a plan step → the plan
    assert found["test"].endswith("/checks/test.2.log")                        # a check → its last attempt's log
    assert not [p for p in found.values() if "gate-" in p]                     # never a gate log
    assert found["build"] == f"agents/{RUN}/build/output.txt"                  # an agent step → its output.txt
    assert found["review"] == f"agents/{RUN}/review-2/output.txt"              # the last verdict by name
    assert found["ship"] == sf.PR                                              # ship → PR.md
    assert "plan-bug" not in found and "plan-feature" not in found             # skipped steps did not run
    # ten attempts: the highest number, not the last by name
    (layer.path / "agents" / RUN / "checks" / "test.10.log").write_text("$ pytest -q\n3 passed\n")
    assert d.step_artefacts(layer, RUN, state, documents)["test"].endswith("/checks/test.10.log")
    # a script step → its last log
    scripted = json.loads(json.dumps(state))
    scripted["steps"].append({"name": "deploy", "kind": "script", "status": "passed", "started": "2026-11-01T12:00:00+00:00"})
    for number in (1, 2):
        d_path = layer.path / "agents" / RUN / "scripts" / f"deploy.{number}.log"
        d_path.parent.mkdir(exist_ok=True)
        d_path.write_text(f"deploy attempt {number}\n")
    assert d.step_artefacts(layer, RUN, scripted, documents)["deploy"] == f"agents/{RUN}/scripts/deploy.2.log"
    # a pending step has no entry, even when a file of its name exists; nor has a step that still runs
    other = "5e000002"
    paths = sf.build_run(fx["layer"], other, status="running", pending="commit")
    state = d.read_json(layer.path / "agents" / other / "state.json")
    for record in state["steps"]:
        if record["name"] == "test":
            record["status"] = "running"
    found = d.step_artefacts(layer, other, state, d.run_documents(layer, other, state))
    assert list(found) == ["classify", "plan-chore", "build", "lint"]
    assert (layer.path / paths["commit"]).is_file() and (layer.path / paths["test"]).is_file()
    # a step whose file is missing or leaves the layer has no entry
    (layer.path / paths["build"]).unlink()
    (layer.path / paths["lint"]).unlink()
    (layer.path / paths["lint"]).symlink_to(fx["secret"])
    found = d.step_artefacts(layer, other, state, d.run_documents(layer, other, state))
    assert list(found) == ["classify", "plan-chore"]
    assert d.step_artefacts(layer, other, None, []) == {}


def test_broken_record_is_ignored_and_text_is_clipped(fx):
    model, layer, fake = site(fx, no_summaries=True)
    sha = sf.sha_of(fx["layer"] / sf.PLAN)
    record = sf.write_summary(fx["layer"], RUN, sf.PLAN, "L" * 1000, [f"{n} " + "s" * 1000 for n in range(12)],
                              model="m" * 500, truncated=True)
    seen = d.read_summary(layer, RUN, sha)
    assert set(seen) == {"line", "summary", "truncated", "model"} and seen["truncated"] is True
    assert len(seen["line"]) == d.SUMMARY_LINE_CHARS == 240 and len(seen["summary"]) == d.SUMMARY_MAX_LINES == 7
    assert all(len(line) == 240 for line in seen["summary"]) and len(seen["model"]) <= 80
    good = json.loads(record.read_text())
    for broken in ("not json", "[]", json.dumps({**good, "version": 2}), json.dumps({**good, "sha256": "0" * 64}),
                   json.dumps({**good, "line": 3}), json.dumps({**good, "summary": "one string"}),
                   json.dumps({**good, "summary": ["ok", {"html": "<b>"}]}),
                   json.dumps({k: v for k, v in good.items() if k != "line"}), "x" * (d.SUMMARY_RECORD_CAP + 1)):
        record.write_text(broken)
        assert d.read_summary(layer, RUN, sha) is None, broken[:40]
        assert view(model, layer)["documents"][sf.PLAN]["state"] == "off"
    record.write_text(json.dumps({**good, "truncated": "yes", "model": None, "extra": {"a": 1}}))
    assert d.read_summary(layer, RUN, sha)["truncated"] is False and d.read_summary(layer, RUN, sha)["model"] == ""
    record.unlink()
    record.symlink_to(fx["secret"])                                    # a link out of the layer is not read
    assert d.read_summary(layer, RUN, sha) is None
    for bad in ("", "../" + sha, sha.upper(), sha[:-1]):
        assert d.read_summary(layer, RUN, bad) is None
    assert d.read_summary(layer, "nope", sha) is None
    # an empty document and one that is not text for the runtime have no summary and are never queued
    plain = d.Model([fx["layer"]], [])
    plain.discover()
    plain.run_summaries.call = fake
    (fx["layer"] / sf.DECISION).write_text("")
    (fx["layer"] / "agents" / RUN / "change.diff").write_text("--- a\n+++ b\n")
    seen = view(plain, plain.layers[sf.NAME], path=sf.DECISION)
    assert seen["documents"][sf.DECISION] == {"state": "none"}
    assert seen["documents"][f"agents/{RUN}/change.diff"] == {"state": "none"}
    assert view(plain, plain.layers[sf.NAME], path=f"agents/{RUN}/change.diff")["documents"][
        f"agents/{RUN}/change.diff"] == {"state": "none"}
    assert view(plain, plain.layers[sf.NAME], path=f"agents/{RUN}/state.json")["off"] == ""   # unlisted: not queued
    settled(plain, plain.layers[sf.NAME])
    assert not [c for c in fake.calls if c[1] in (sf.DECISION, f"agents/{RUN}/change.diff", f"agents/{RUN}/state.json")]
    assert d.file_sha(fx["layer"] / "missing.md") is None and d.file_sha(fx["layer"] / sf.PLAN) == sha


def test_summaries_folder_is_not_a_document_or_an_agent_call(fx):
    model, layer, _fake = site(fx, no_summaries=True)
    state = d.read_json(layer.path / "agents" / RUN / "state.json")
    before_documents = d.run_documents(layer, RUN, state)
    before = model.run_detail(sf.NAME, RUN)
    sf.summarise_all(fx["layer"])
    folder = fx["layer"] / "agents" / RUN / "summaries"
    (folder / "calls.jsonl").write_text(json.dumps({"t": "2026-11-01T12:00:00+00:00", "status": "ok", "cost": 0.08}) + "\n")
    assert len(list(folder.glob("*.json"))) == len(sf.ARTEFACTS)
    assert d.run_documents(layer, RUN, state) == before_documents
    assert not [e for e in before_documents if "summaries" in e["path"]]
    model.detail_cache.clear()
    after = model.run_detail(sf.NAME, RUN)
    for key in ("documents", "timeline", "agents", "graph", "summary"):
        assert after.get(key) == before.get(key), key
    assert "summaries" not in [a.get("dir") for a in after.get("agents") or []]
    assert RUN in {s["id"] for s in model.snapshot()["runs"]}
