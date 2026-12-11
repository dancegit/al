"""Runs that change the same area or hot file wait their turn (adw_modules/overlap.py): the settings of
templates/areas.json, the paths a plan or a request names, who blocks whom, the gate after planning,
the override, the slot hand-back (slots.released), the refresh before build (freshen.refresh_base)
and the note of a start (launch.start)."""
from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from adw_modules import freshen, ir, launch, overlap, slots, state as state_module
from adw_modules.errors import LayerError
from adw_modules.state import ADWState

AREAS = {"version": 1, "serialize": True,
         "areas": {"storefront": ["shop/**"], "billing": ["billing/**"]}, "hot": ["shop/static/app.js"]}
FIRST, SECOND, THIRD = "1a2b3c4d", "2b3c4d5e", "3c4d5e6f"
ADW = {"name": "build-it", "agent": "mock", "review": "auto", "environment": ["worktree"], "classes": [],
       "steps": [{"name": "plan", "kind": "run", "command": "plan"}, {"name": "build", "kind": "run",
                                                                     "command": "build"}]}
STACK = SimpleNamespace(sandbox=None, read_only=False)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _layer(make_layer, areas: dict | None = AREAS, **ir_overrides) -> Path:
    layer = make_layer({
        "agents": [{"id": "mock", "kind": "mock", "scriptDir": "mock", "status": "stable", "timeout": 20}],
        "commands": [{"name": n, "template": t, "modelSet": "base", "output": o} for n, t, o in (
            ("plan", "plan", "path"), ("build", "build", "text"), ("review", "review", "json"))],
        "adws": [ADW], **ir_overrides})
    if areas is not None:
        (layer / "templates").mkdir(exist_ok=True)
        (layer / "templates" / "areas.json").write_text(json.dumps(areas, indent=2) + "\n", encoding="utf-8")
    return layer


def _other(layer: Path, run_id: str, record: dict, status: str = "running") -> None:
    """Another run's state.json with an overlap record (its liveness: a hold_run the test takes)."""
    state = ADWState(adw_id=run_id, adw="build-it", prompt="other", status=status)
    state.overlap = record
    state.save(layer)


def _plan(layer: Path, state: ADWState, text: str) -> None:
    path = layer / "specs" / f"plan-{state.adw_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    state.plan = str(path)


@pytest.fixture
def held():
    locks: list = []
    yield locks
    for lock in locks:
        lock.release()


def test_no_file_means_serialize_on_and_nothing_declared(make_layer):
    layer = _layer(make_layer, areas=None)
    assert overlap.settings(layer) == {"version": 1, "serialize": True, "areas": {}, "hot": []}
    assert overlap.usable(layer) == (overlap.DEFAULTS, "")


@pytest.mark.parametrize("text", [
    "not json",
    json.dumps({"version": 1, "areas": {}, "colour": "red"}),
    json.dumps({"version": 1, "areas": {"Store Front": ["shop/**"]}}),
    json.dumps({"version": 1, "serialize": "yes"}),
])
def test_broken_or_unknown_settings_name_the_file(make_layer, text):
    layer = _layer(make_layer, areas=None)
    (layer / "templates").mkdir(exist_ok=True)
    (layer / "templates" / "areas.json").write_text(text, encoding="utf-8")
    with pytest.raises(LayerError, match="templates/areas.json"):
        overlap.settings(layer)
    data, problem = overlap.usable(layer)
    assert data == overlap.DEFAULTS and "templates/areas.json" in problem


def test_paths_named_in_a_plan_map_to_areas_and_hot_files():
    text = ("# Plan\n\n- `shop/static/app.js`: the cart button.\n- Update billing/invoice.py, then run "
            "`--flag` and see https://example.org/a/b and /etc/passwd and ../secret/x.py and ~/notes.md.\n")
    paths = overlap.named_paths(text)
    assert paths == ["shop/static/app.js", "billing/invoice.py"]
    assert overlap.keys(AREAS, ["shop/static/app.js"]) == {
        "areas": ["storefront"], "hot": ["shop/static/app.js"], "paths": ["shop/static/app.js"]}
    assert overlap.keys(AREAS, ["billing/invoice.py"])["areas"] == ["billing"]
    assert overlap.keys(AREAS, overlap.named_paths("Tidy the README and docs/guide.md")) == {
        "areas": [], "hot": [], "paths": []}


