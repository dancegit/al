"""When Fable is refused at a usage limit, al retries the call on Opus 5.5, remembers the limit in
agents/model-limits.json and resumes stopped runs on the fallback; the dashboard shows a note on the
step. The guide's models section and the dashboard's README must say so. This reads files only.

    uv run --with pytest --with pyyaml --with jsonschema pytest tests/tools/test_fallback_docs.py -q
"""
from __future__ import annotations

from conftest import ROOT

MODELS_HEADING = "## Choose models and limit spending"


def models_section() -> str:
    text = (ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8")
    start = text.index(MODELS_HEADING)
    end = text.find("\n## ", start + len(MODELS_HEADING))
    return text[start:] if end < 0 else text[start:end]


def test_guide_models_section_documents_the_fallback():
    section = models_section()
    for phrase in ("claude-opus-5-5", "ranOnFallback", "model.fallback", "agents/model-limits.json",
                   "on the fallback model claude-opus-5-5 (Fable usage limit)"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"


def test_guide_models_section_documents_the_grok_fallback():
    section = models_section()
    for phrase in ("grok (opus usage limit)", "LIMIT_FALLBACK_AGENTS", "exception to the Opus 5.5 floor",
                   "XAI_API_KEY", "never selected by normal routing"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"


def test_dashboard_readme_documents_the_grok_note():
    text = (ROOT / "kit" / "dashboard" / "README.md").read_text(encoding="utf-8")
    assert "ran on fallback model grok (opus usage limit)" in text


def test_dashboard_readme_documents_the_fallback_note():
    text = (ROOT / "kit" / "dashboard" / "README.md").read_text(encoding="utf-8")
    for phrase in ("ran on fallback model Opus 5.5 (Fable usage limit)", "steps_detail", "fallback.warn"):
        assert phrase in text, f"kit/dashboard/README.md does not mention {phrase!r}"


def test_guide_models_section_documents_the_pi_chain():
    section = models_section()
    for phrase in ("al models myapp.al --set heavy=openrouter/meta/muse-ember-1.1:free,inkling2-local/inkling-2-mini,"
                   "qwen4-local/qwen4-35b-a3b",
                   "limit:rate", "limit:quota", "provider:overloaded", "provider:auth", "provider:unreachable",
                   "provider:local-server", '"heavy": ["openrouter/', "agents/model-limits.json",
                   "only for the pi agent"):
        assert phrase in section, f"docs/GUIDE.md {MODELS_HEADING!r} does not mention {phrase!r}"
