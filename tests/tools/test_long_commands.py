"""The "Long commands" section: the seven kit templates of build, test and check prompts carry
`{{long_commands}}` before their Validation Commands and no other template does; a generated prompt
pins the background waiter (a done-file and a pid loop with no timeout of its own, the pid, the log
path and the expected end, no chunking by hand), in one wording everywhere."""
from __future__ import annotations

import re

import pytest

from conftest import KIT, al

LONG = ("commands/build.md", "commands/implement.md", "commands/test.md", "commands/resolve-test.md",
        "commands/e2e-test.md", "hops/run-plan.md", "hops/plan-build-improve.md")
HEADING = "## Long commands"
# one command or hop per template that carries the section, added to the fixture layer
EXTRA = """  (command build-it #:template build)
  (command implement-it #:template implement)
  (command test-it #:template test #:output json)
  (command fix-it #:template resolve-test)
  (command e2e-it #:template e2e-test #:output json)
  (hop improve-it #:template plan-build-improve)
"""
GENERATED = ("commands/build-it.md", "commands/implement-it.md", "commands/test-it.md", "commands/fix-it.md",
             "commands/e2e-it.md", "hops/implement.md", "hops/improve-it.md")


def _body(text: str) -> str:
    """The text after the front matter."""
    match = re.match(r"---\n.*?\n---\n", text, re.DOTALL)
    assert match, "no front matter"
    return text[match.end():]


def _section(text: str) -> str:
    """From the "Long commands" heading to the next line that starts a section."""
    lines = text.splitlines(keepends=True)
    start = lines.index(HEADING + "\n")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("## "))
    return "".join(lines[start:end])


@pytest.fixture
def long_layer(sibling):
    """The sibling fixture layer plus one command or hop for every template that carries the section."""
    definition = sibling / "agentic.rkt"
    text = definition.read_text()
    marker = "  (hop implement #:template run-plan #:takes plan)\n"
    assert marker in text
    definition.write_text(text.replace(marker, marker + EXTRA, 1))
    al("gen", sibling)
    return sibling


@pytest.mark.parametrize("name", LONG)
def test_build_test_and_check_templates_carry_the_section(name) -> None:
    text = (KIT / "templates" / name).read_text()
    assert text.count("{{long_commands}}") == 1, name
    lines = _body(text).splitlines()
    assert lines.count("{{long_commands}}") == 1, name                       # on its own line
    at = lines.index("{{long_commands}}")
    assert at < lines.index("## Validation Commands"), name
    assert lines[at - 1] == "" and lines[at + 1] == "" and lines[at + 2] == "## Validation Commands", name


def test_no_other_kit_template_carries_it() -> None:
    others = [path for kind in ("commands", "hops") for path in sorted((KIT / "templates" / kind).glob("*.md"))
              if f"{kind}/{path.name}" not in LONG]
    assert len(others) > 10
    for path in others:
        assert "{{long_commands}}" not in path.read_text(), path.name
    for path in sorted((KIT / "templates").rglob("*")):
        if path.is_file() and path.suffix == ".md" and "long_commands" in path.read_text():
            assert str(path.relative_to(KIT / "templates")) in LONG, path


def test_the_generated_prompt_pins_the_background_waiter(sibling) -> None:
    prompt = (sibling / "hops" / "implement.md").read_text()                 # from the template run-plan
    assert prompt.splitlines().count(HEADING) == 1
    for phrase in ("in the background", "no timeout of its own", "until [ -f", "kill -0", ".done", ".log",
                   "the pid, the log path", "when you expect it to end",
                   "Never split a suite into chunks by hand", "never finish while a command is running"):
        assert phrase in prompt, phrase
    assert "{{" not in prompt
    section = _section(prompt)
    assert "( COMMAND; echo $? > ${scratch_dir}/NAME.done ) > ${scratch_dir}/NAME.log 2>&1 &" in section
    assert 'echo "pid $!  log ${scratch_dir}/NAME.log"' in section
    assert ("until [ -f ${scratch_dir}/NAME.done ] || ! kill -0 PID 2>/dev/null; do sleep 15; done; "
            "cat ${scratch_dir}/NAME.done; tail -n 40 ${scratch_dir}/NAME.log") in section
    assert section.count("```sh\n") == 2 and section.count("```\n") == 2
    assert prompt.index(HEADING) < prompt.index("## Validation Commands")
    for other in ("commands/plan.md", "commands/commit.md"):
        assert HEADING not in (sibling / other).read_text(), other


def test_the_section_is_the_same_text_everywhere(long_layer) -> None:
    prompts = sorted([*(long_layer / "commands").glob("*.md"), *(long_layer / "hops").glob("*.md")])
    having = {str(path.relative_to(long_layer)): path.read_text() for path in prompts
              if HEADING in path.read_text().splitlines()}
    assert sorted(having) == sorted(GENERATED)
    sections = {name: _section(text) for name, text in having.items()}
    first = sections["hops/implement.md"]
    assert first.endswith("never finish while a command is running.\n\n")
    for name, section in sections.items():
        assert section.encode() == first.encode(), name
        assert having[name].splitlines().count(HEADING) == 1, name
        assert "{{" not in having[name], name


def test_the_runtime_renders_the_section_with_the_scratch_directory() -> None:
    """`$?` and `$!` are not template tokens: the runtime fills ${scratch_dir} and leaves them as written."""
    import sys

    runtime = str(KIT / "runtime")
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
    from adw_modules.templates import render

    text = (KIT.parent / "tools" / "al").read_text()
    constant = text[text.index('LONG_COMMANDS = """') + len('LONG_COMMANDS = """'):]
    constant = constant[:constant.index('"""')]
    rendered = render(constant, {"scratch_dir": "/layer/agents/1234abcd/scratch"}, [])
    assert "( COMMAND; echo $? > /layer/agents/1234abcd/scratch/NAME.done ) > /layer/agents/1234abcd/scratch/NAME.log 2>&1 &" in rendered
    assert 'echo "pid $!  log /layer/agents/1234abcd/scratch/NAME.log"' in rendered
    assert "${" not in rendered