def test_request_text_gives_the_estimate(make_layer):
    layer = _layer(make_layer)
    estimate = overlap.of_request(layer, "Make the cart button in shop/static/app.js blue.")
    assert estimate["areas"] == ["storefront"] and estimate["hot"] == ["shop/static/app.js"]


def test_reason_prefers_the_area_then_the_hot_file():
    assert overlap.reason({"areas": ["storefront"], "hot": ["shop/static/app.js"]},
                          {"areas": ["billing", "storefront"], "hot": ["shop/static/app.js"]}) == "same area: storefront"
    assert overlap.reason({"areas": [], "hot": ["tools/cli.py"]}, {"areas": ["x"], "hot": ["tools/cli.py"]}) == \
        "same hot file: tools/cli.py"
    assert overlap.reason({"areas": ["billing"], "hot": []}, {"areas": ["storefront"], "hot": []}) == ""


def test_a_claimed_live_run_blocks_and_an_ended_or_dead_one_does_not(make_layer, held):
    layer = _layer(make_layer)
    mine = {"areas": ["storefront"], "hot": []}
    claim = {"areas": ["storefront"], "hot": [], "claimed": state_module.now()}
    _other(layer, FIRST, claim)
    assert overlap.blockers(layer, SECOND, mine, state_module.now()) == []          # nobody holds run.lock
    held.append(state_module.hold_run(layer, FIRST))
    assert overlap.blockers(layer, SECOND, mine, state_module.now()) == [{"id": FIRST, "reason": "same area: storefront"}]
    _other(layer, FIRST, claim, status="passed")
    assert overlap.blockers(layer, SECOND, mine, state_module.now()) == []          # ended
    _other(layer, FIRST, claim)
    held.pop().release()
    assert overlap.blockers(layer, SECOND, mine, state_module.now()) == []          # died


def test_an_earlier_waiter_goes_first_and_a_later_one_never_blocks_it(make_layer, held):
    layer = _layer(make_layer)
    mine = {"areas": ["storefront"], "hot": []}
    early, late = "2026-12-01T10:00:00+00:00", "2026-12-01T10:05:00+00:00"
    _other(layer, FIRST, {**mine, "queued": early})
    _other(layer, SECOND, {**mine, "queued": late})
    held += [state_module.hold_run(layer, FIRST), state_module.hold_run(layer, SECOND)]
    assert overlap.blockers(layer, FIRST, mine, early) == []
    assert overlap.blockers(layer, SECOND, mine, late) == [{"id": FIRST, "reason": "same area: storefront"}]
    _other(layer, SECOND, {**mine, "queued": early})                                 # equal stamps: by run id
    assert overlap.blockers(layer, FIRST, mine, early) == []
    assert overlap.blockers(layer, SECOND, mine, early) == [{"id": FIRST, "reason": "same area: storefront"}]


def test_a_run_still_planning_never_blocks(make_layer, held):
    layer = _layer(make_layer)
    _other(layer, FIRST, {"estimate": {"areas": ["storefront"], "hot": [], "paths": ["shop/a.py"]}})
    held.append(state_module.hold_run(layer, FIRST))
    assert overlap.blockers(layer, SECOND, {"areas": ["storefront"], "hot": []}, state_module.now()) == []


def test_gate_claims_at_once_without_overlap_and_records_no_step(make_layer, held):
    layer_dir = _layer(make_layer)
    _other(layer_dir, FIRST, {"areas": ["billing"], "hot": [], "claimed": state_module.now()})
    held.append(state_module.hold_run(layer_dir, FIRST))
    layer = ir.load(layer_dir)
    state = ADWState(adw_id=SECOND, adw="build-it", prompt="the cart")
    _plan(layer_dir, state, "# Plan\n\n- `shop/static/app.js`\n")
    assert overlap.gate(layer, state, ADW, STACK) is None
    assert state.overlap["claimed"] and state.overlap["areas"] == ["storefront"]
    assert not [r for r in state.steps if r["name"] == "overlap"]
    saved = json.loads((layer_dir / "agents" / SECOND / "state.json").read_text())
    assert saved["overlap"]["claimed"] == state.overlap["claimed"]


