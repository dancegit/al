"""`al voice LAYER enable|setup|doctor`, and the voice helper's files in `al gen` and `al check`.

The downloads come from a local http.server serving small stand-in files; AL_VOICE_MANIFEST points the
service at a test manifest with their real sha256 and AL_VOICE_CACHE / AL_KOKORO_CACHE at a temporary cache,
so nothing is fetched from the internet and the user's cache is never touched."""
from __future__ import annotations

import functools
import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import threading
from pathlib import Path

import pytest

from conftest import AL, KIT, LAYER_TEMPLATE, al, git, sh, status, write_executable

FILES = {"whisper": {"config.json": b'{"a": 1}\n', "model.bin": b"M" * 300_000, "tokenizer.json": b"{}\n",
                     "vocabulary.txt": b"a\nb\n"},
         "kokoro": {"kokoro-v1.0.int8.onnx": b"K" * 200_000, "voices-v1.0.bin": b"V" * 50_000}}
REPO, REVISION = "Systran/faster-whisper-base.en", "0123456789abcdef"


def voice_layer(app: Path, clause: str = "(voice kokoro)") -> Path:
    layer = app.parent / "notes.al"
    layer.mkdir(exist_ok=True)
    (layer / "agentic.rkt").write_text(LAYER_TEMPLATE.format(root="../notes", placement=f"(layer sibling)\n  {clause}"))
    al("gen", layer)
    return layer


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def files_server(tmp_path: Path):
    """A local server of the stand-in model files; yields (base url, list of requested paths)."""
    root = tmp_path / "served"
    for name, data in FILES["whisper"].items():
        path = root / REPO / "resolve" / REVISION / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for name, data in FILES["kokoro"].items():
        path = root / "kokoro" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    requested: list[str] = []

    class Handler(_Quiet):
        def do_GET(self) -> None:  # noqa: N802
            requested.append(self.path)
            super().do_GET()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", requested
    server.shutdown()


def write_manifest(tmp_path: Path, base: str, wrong: str | None = None) -> Path:
    def entry(data: bytes, name: str) -> dict:
        digest = hashlib.sha256(data).hexdigest()
        return {"bytes": len(data), "sha256": "0" * 64 if name == wrong else digest}
    manifest = {"version": 1, "endpoint": base,
                "whisper": {"base.en": {"repo": REPO, "revision": REVISION,
                                        "files": {n: entry(d, n) for n, d in FILES["whisper"].items()}}},
                "kokoro": {"release": f"{base}/kokoro", "model": "kokoro-v1.0.int8.onnx",
                           "files": {**{n: entry(d, n) for n, d in FILES["kokoro"].items()},
                                     "kokoro-v1.0.onnx": {"bytes": 10, "sha256": "1" * 64, "optional": True}}}}
    path = tmp_path / "models.json"
    path.write_text(json.dumps(manifest))
    return path


def voice_env(tmp_path: Path, manifest: Path) -> dict[str, str]:
    return {"AL_VOICE_MANIFEST": str(manifest), "AL_VOICE_CACHE": str(tmp_path / "cache" / "voice"),
            "AL_KOKORO_CACHE": str(tmp_path / "cache" / "kokoro"), "HOME": os.environ.get("HOME", str(tmp_path))}


