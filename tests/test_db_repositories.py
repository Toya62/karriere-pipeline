import sqlite3
from src.db.repositories import JobsRepository, TrackerRepository, db_available, get_table_columns


def test_get_table_columns_sqlite(tmp_path):
    db_file = tmp_path / "repo.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE applications (id INTEGER PRIMARY KEY, user_id INTEGER, cv_pdf_path TEXT, cover_pdf_path TEXT)")
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, url TEXT, company TEXT, title TEXT, description TEXT)")
    conn.commit()

    cols = get_table_columns(conn, "applications")
    assert {"id", "user_id", "cv_pdf_path", "cover_pdf_path"}.issubset(cols)
    conn.close()


def test_tracker_and_jobs_repositories_sqlite(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db_file = tmp_path / "repo.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE applications (id INTEGER PRIMARY KEY, user_id INTEGER, cv_pdf_path TEXT, cover_pdf_path TEXT)")
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, url TEXT, company TEXT, title TEXT, description TEXT)")
    conn.execute("INSERT INTO applications (user_id, cv_pdf_path, cover_pdf_path) VALUES (2, 'applications/2026-12-04/a_cv.pdf', 'applications/2026-12-04/a_cover.pdf')")
    conn.execute("INSERT INTO jobs (url, company, title, description) VALUES ('https://ex.com/1', 'Acme', 'Dev', 'Python FastAPI')")
    conn.commit()
    conn.close()

    assert db_available(db_file) is True
    assert TrackerRepository.user_owns_application_pdf(2, "2026-12-04/a_cv.pdf", db_path=db_file) is True
    assert TrackerRepository.user_owns_application_pdf(3, "2026-12-04/a_cv.pdf", db_path=db_file) is False

    descs = JobsRepository.fetch_descriptions(["https://ex.com/1"], [("Acme", "Dev")], db_path=db_file)
    assert descs["https://ex.com/1"] == "Python FastAPI"
    assert descs["Acme|Dev"] == "Python FastAPI"