@pytest.mark.parametrize("areas", [{**AREAS, "serialize": False}, None, {"version": 1}])
def test_gate_is_skipped_when_serialize_is_off_or_nothing_is_declared(make_layer, held, areas):
    layer_dir = _layer(make_layer, areas=areas)
    _other(layer_dir, FIRST, {"areas": ["storefront"], "hot": [], "claimed": state_module.now()})
    held.append(state_module.hold_run(layer_dir, FIRST))
    layer = ir.load(layer_dir)
    state = ADWState(adw_id=SECOND, adw="build-it", prompt="change shop/static/app.js")
    _plan(layer_dir, state, "# Plan\n\n- `shop/static/app.js`\n")
    overlap.at_start(layer, state)
    assert overlap.gate(layer, state, ADW, STACK) is None
    state.save(layer_dir)
    assert state.overlap == {}
    assert "overlap" not in json.loads((layer_dir / "agents" / SECOND / "state.json").read_text())


@pytest.mark.parametrize("how", ["go", "parallel"])
def test_go_file_and_parallel_override_claim_at_once(make_layer, held, how):
    layer_dir = _layer(make_layer)
    _other(layer_dir, FIRST, {"areas": ["storefront"], "hot": [], "claimed": state_module.now()})
    held.append(state_module.hold_run(layer_dir, FIRST))
    layer = ir.load(layer_dir)
    state = ADWState(adw_id=SECOND, adw="build-it", prompt="the cart")
    _plan(layer_dir, state, "# Plan\n\n- `shop/static/app.js`\n")
    state.save(layer_dir)
    probe = ADWState(adw_id=THIRD, adw="build-it", prompt="the cart")
    _plan(layer_dir, probe, "# Plan\n\n- `shop/static/app.js`\n")
    assert overlap.gate(layer, probe, ADW, STACK) == {"id": FIRST, "reason": "same area: storefront"}
    if how == "go":
        overlap.go(layer_dir, SECOND, "pat")
    else:
        state.overlap["override"] = {"who": "sam", "via": "start", "at": state_module.now()}
    assert overlap.gate(layer, state, ADW, STACK) is None
    assert state.overlap["claimed"]
    assert state.overlap["override"]["who"] == ("pat" if how == "go" else "sam")
    assert state.overlap["override"]["via"] == ("al overlap" if how == "go" else "start")
    assert "did not wait (override by" in overlap.summary_line(state)
    with pytest.raises(LayerError):
        overlap.go(layer_dir, "9f9f9f9f", "pat")


def test_released_gives_the_slot_back_and_takes_one_again(make_layer):
    layer = ir.load(_layer(make_layer, concurrency={"maxRuns": 1, "maxAgents": 1, "maxChecks": 1,
                                                    "waitSeconds": 5}))
    who = f"adw {SECOND}"
    with slots.slot(layer, "runs", who):
        assert slots.free_slots(layer, "runs") == 0
        with slots.released(layer, "runs", who):
            assert slots.free_slots(layer, "runs") == 1
        assert slots.free_slots(layer, "runs") == 0
    assert slots.free_slots(layer, "runs") == 1
    with slots.released(layer, "runs", "adw 00000000"):   # no slot held: nothing happens
        assert slots.free_slots(layer, "runs") == 1


def test_at_start_proceeds_when_the_blocker_ends_before_the_lookup(make_layer, held, monkeypatch, capsys):
    layer_dir = _layer(make_layer)
    _other(layer_dir, FIRST, {"areas": ["storefront"], "claimed": state_module.now()})
    held.append(state_module.hold_run(layer_dir, FIRST))
    layer = ir.load(layer_dir)
    real = overlap.live_runs
    calls: list[int] = []

    def ends_in_between(layer_dir, but):   # the blocker is live inside blockers(), gone at the lookup
        calls.append(1)
        return real(layer_dir, but) if len(calls) == 1 else []

    monkeypatch.setattr(overlap, "live_runs", ends_in_between)
    state = ADWState(adw_id=SECOND, adw="build-it", prompt="change shop/static/app.js")
    overlap.at_start(layer, state)
    assert len(calls) == 2
    assert state.overlap["estimate"]
    assert "will wait" not in capsys.readouterr().out


