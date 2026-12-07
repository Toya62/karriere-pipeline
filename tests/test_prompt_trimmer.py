from src.ai.prompt_trimmer import trim_job_description


def test_trim_job_description_strips_boilerplate_and_keeps_requirements():
    intro = "Company Overview: " + ("We are a fast-growing global leader. " * 40)
    reqs = "\nIhr Profil:\n- Python, FastAPI, PostgreSQL, Docker\n- M.Sc. Computer Science\n"
    footer = "\nEqual Opportunity Employer:\n" + ("We value diversity and privacy Datenschutz. " * 60)

    out = trim_job_description(intro + reqs + footer, max_chars=1500)
    assert len(out) <= 1500
    assert "Ihr Profil:" in out
    assert "Python, FastAPI, PostgreSQL, Docker" in out
    assert "Equal Opportunity Employer" not in out