def test_setup_downloads_verifies_and_prints_sizes(app, tmp_path, files_server) -> None:
    base, requested = files_server
    layer = voice_layer(app)
    env = voice_env(tmp_path, write_manifest(tmp_path, base))
    cp = al("voice", layer, "setup", env=env)
    out = cp.stdout
    for name in FILES["whisper"]:
        assert f"whisper base.en/{name}" in out
        assert (tmp_path / "cache/voice/whisper/base.en" / name).read_bytes() == FILES["whisper"][name]
    for name in FILES["kokoro"]:
        assert (tmp_path / "cache/kokoro" / name).read_bytes() == FILES["kokoro"][name]
    assert "300.0 kB" in out and "downloaded, checksum ok" in out          # sizes, per file
    assert "nothing will be downloaded again; the service runs offline" in out
    assert not (tmp_path / "cache/kokoro/kokoro-v1.0.onnx").exists()     # optional: never downloaded
    assert len(requested) == len(FILES["whisper"]) + len(FILES["kokoro"])
    assert f"/{REPO}/resolve/{REVISION}/model.bin" in requested
    again = al("voice", layer, "setup", env=env).stdout
    assert len(requested) == len(FILES["whisper"]) + len(FILES["kokoro"])  # the second setup downloads nothing
    assert again.count("already there, checksum ok") == len(FILES["whisper"]) + len(FILES["kokoro"])


def test_setup_refuses_a_bad_checksum(app, tmp_path, files_server) -> None:
    base, _requested = files_server
    layer = voice_layer(app)
    env = voice_env(tmp_path, write_manifest(tmp_path, base, wrong="model.bin"))
    cp = al("voice", layer, "setup", env=env, ok=False)
    assert cp.returncode == 1
    assert "checksum mismatch" in cp.stderr and "0" * 64 in cp.stderr
    assert hashlib.sha256(FILES["whisper"]["model.bin"]).hexdigest() in cp.stderr
    assert not (tmp_path / "cache/voice/whisper/base.en/model.bin").exists()
    assert not list((tmp_path / "cache").rglob("*.part"))


def test_setup_refuses_an_unrecorded_model(app, tmp_path, files_server) -> None:
    base, requested = files_server
    layer = voice_layer(app, '(voice kokoro #:stt-model "tiny.en")')
    cp = al("voice", layer, "setup", env=voice_env(tmp_path, write_manifest(tmp_path, base)), ok=False)
    assert cp.returncode == 2
    assert "`tiny.en` is not recorded" in cp.stderr and "recorded: base.en" in cp.stderr
    assert requested == [] and not (tmp_path / "cache").exists()


def test_doctor_reports_missing_files(app, tmp_path) -> None:
    layer = voice_layer(app)
    env = voice_env(tmp_path, KIT / "runtime/voice/models.json")
    cp = al("voice", layer, "doctor", env=env, ok=False)
    assert cp.returncode == 1
    assert "whisper base.en/model.bin" in cp.stdout and "missing" in cp.stdout
    assert f"voice is not set up: al voice {layer} setup" in cp.stdout
    assert not (tmp_path / "cache").exists()                             # doctor never downloads
    js = al("voice", layer, "doctor", "--json", env=env, ok=False)
    assert js.returncode == 1
    report = json.loads(js.stdout)
    assert report["ok"] is False and any("model.bin" in m for m in report["missing"])


def test_voice_on_a_layer_without_voice(sibling) -> None:
    cp = al("voice", sibling, "setup", ok=False)
    assert cp.returncode == 2 and "declares no (voice …)" in cp.stderr


def test_gen_writes_the_voice_service_and_panel(app) -> None:
    layer = voice_layer(app)
    for rel in ("adws/voice/serve.py", "adws/voice/models.json", "adws/voice/listen.py", "adws/voice/say.py",
                "adws/adw_modules/helper.py", "adws/dashboard/static/voice.js",
                "adws/dashboard/static/voice-worklet.js"):
        assert (layer / rel).is_file(), rel
    assert (layer / "adws/voice/serve.py").read_text() == (KIT / "runtime/voice/serve.py").read_text()
    assert os.access(layer / "adws/voice/serve.py", os.X_OK)
    assert json.loads((layer / "adws/voice/models.json").read_text()) == \
        json.loads((KIT / "runtime/voice/models.json").read_text())
    assert al("check", layer).returncode == 0


