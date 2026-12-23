"""Tests for German citizenship/clearance pre-filter and level-3 CV layout tightening."""

import pandas as pd

from src.core.filters import filter_forbidden_tech
from src.generators.compiler import _tighten_tex_layout


def test_citizenship_and_clearance_gate_rejects_legal_barriers():
    df = pd.DataFrame(
        [
            {"title": "Softwareentwickler", "description": "Voraussetzung: deutsche Staatsangehörigkeit"},
            {"title": "Python Engineer", "description": "Requires security clearance (SÜ2) before start"},
            {"title": "DevOps Engineer", "description": "Sicherheitsüberprüfung Ü2 erforderlich"},
            {"title": "Backend Engineer", "description": "Python, FastAPI, Docker, PostgreSQL in Berlin"},
        ]
    )
    out = filter_forbidden_tech(df)
    assert list(out["title"]) == ["Backend Engineer"]


def test_tighten_tex_layout_level_3_updates_linespread_once(tmp_path):
    tex = (
        "\\documentclass[10pt,a4paper]{article}\n"
        "\\usepackage[left=1.5cm, right=1.5cm, top=1.2cm, bottom=1.2cm]{geometry}\n"
        "\\titlespacing{\\section}{0pt}{5pt}{2pt}\n"
        "\\setlist[itemize]{leftmargin=1.4em, itemsep=1pt, topsep=1pt, parsep=0pt}\n"
        "\\begin{document}\n"
        "\\section{Profil}\n"
        "\\vspace{4pt}\n"
        "Text\n"
        "\\end{document}\n"
    )
    p = tmp_path / "cv.tex"
    p.write_text(tex, encoding="utf-8")

    assert _tighten_tex_layout(str(p), level=1) is True
    assert _tighten_tex_layout(str(p), level=2) is True
    assert _tighten_tex_layout(str(p), level=3) is True

    out = p.read_text(encoding="utf-8")
    assert "top=0.8cm,bottom=0.8cm,left=1.2cm,right=1.2cm" in out
    assert out.count(r"\linespread{") == 1
    assert r"\linespread{0.90}" in out
    assert r"\vspace{0pt}" in out
