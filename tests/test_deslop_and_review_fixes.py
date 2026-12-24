"""Tests for de-slop sanitization, cover-letter cliché detection, and generator review fixes."""

from src.generators.ats_validation import _location_matches, _normalize
from src.generators.compiler import _is_cv_tex
from src.generators.cv_template import (
    deslop_latex_text,
    find_cover_slop_issues,
    find_layout_violations,
)


def test_find_layout_violations_ignores_comments_and_non_icon_fa_macros():
    tex = r"""
    % Old note: do not use \hfill or \begin{tabular}{ll} or \iffalse here.
    \newcommand{\false}{0}
    \section{Work Experience}
    Built Python APIs at 100\% reliability. % \includegraphics{foo.png}
    """
    assert find_layout_violations(tex) == []


def test_find_layout_violations_still_catches_real_hazards():
    assert find_layout_violations(r"\faCloud Kubernetes") != []
    assert find_layout_violations(r"\begin{tabular}{ll}a & b\end{tabular}") != []
    assert find_layout_violations(r"\hfill Jan 2020") != []


def test_is_cv_tex_handles_prefix_and_suffix():
    assert _is_cv_tex("/tmp/acme_dev_cv.tex") is True
    assert _is_cv_tex("/tmp/cv_template_backend.tex") is True
    assert _is_cv_tex("/tmp/acme_dev_cover.tex") is False


def test_location_matches_prefers_city_over_generic_country():
    # Exact city match works even when header has street address.
    assert _location_matches("Berlin, Germany", _normalize("Musterstrasse 1, 10115 Berlin")) is True
    # Wrong city must NOT pass just because both contain "Germany".
    assert _location_matches("Munich, Germany", _normalize("Musterstrasse 1, 10115 Berlin, Germany")) is False


def test_deslop_latex_text_strips_watermarks_and_preserves_german_quotes():
    raw_en = "Built\u200b APIs\u00a0using Python\u2014fast\u2026 \u201csmart\u201d \u2018test\u2019 Mit freundlichen GrüSSen"
    cleaned_en = deslop_latex_text(raw_en)
    assert "\u200b" not in cleaned_en
    assert "\u00a0" not in cleaned_en
    assert "\u2014" not in cleaned_en
    assert "\u2026" not in cleaned_en
    assert '"smart"' in cleaned_en
    assert "'test'" in cleaned_en
    assert "Grüßen" in cleaned_en

    raw_de = "These: \u201eBeispiel\u201c bleibt erhalten."
    assert deslop_latex_text(raw_de) == raw_de


def test_find_cover_slop_issues_flags_banned_openings_and_slop_but_keeps_thesis_title():
    clean_with_thesis = (
        "For your stream pipeline role at Acme, I built PyFlink jobs.\n"
        "Thesis: Metamorphosis - A seamless mapping of stream processing pipelines.\n"
        "Mit freundlichen Grüßen"
    )
    assert find_cover_slop_issues(clean_with_thesis) == []

    sloppy = (
        "Mit großem Interesse bewerbe ich mich.\n"
        "I am passionate and excited to leverage cutting-edge synergies.\n"
        "Mit freundlichen Grüssen"
    )
    issues = find_cover_slop_issues(sloppy)
    assert any("mit großem interesse" in i for i in issues)
    assert any("Grüßen" in i for i in issues)
    assert any("ai-slop terms:" in i for i in issues)
