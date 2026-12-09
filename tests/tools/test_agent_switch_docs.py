"""The layer's agent switch (claude-code or grok, per layer and machine) is documented: the guide's
models section says how it is chosen, which grok model a tier means, what is recorded and that a
limit on a chosen grok call has no hop back to Claude; the dashboard's README names the setting
file, the confirmed write and the step's agent line. This reads files only.

    uv run --with pytest --with pyyaml --with jsonschema pytest tests/tools/test_agent_switch_docs.py -q
"""
from __future__ import annotations

from conftest import ROOT
from test_fallback_docs import MODELS_HEADING, models_section


def test_guide_documents_the_agent_switch():
    section = models_section()
    for phrase in ("agents/settings/agent.json", "AL_AGENT", "--agent", "grok-4.7-build-fast", "agent_from",
                   "no hop back to Claude"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"


def test_guide_says_a_failed_grok_install_fails_the_build():
    section = models_section()
    assert "keeps no grok" not in section and "does not fail the build" not in section, \
        f"docs/GUIDE.md {MODELS_HEADING!r} still says a failed grok install is not fatal"
    for phrase in ("CLI_PINS", "fails the image build", "Pinned agent CLIs"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"


def test_dashboard_readme_documents_the_agent_switch():
    text = (ROOT / "kit" / "dashboard" / "README.md").read_text(encoding="utf-8")
    for phrase in ("agents/settings/agent.json", '"confirm": true', "the layer's chosen agent (local setting)"):
        assert phrase in text, f"kit/dashboard/README.md does not mention {phrase!r}"
