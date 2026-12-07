from src.generators.application import render_tailored_tex_from_json


def test_render_tailored_tex_from_json_escapes_special_chars_and_preserves_spacing_guard():
    template = "\\documentclass{article}\n\\begin{document}\n{{KURZPROFIL}}\n{{BULLETS}}\n\\end{document}\n"
    tailored = {
        "kurzprofil": "R&D engineer with 100% focus on user_id, C#, and $50k budget.",
        "bullets": [
            "Built ETL_pipeline with 99.9% uptime & C# bridge",
        ],
    }

    out = render_tailored_tex_from_json(template, tailored)
    assert r"R\&D" in out
    assert r"100\%" in out
    assert r"user\_id" in out
    assert r"C\#" in out
    assert r"\$50k" in out
    assert r"\item Built ETL\_pipeline with 99.9\% uptime \& C\# bridge" in out
    assert r"\spaceskip=3.8pt" in out
