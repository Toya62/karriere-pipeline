import sqlite3
from datetime import datetime, timedelta
from scripts.prune_old_jobs import prune_rejected_jobs


def test_prune_rejected_jobs_keeps_approved_and_applied(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, company TEXT, title TEXT, url TEXT, scraped_at TEXT)")
    conn.execute("CREATE TABLE evaluations (id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT)")
    conn.execute("CREATE TABLE user_jobs (id INTEGER PRIMARY KEY, job_id INTEGER)")
    conn.execute("CREATE TABLE applications (id INTEGER PRIMARY KEY, job_id INTEGER)")

    old_dt = (datetime.now() - timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
    new_dt = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")

    conn.executemany(
        "INSERT INTO jobs (id, company, title, url, scraped_at) VALUES (?, ?, ?, ?, ?)",
        [
            (1, "OldRej", "Dev", "u1", old_dt),
            (2, "OldApp", "Dev", "u2", old_dt),
            (3, "OldRejWithApp", "Dev", "u3", old_dt),
            (4, "NewRej", "Dev", "u4", new_dt),
        ],
    )
    conn.executemany(
        "INSERT INTO evaluations (job_id, status) VALUES (?, ?)",
        [
            (1, "REJECTED_PREFILTER"),
            (2, "APPROVED"),
            (3, "REJECTED_TECH_MISMATCH"),
            (4, "REJECTED_PREFILTER"),
        ],
    )
    conn.executemany("INSERT INTO user_jobs (job_id) VALUES (?)", [(1,), (2,), (3,), (4,)])
    conn.execute("INSERT INTO applications (job_id) VALUES (3)")
    conn.commit()
    conn.close()

    res = prune_rejected_jobs(retention_days=30, db_path=str(db_file))
    assert res["deleted_jobs"] == 1

    conn = sqlite3.connect(db_file)
    remaining_ids = [r[0] for r in conn.execute("SELECT id FROM jobs ORDER BY id").fetchall()]
    assert remaining_ids == [2, 3, 4]
