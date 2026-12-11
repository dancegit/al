"""An invented site for the dashboard's Enable voice, standard library only.

  build(tmp)            a workspace ws/ with the repositories parcel-desk and tide-table and, outside it, the
                        application of charts. Layers: parcel-desk (no voice; the sibling ws/parcel-desk.al),
                        charts (voice: the General host) and tide-table (an in-repo layer ws/tide-table/agentic
                        whose definition reaches main only by promotion from integration)
  fake_al_enable(path)  a stand-in for the al tool: `doctor …` passes; `voice LAYER enable` does to the layer
                        what `al voice LAYER enable` does (the IR's voice, adws/voice/, the mock helper); with
                        FAKE_AL_FAIL=1 it fails like a layer that is not current; with FAKE_AL_HOLD=<file> it
                        waits, after its first line, until that file exists
  server_args(site)     the dashboard's arguments for the site
  fake_start(monkeypatch)  dashboard.start_via_layer recorded: a started run per request key (the same run again
                        for the same key), nothing started for real

Every name here is invented."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import start_layer
import voice_fixtures
import workspace_fixtures
from fake_exec import write_executable

KIT = Path(__file__).resolve().parents[2]
VOICE_DIR = KIT / "runtime" / "voice"
DEFINITION = '#lang al\n;; invented fixture: the IR in agentic-layer.json is hand-written\n(agentic-layer {name})\n'
FAIL_MESSAGE = "al: agentic-layer.json is not what agentic.rkt compiles to now"

FAKE = '''#!{python}
"""A stand-in for the al tool (tests): `doctor`, and `voice LAYER enable` as al does it to a layer."""
import json, os, shutil, sys, time
VOICE_IR = {voice_ir}
VOICE_DIR = {voice_dir}
RULES = {rules}
args = sys.argv[1:]
with open(os.path.abspath(__file__) + ".calls", "a") as calls:
    calls.write(json.dumps(args) + "\\n")
if args[:1] == ["doctor"]:
    print("ok")
    sys.exit(0)
if len(args) == 3 and args[0] == "voice" and args[2] == "enable":
    if os.environ.get("FAKE_AL_FAIL") == "1":
        print({fail!r}, file=sys.stderr, flush=True)
        sys.exit(1)
    layer = args[1]
    print("declared   (voice kokoro) in agentic.rkt", flush=True)
    hold = os.environ.get("FAKE_AL_HOLD")
    if hold:
        deadline = time.monotonic() + 120
        while not os.path.exists(hold):
            if time.monotonic() > deadline:
                print("fake al: hold not released", file=sys.stderr, flush=True)
                sys.exit(1)
            time.sleep(0.1)
    path = os.path.join(layer, "agentic-layer.json")
    with open(path) as handle:
        data = json.load(handle)
    data["voice"] = VOICE_IR
    target = os.path.join(layer, "adws", "voice")
    if not os.path.isdir(target):
        shutil.copytree(VOICE_DIR, target, ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(layer, "mock"), exist_ok=True)
    with open(os.path.join(layer, "mock", "helper.json"), "w") as handle:
        json.dump({{"rules": [{{"when": w, "reply": r}} for w, r in RULES],
                   "default": {{"say": "I can tell you about runs, or prepare one."}}}}, handle, indent=1)
    with open(path, "w") as handle:
        json.dump(data, handle, indent=1)
    with open(os.path.join(layer, "agentic.rkt"), "a") as handle:
        handle.write("  (voice kokoro)\\n")
    print("voice is enabled", flush=True)
    sys.exit(0)
sys.exit(2)
'''


def fake_al_enable(path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_executable(path, FAKE.format(python=sys.executable, voice_ir=repr(start_layer.VOICE_IR),
                                       voice_dir=repr(str(VOICE_DIR)),
                                       rules=repr([list(rule) for rule in voice_fixtures.DEFAULT_RULES]),
                                       fail=FAIL_MESSAGE))
    return path


def calls(path: Path) -> list[list[str]]:
    record = Path(str(path) + ".calls")
    if not record.is_file():
        return []
    return [json.loads(line) for line in record.read_text().splitlines() if line.strip()]


def _promoted(data: dict[str, Any]) -> None:
    """tide-table: an in-repo layer (dir agentic, codebase ..) whose main is a stage agents may not merge into,
    fed by the promotion integration → main; its workflow ship-it ships without a person."""
    data["layer"] = {"kind": "in-repo", "dir": "agentic", "app": ".."}
    data["codebase"]["root"] = ".."
    data["codebase"]["defaultBranch"] = "main"
    data["stages"] = [{"name": "integration", "branch": "integration", "from": "main", "agentsMayMerge": True},
                      {"name": "main", "branch": "main", "agentsMayMerge": False}]
    data["promotions"] = [{"from": "integration", "to": "main", "gate": "human"}]


def build(tmp_path: Path) -> dict[str, Any]:
    """→ {"ws", "parcel-desk", "tide-table", "charts", "parcel-desk-app", "tide-table-app", "al", "tmp"}."""
    root = Path(tmp_path)
    ws = root / "ws"
    parcel_app = workspace_fixtures.make_repo(ws, "parcel-desk", {"README.md": "# parcel-desk\n"})
    tide_app = workspace_fixtures.make_repo(ws, "tide-table", {"README.md": "# tide-table\n"})
    charts_app = start_layer.build_app(root / "elsewhere")
    parcel = start_layer.build_layer(ws, "parcel-desk", parcel_app, None, port_base=29300)
    (parcel / "agentic.rkt").write_text(DEFINITION.format(name="parcel-desk"))
    charts = start_layer.build_layer(root / "layers", "charts", charts_app, None, port_base=29350, voice=True)
    (charts / "agentic.rkt").write_text(DEFINITION.format(name="charts"))
    built = start_layer.build_layer(root / "staging", "tide-table", tide_app, None, port_base=29400, change=_promoted)
    tide = tide_app / "agentic"
    shutil.move(str(built), str(tide))
    (tide / "agentic.rkt").write_text(DEFINITION.format(name="tide-table"))
    al = fake_al_enable(root / "bin" / "al")
    site = {"ws": ws, "parcel-desk": parcel, "tide-table": tide, "charts": charts, "parcel-desk-app": parcel_app,
            "tide-table-app": tide_app, "al": al, "tmp": root}
    import dashboard as d
    model = model_for(site)
    entry = model.workspace.entry("parcel-desk")
    assert entry is not None and entry.state == "layer", entry
    assert d.voice_enable_entry(model, model.layers["parcel-desk"]) is entry
    return site


def model_for(site: dict[str, Any], **flags: Any) -> Any:
    """A Model over the three layers with the workspace and the fake al, read once."""
    import dashboard as d
    ws = d.Workspace([site["ws"]], 1, None)
    ws.refresh()
    script = voice_fixtures.fake_script(Path(site["tmp"]) / "voice-fake.json", [])
    flags.setdefault("al", site["al"])
    model = d.Model([site["parcel-desk"], site["charts"], site["tide-table"]], [], workspace=ws,
                    voice_dir=Path(site["tmp"]) / "voice", voice_fake=script, **flags)
    model.discover()
    model.tick()
    return model


def server_args(site: dict[str, Any], *flags: str) -> list[str]:
    fake = voice_fixtures.fake_script(Path(site["tmp"]) / "voice" / "fake.json", [])
    args = [arg for name in ("parcel-desk", "charts", "tide-table") for arg in ("--layer", str(site[name]))]
    return [*args, "--workspace", str(site["ws"]), "--jobs-dir", str(Path(site["tmp"]) / "jobs"),
            "--voice-dir", str(Path(site["tmp"]) / "voice" / "conversations"), "--voice-fake", str(fake),
            "--al", str(site["al"]), *flags]


def fake_start(monkeypatch: Any) -> list[dict[str, Any]]:
    """dashboard.start_via_layer recorded: each request appended; a new request key starts run 7ide0001, …,
    the same key again answers its run with `existing`. → the requests."""
    import dashboard as d
    requests: list[dict[str, Any]] = []
    runs: dict[str, str] = {}

    def fake(layer, request, timeout=d.START_TIMEOUT):
        requests.append({"layer": layer.key, **request})
        key = request["request_key"]
        existing = key in runs
        if not existing:
            runs[key] = f"7ade{len(runs) + 1:04d}"
        return 0, {"status": "started", "run_id": runs[key], "existing": existing}, ""

    monkeypatch.setattr(d, "start_via_layer", fake)
    return requests