def test_released_takes_the_next_free_slot_before_a_new_start_and_past_the_limit(tmp_path, monkeypatch):
    monkeypatch.delenv(slots.SLOTS_DIR_ENV, raising=False)
    def layer(wait: int) -> SimpleNamespace:
        return SimpleNamespace(layer_dir=str(tmp_path), ir={"concurrency": {"maxRuns": 1, "waitSeconds": wait}})

    layer_r, layer_n = layer(1), layer(30)
    outcome: dict[str, object] = {}

    def new_start() -> None:
        try:
            outcome["n"] = slots._acquire(layer_n, "runs", "adw N", poll=0.05)
        except Exception as error:   # recorded and asserted on below
            outcome["n_error"] = error

    who = "adw R"
    with slots.slot(layer_r, "runs", who, poll=0.05):
        holding = slots.released(layer_r, "runs", who, poll=0.05)
        holding.__enter__()
        blocker = slots._acquire(layer_r, "runs", "adw B", poll=0.05)

        def returning() -> None:
            try:
                holding.__exit__(None, None, None)
                outcome["r"] = slots._HELD[("runs", who)]["handle"]
            except Exception as error:
                outcome["r_error"] = error

        thread_r = threading.Thread(target=returning)
        thread_r.start()
        time.sleep(0.3)
        thread_n = threading.Thread(target=new_start)
        thread_n.start()
        time.sleep(1.6)   # past R's waitSeconds
        slots._release("runs", blocker[0], blocker[1], "adw B", time.monotonic())
        thread_r.join(timeout=10)
        assert not thread_r.is_alive()
        assert "r_error" not in outcome, outcome.get("r_error")
        assert outcome.get("r") is not None
        assert "n" not in outcome and "n_error" not in outcome
    thread_n.join(timeout=10)
    assert not thread_n.is_alive()
    assert "n_error" not in outcome, outcome.get("n_error")
    index, handle = outcome["n"]
    slots._release("runs", index, handle, "adw N", time.monotonic())


def _behind_main(make_layer, app_repo):
    layer = ir.load(_layer(make_layer))
    _git(app_repo, "checkout", "-q", "-b", "side")   # main is free for a helper worktree
    worktree = app_repo.parent / "run-tree"
    _git(app_repo, "worktree", "add", "-q", "-b", "feature/run", str(worktree), "main")
    start = _git(app_repo, "rev-parse", "main")
    helper = app_repo.parent / "main-tree"
    _git(app_repo, "worktree", "add", "-q", str(helper), "main")
    (helper / "app.py").write_text("print('delivered by the other run')\n")
    _git(helper, "commit", "-qam", "other run: app.py")
    _git(app_repo, "worktree", "remove", "--force", str(helper))
    state = ADWState(adw_id=SECOND, adw="build-it", prompt="x", worktree=str(worktree), branch="feature/run",
                     dry_run=True, start_base=start)
    return layer, state, worktree


def test_refresh_base_fast_forwards_onto_the_target(make_layer, app_repo):
    layer, state, worktree = _behind_main(make_layer, app_repo)
    record = freshen.refresh_base(layer, state, STACK, "overlap")
    main = _git(app_repo, "rev-parse", "main")
    assert record["merged"] is True and record["behind"] == 1 and record["head"] == main
    assert _git(worktree, "rev-parse", "HEAD") == main
    assert state.start_base == main


def test_refresh_base_that_cannot_merge_leaves_the_tree_and_says_so(make_layer, app_repo):
    layer, state, worktree = _behind_main(make_layer, app_repo)
    (worktree / "app.py").write_text("print('the run')\n")
    before = state.start_base
    record = freshen.refresh_base(layer, state, STACK, "overlap")
    assert record["merged"] is False and record["behind"] == 1
    assert "freshen-review" in record["note"]
    assert (worktree / "app.py").read_text() == "print('the run')\n"
    assert state.start_base == before


class _Spawn:
    def __init__(self):
        self.calls: list = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        return SimpleNamespace(pid=4242, wait=lambda: 0)


def test_start_says_the_run_will_wait(make_layer, held):
    layer_dir = _layer(make_layer)
    _other(layer_dir, FIRST, {"areas": ["storefront"], "hot": ["shop/static/app.js"], "claimed": state_module.now()})
    held.append(state_module.hold_run(layer_dir, FIRST))
    layer = ir.load(layer_dir)
    note = "it will wait after planning for run 1a2b3c4d (same area: storefront)"
    target = launch.resolve_target(layer, "/build-it Make the button in shop/static/app.js blue")
    spawn = _Spawn()
    result = launch.start(layer, target, target.prompt, request_key="key-overlap-0001", spawn=spawn)
    assert result["status"] == "started", result
    assert note in result["queued"] and note in result["overlap"]
    assert "--parallel" not in spawn.calls[-1]
    result = launch.start(layer, target, target.prompt, request_key="key-overlap-0002", spawn=spawn,
                          parallel=True, again=True)
    assert result["status"] == "started", result
    assert result["overlap"] == "" and note not in result["queued"]
    assert "--parallel" in spawn.calls[-1]
