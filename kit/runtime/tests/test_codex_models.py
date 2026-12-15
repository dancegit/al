"""gpt-6-astra is a selectable codex model; an unsupported id is passed through and never aliased."""
from adw_modules import models


def test_gpt_6_astra_is_known_and_not_a_default():
    assert "gpt-6-astra" in models.KNOWN_MODELS
    assert models.BUILTIN_TIERS["codex"] == {"base": "gpt-5.4-mini", "heavy": "gpt-5.4"}
    assert models.check_model_id("gpt-6-astra") is None


def test_unsupported_id_is_not_rewritten():
    note = models.check_model_id("gpt-6.3-astra")
    assert note and note.startswith("gpt-6.3-astra is not a known model id")  # passed through as-is, no alias
    assert models.check_setting("heavy", "gpt-6.3-astra", ["base", "heavy"]) == note
