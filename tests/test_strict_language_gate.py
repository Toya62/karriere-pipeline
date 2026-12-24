"""Tests for strict German language gate and matcher verdict consistency."""

from src.ai.matcher import _correct_mislabel
from src.core.filters import should_reject_language


def test_secondary_english_does_not_bypass_mandatory_c1_or_verhandlungssicher():
    assert should_reject_language(
        "Deutschkenntnisse auf C1-Niveau (zwingend erforderlich). Verhandlungssichere Englischkenntnisse (C1)."
    ) is True
    assert should_reject_language(
        "Verhandlungssichere Deutschkenntnisse sowie gute Englischkenntnisse."
    ) is True
    assert should_reject_language(
        "Fließende Deutsch- und Englischkenntnisse in Wort und Schrift."
    ) is True
    assert should_reject_language(
        "Du beherrschst die deutsche Sprache fließend in Wort und Schrift."
    ) is True
    assert should_reject_language(
        "Wir arbeiten in einem internationalen Team. Deutsch auf C1/C2 Niveau ist Pflicht."
    ) is True


def test_explicit_english_alternative_or_b2_range_is_allowed():
    assert should_reject_language("Sehr gute Deutsch- oder Englischkenntnisse.") is False
    assert should_reject_language("Fluent German or English required.") is False
    assert should_reject_language("Working language is English. German C1 is a plus.") is False
    assert should_reject_language("Deutsch (mind. B2/ C1) und Englisch B2.") is False
    assert should_reject_language("Mindestens C1 Englisch, Deutsch B2 von Vorteil.") is False


def test_correct_mislabel_rejects_approved_when_language_verdict_is_false():
    res = {
        "status": "APPROVED",
        "is_approved": True,
        "language_verdict": {
            "detected_requirement": "Mindestens C1 Deutsch",
            "can_apply_with_profiled_level": False,
        },
        "decision_summary": "Candidate's German does not meet required C1.",
    }
    fixed = _correct_mislabel(res)
    assert fixed["status"] == "REJECTED_LANGUAGE"
    assert fixed["is_approved"] is False
    assert "Auto-corrected" in fixed["decision_summary"]
