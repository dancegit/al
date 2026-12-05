"""al sets the Bash time limit of every Claude Code agent call (`#:bash-timeout-min`,
`#:bash-default-timeout-min`, built-in defaults by step class) and the dashboard shows it on the step
page. The guide's models section, the language reference and the dashboard's README must say so, and
the reference's defaults must be the runtime's. This reads files only.

    uv run --with pytest --with pyyaml --with jsonschema pytest tests/tools/test_bash_limit_docs.py -q
"""
from __future__ import annotations

import sys

from conftest import ROOT

MODELS_HEADING = "## Choose models and limit spending"


def models_section() -> str:
    text = (ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8")
    start = text.index(MODELS_HEADING)
    end = text.find("\n## ", start + len(MODELS_HEADING))
    return text[start:] if end < 0 else text[start:end]


def reference() -> str:
    return (ROOT / "docs" / "AL-DSL.llms.txt").read_text(encoding="utf-8")


def test_guide_documents_the_bash_limit():
    section = models_section()
    for phrase in ("### The Bash time limit of an agent step", "#:bash-timeout-min", "#:bash-default-timeout-min",
                   "BASH_MAX_TIMEOUT_MS", "BASH_DEFAULT_TIMEOUT_MS", "45", "20", "built-in default",
                   "Long commands"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"
    subsection = section[section.index("### The Bash time limit of an agent step"):]
    for phrase in ("45 minutes", "20 minutes", "1 to 240", "must be 1–240 minutes", "settings.json", "al gen",
                   "(agent claude-code #:bash-timeout-min 60 #:bash-default-timeout-min 15)",
                   '(run build #:command implement #:args ("$plan") #:bash-timeout-min 90)'):
        assert phrase in subsection, f"the guide's Bash limit subsection does not mention {phrase!r}"
    assert "/home/" not in subsection


def test_reference_documents_the_keywords():
    text = reference()
    for keyword in ("#:bash-timeout-min", "#:bash-default-timeout-min"):
        # the agent, the run step and the check step
        assert text.count(keyword) >= 3, f"docs/AL-DSL.llms.txt names {keyword} {text.count(keyword)} times"


def test_reference_and_runtime_agree_on_the_defaults():
    if str(ROOT / "kit" / "runtime") not in sys.path:
        sys.path.insert(0, str(ROOT / "kit" / "runtime"))
    from adw_modules import bashlimit
    assert bashlimit.BUILTIN == {"long": (45, 10), "other": (20, None)}
    text = reference()
    assert "45 for build, test and check steps, 20 for every other step" in text
    assert "else 10 for build, test and check steps and Claude Code's own 2 minutes for every other step" in text
    assert (bashlimit.MAX_ENV in text) and (bashlimit.DEFAULT_ENV in text)


def test_dashboard_readme_documents_the_note():
    text = (ROOT / "kit" / "dashboard" / "README.md").read_text(encoding="utf-8")
    for phrase in ("div.bash-limit", "Bash limit: max 45 min, default 10 min (built-in default)", "bash_limit_view"):
        assert phrase in text, f"kit/dashboard/README.md does not mention {phrase!r}"
