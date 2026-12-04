from src.generators.paths import format_ats_notes, resolve_application_paths


def test_resolve_application_paths_tenant_vs_admin():
    admin_p = resolve_application_paths("Müller GmbH", "Python Developer", user_id=1, date_str="2026-12-04")
    assert admin_p.task_key == "mueller-gmbh_python-developer"
    assert admin_p.cv_rel == "applications/2026-12-04/mueller-gmbh_python-developer_cv.pdf"

    tenant_p = resolve_application_paths("Müller GmbH", "Python Developer", user_id=7, date_str="2026-12-04")
    assert tenant_p.task_key == "u7_mueller-gmbh_python-developer"
    assert tenant_p.cv_rel == "applications/user_7/2026-12-04/mueller-gmbh_python-developer_cv.pdf"


def test_format_ats_notes():
    assert format_ats_notes(["Python", "FastAPI"], "applications/a.meta.json") == (
        "ATS-tailored Keywords: Python, FastAPI Meta: applications/a.meta.json"
    )
