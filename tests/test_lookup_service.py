from src.dashboard.lookup_service import extract_ats_company_slug, get_extra_documents


def test_extract_ats_company_slug():
    assert extract_ats_company_slug("https://boards.greenhouse.io/wolt/jobs/123") == "wolt"
    assert extract_ats_company_slug("https://acme-gmbh.jobs.personio.de/job/99") == "acme"
    assert extract_ats_company_slug("https://jobs.ashbyhq.com/clera/abc") == "clera"


def test_get_extra_documents_tenant_isolation_and_aliases(tmp_path):
    admin_dir = tmp_path
    (admin_dir / "master_urkunde.pdf").write_bytes(b"%PDF-1.4")

    t_dir = tmp_path / "7"
    t_dir.mkdir()
    (t_dir / "degree_certificate.pdf").write_bytes(b"%PDF-1.4")
    (t_dir / "certifications.pdf").write_bytes(b"%PDF-1.4")

    t_docs = get_extra_documents(user_id=7, docs_dir=str(tmp_path))
    assert t_docs["degree_certificate"] == "/api/documents/download/degree_certificate.pdf"
    assert t_docs["master_urkunde"] == "/api/documents/download/degree_certificate.pdf"
    assert t_docs["other_certificates"] == "/api/documents/download/certifications.pdf"
    assert "master_cv" not in t_docs

    a_docs = get_extra_documents(user_id=1, docs_dir=str(tmp_path))
    assert a_docs["master_urkunde"] == "/api/documents/download/master_urkunde.pdf"
    assert "certifications" not in a_docs