def test_check_requires_them(app, tmp_path) -> None:
    layer = voice_layer(app)
    for rel in ("adws/voice/serve.py", "adws/voice/models.json", "adws/adw_modules/helper.py"):
        path = layer / rel
        kept = path.read_bytes()
        path.unlink()
        out = al("check", layer, ok=False).stdout
        assert f"PROBLEM: missing {rel}" in out, out
        path.write_bytes(kept)
    (layer / "adws/voice/serve.py").unlink()                              # a layer generated before `al voice`
    cp = al("voice", layer, "doctor", ok=False)
    assert cp.returncode == 1 and f"run `al gen {layer}`" in cp.stderr


# ---- al voice LAYER enable -------------------------------------------------------------------------

ENABLED_PATHS = [".al-manifest.json", "adws/voice/listen.py", "adws/voice/models.json", "adws/voice/say.py",
                 "adws/voice/serve.py", "agentic-layer.json", "agentic.rkt"]
VOICE_FILES = ("listen.py", "models.json", "say.py", "serve.py")
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")
PROMOTED = (LAYER_TEMPLATE.replace(
    "  {placement}\n", "  {placement}\n"
    '  (stage integration #:branch "integration" #:from main #:accepts (chore bug feature patch) #:entry merge)\n'
    '  (stage main #:branch "main" #:accepts () #:agents-may-merge #f)\n'
    "  (promotion integration -> main #:approval human)\n"))


def committed(layer: Path) -> Path:
    """Everything in the layer's repository committed once, so the commit of `enable` can be inspected. The
    repository gets a local identity and no signing: `enable` commits with the repository's configuration."""
    git(layer, "config", "user.name", "t")
    git(layer, "config", "user.email", "t@t")
    git(layer, "config", "commit.gpgsign", "false")
    git(layer, "add", "-A")
    git(layer, *IDENTITY, "commit", "-q", "--allow-empty", "-m", "the layer")
    return layer


def head_paths(layer: Path) -> list[str]:
    return sorted(git(layer, "show", "--name-only", "--format=", "HEAD").splitlines())


def snapshot(layer: Path) -> dict[str, bytes]:
    return {str(p.relative_to(layer)): p.read_bytes() for p in sorted(layer.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(layer).parts}


def tool():
    """tools/al loaded as a module (it has no .py suffix)."""
    loader = importlib.machinery.SourceFileLoader("al_tool_for_voice", str(AL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


@pytest.fixture
def enable_env(tmp_path, files_server) -> dict[str, str]:
    base, _requested = files_server
    return voice_env(tmp_path, write_manifest(tmp_path, base))


def test_enable_declares_generates_sets_up_and_commits_only_those_paths(sibling, tmp_path, enable_env) -> None:
    layer = committed(sibling)
    cp = al("voice", layer, "enable", env=enable_env)
    assert "(voice kokoro)" in (layer / "agentic.rkt").read_text()
    assert json.loads(al("compile", layer).stdout)["voice"]
    for name in VOICE_FILES:
        assert (layer / "adws/voice" / name).read_bytes() == (KIT / "runtime/voice" / name).read_bytes(), name
    for name, data in FILES["whisper"].items():                           # the setup ran
        assert (tmp_path / "cache/voice/whisper/base.en" / name).read_bytes() == data
    for name, data in FILES["kokoro"].items():
        assert (tmp_path / "cache/kokoro" / name).read_bytes() == data
    assert "declared   (voice kokoro) in agentic.rkt" in cp.stdout
    assert "committed  " in cp.stdout and "not pushed" in cp.stdout and "voice is enabled" in cp.stdout
    assert head_paths(layer) == ENABLED_PATHS
    assert status(layer) == ""
    assert al("check", layer).returncode == 0
    assert al("gen", layer, "--check").returncode == 0                     # the partial write is what al gen writes


def test_enable_leaves_a_hand_edit_in_another_generated_file(sibling, enable_env) -> None:
    layer = committed(sibling)
    plan = layer / "commands/plan.md"
    edited = plan.read_text() + "\nA line written by hand.\n"
    plan.write_text(edited)
    al("voice", layer, "enable", env=enable_env)
    assert plan.read_text() == edited
    assert status(layer).split() == ["M", "commands/plan.md"]          # the only change left
    assert head_paths(layer) == ENABLED_PATHS


def test_enable_pulls_no_unrelated_kit_change(sibling, enable_env) -> None:
    layer = committed(sibling)
    dispatch = layer / "adws/dispatch.py"
    older = dispatch.read_text() + "# what an older kit wrote\n"
    dispatch.write_text(older)
    record = json.loads((layer / ".al-manifest.json").read_text())
    record["files"]["adws/dispatch.py"] = hashlib.sha256(older.encode()).hexdigest()
    (layer / ".al-manifest.json").write_text(json.dumps(record, indent=1) + "\n")
    committed(layer)
    al("voice", layer, "enable", env=enable_env)
    assert dispatch.read_text() == older
    after = json.loads((layer / ".al-manifest.json").read_text())["files"]
    assert after["adws/dispatch.py"] == hashlib.sha256(older.encode()).hexdigest()
    assert head_paths(layer) == ENABLED_PATHS
    assert status(layer) == ""


def test_enable_on_an_enabled_layer_changes_nothing(app, files_server, tmp_path) -> None:
    base, requested = files_server
    layer = committed(voice_layer(app))
    head = git(layer, "rev-parse", "HEAD")
    cp = al("voice", layer, "enable", env=voice_env(tmp_path, write_manifest(tmp_path, base)))
    assert "nothing to do" in cp.stdout
    assert git(layer, "rev-parse", "HEAD") == head and status(layer) == ""
    assert requested == []


def test_enable_refuses_a_layer_that_is_not_current(sibling, enable_env) -> None:
    layer = committed(sibling)
    rkt = layer / "agentic.rkt"
    rkt.write_text(rkt.read_text().replace("Agentic layer of a tiny test app", "The layer of a tiny test app"))
    committed(layer)
    before = snapshot(layer)
    cp = al("voice", layer, "enable", env=enable_env, ok=False)
    assert cp.returncode != 0
    assert "al gen" in cp.stderr and "agentic-layer.json is not what agentic.rkt compiles to now" in cp.stderr
    assert snapshot(layer) == before and status(layer) == ""


def test_enable_refuses_uncommitted_changes_in_its_own_paths(sibling, enable_env) -> None:
    layer = committed(sibling)
    rkt = layer / "agentic.rkt"
    rkt.write_text(rkt.read_text() + ";; a note\n")
    before = snapshot(layer)
    cp = al("voice", layer, "enable", env=enable_env, ok=False)
    assert cp.returncode != 0
    assert "agentic.rkt" in cp.stderr and "commit or discard them first" in cp.stderr
    assert snapshot(layer) == before and status(layer).split() == ["M", "agentic.rkt"]


def test_enable_without_a_git_repository_commits_nothing(sibling, enable_env) -> None:
    shutil.rmtree(sibling / ".git")
    cp = al("voice", sibling, "enable", env=enable_env)
    assert "not a git repository: nothing committed" in cp.stdout and "voice is enabled" in cp.stdout
    assert (sibling / "adws/voice/serve.py").is_file()
    assert json.loads((sibling / "agentic-layer.json").read_text())["voice"]


def test_enable_restores_everything_when_the_commit_fails(sibling, enable_env) -> None:
    layer = committed(sibling)
    kept = {rel: (layer / rel).read_bytes() for rel in ("agentic.rkt", "agentic-layer.json", ".al-manifest.json")}
    (layer / ".git/index.lock").write_text("")
    cp = al("voice", layer, "enable", env=enable_env, ok=False)
    assert cp.returncode != 0
    for rel, data in kept.items():
        assert (layer / rel).read_bytes() == data, rel
    assert not (layer / "adws/voice").exists()
    (layer / ".git/index.lock").unlink()
    assert status(layer) == ""


def hook(tmp_path: Path, layer: Path, script: str) -> None:
    """A pre-commit hook in tmp_path/hooks, set as the layer repository's own core.hooksPath (a local setting
    overrides a global one)."""
    hooks = tmp_path / "hooks"
    write_executable(hooks / "pre-commit", "#!/bin/sh\n" + script)
    git(layer, "config", "core.hooksPath", str(hooks))


def test_enable_commits_as_the_user_and_runs_the_hooks(sibling, tmp_path, enable_env, monkeypatch) -> None:
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)                     # an identity in the environment wins over config
    layer = committed(sibling)
    git(layer, "config", "user.name", "Layer Person")
    git(layer, "config", "user.email", "person@example.invalid")
    hook(tmp_path, layer, f"touch '{tmp_path / 'hook-ran'}'\nexit 0\n")
    al("voice", layer, "enable", env=enable_env)
    assert git(layer, "log", "-1", "--format=%an <%ae>") == "Layer Person <person@example.invalid>"
    assert (tmp_path / "hook-ran").exists()
    assert head_paths(layer) == ENABLED_PATHS


def test_enable_rolls_back_when_a_hook_refuses(sibling, tmp_path, enable_env) -> None:
    layer = committed(sibling)
    hook(tmp_path, layer, "echo 'pre-commit: a secret in adws/voice/serve.py' >&2\nexit 1\n")
    before = snapshot(layer)
    head = git(layer, "rev-parse", "HEAD")
    cp = al("voice", layer, "enable", env=enable_env, ok=False)
    assert cp.returncode != 0
    assert "git commit failed" in cp.stderr and "pre-commit: a secret in adws/voice/serve.py" in cp.stderr
    assert snapshot(layer) == before
    assert status(layer) == ""
    assert git(layer, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("kind", ["git", "plain"])
def test_enable_rollback_is_complete(sibling, monkeypatch, kind) -> None:
    monkeypatch.setenv("AL_SANDBOX_OFFLINE", "1")
    monkeypatch.delenv("AL_APP_ROOT", raising=False)
    layer = sibling
    module = tool()
    real = module.Generator.write_only

    def inject(*_args, **_kwargs):
        raise module.AlError("injected")

    # Case overwritten: an older serve.py, recorded in the manifest, is overwritten by enable and then restored.
    older = layer / "adws/voice/serve.py"
    older.parent.mkdir(parents=True)
    older.write_bytes(b"# an older serve.py\n")
    older.chmod(0o644)
    record = json.loads((layer / ".al-manifest.json").read_text())
    record["files"]["adws/voice/serve.py"] = hashlib.sha256(b"# an older serve.py\n").hexdigest()
    (layer / ".al-manifest.json").write_text(json.dumps(record, indent=1) + "\n")
    if kind == "git":
        committed(layer)
    else:
        shutil.rmtree(layer / ".git")
    kept = {rel: (layer / rel).read_bytes() for rel in ("agentic.rkt", "agentic-layer.json", ".al-manifest.json")}

    def overwrite(self, keep):
        real(self, keep)
        inject()

    monkeypatch.setattr(module.Generator, "write_only", overwrite)
    with pytest.raises(module.AlError, match="injected"):
        module.voice_enable(layer)
    assert older.read_bytes() == b"# an older serve.py\n"
    assert older.stat().st_mode & 0o7777 == 0o644
    for name in ("listen.py", "say.py", "models.json"):
        assert not (layer / "adws/voice" / name).exists(), name
    for rel, data in kept.items():
        assert (layer / rel).read_bytes() == data, rel
    if kind == "git":
        assert status(layer) == ""

    # Case created manifest: a .al-manifest.json that enable wrote is removed again, with adws/voice/.
    shutil.rmtree(layer / "adws/voice")
    del record["files"]["adws/voice/serve.py"]
    (layer / ".al-manifest.json").unlink()
    if kind == "git":
        git(layer, "add", "-A")
        git(layer, "commit", "-q", "-m", "no manifest, no voice")

    def create(self, keep):
        (self.layer / ".al-manifest.json").write_text(json.dumps(record, indent=1) + "\n")
        (self.layer / "adws/voice").mkdir(parents=True, exist_ok=True)
        (self.layer / "adws/voice/serve.py").write_text("# written by enable\n")
        inject()

    monkeypatch.setattr(module.Generator, "write_only", create)
    with pytest.raises(module.AlError, match="injected"):
        module.voice_enable(layer)
    assert not (layer / ".al-manifest.json").exists()
    assert not (layer / "adws/voice").exists()
    if kind == "git":
        assert status(layer) == ""


def test_enable_help_and_guide_say_one_commit() -> None:
    phrase = "one commit in the layer's repository"
    for text in (al("voice", "x", "enable", "--help").stdout, al("voice", "--help").stdout,
                 (AL.parent.parent / "docs/GUIDE.md").read_text()):
        assert phrase in " ".join(text.split())


def test_enable_on_a_promoted_layer_changes_nothing_and_names_the_run(in_repo, enable_env) -> None:
    layer = in_repo
    app = layer.parent
    (layer / "agentic.rkt").write_text(PROMOTED.format(root="..", placement='(layer in-repo #:dir "agentic")'))
    al("gen", layer)
    git(app, "add", "-A")
    git(app, *IDENTITY, "commit", "-q", "-m", "stages")
    head = git(app, "rev-parse", "HEAD")
    cp = al("voice", layer, "enable", env=enable_env, ok=False)
    assert cp.returncode == 3, cp.stderr
    assert "stage integration" in cp.stderr and "al run" in cp.stderr and "/change" in cp.stderr
    assert "next promotion" in cp.stderr
    assert status(app) == "" and git(app, "rev-parse", "HEAD") == head
    assert "(voice" not in (layer / "agentic.rkt").read_text()


def test_add_voice_clause_reads_strings_and_comments() -> None:
    add = tool().add_voice_clause
    tail = ("#lang al\n(agentic-layer #:name \"x\" #:description \"a ) in a string\"\n"
            "  (codebase #:root \"..\") ; a comment with a )\n"
            "  #| a block #| nested ) |# ) |#\n"
            "  (cmd t \"x\" #:description \"\\\") escaped\") [a b] {c})\n"
            ";; a trailing comment (agentic-layer )\n")
    out = add(tail)
    assert out is not None
    form_end = tail.index("{c})") + len("{c}")                         # the form's own closing parenthesis
    assert out == tail[:form_end] + "\n  (voice kokoro)" + tail[form_end:]
    chars = "#lang al\n(agentic-layer #:name \"x\" (k #\\( #\\)))\n"
    assert add(chars) == "#lang al\n(agentic-layer #:name \"x\" (k #\\( #\\))\n  (voice kokoro))\n"
    template = LAYER_TEMPLATE.format(root="../notes", placement="(layer sibling)")
    added = add(template)
    assert added is not None and added.rstrip().endswith("(ship)))\n  (voice kokoro))")
    assert add("#lang al\n(define x 1)\n") is None
    assert add("#lang al\n(agentic-layer #:name \"x\"\n") is None


def test_voice_help_names_enable() -> None:
    top = al("voice", "--help").stdout
    assert "enable" in top and "never pushes" in top and "adws/voice/" in top
    sub = al("voice", "somewhere", "enable", "--help").stdout
    assert "enable" in sub and "never pushes" in sub and "agentic.rkt" in sub and "adws/voice/" in sub
    usage = sh([AL, "--help"]).stdout
    assert "al voice   LAYER enable|setup|doctor [--json]" in usage


def test_skips_print_their_reason(pytestconfig) -> None:
    assert "s" in pytestconfig.option.reportchars
