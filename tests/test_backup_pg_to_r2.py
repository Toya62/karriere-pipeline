from unittest.mock import patch, MagicMock
import os
from scripts.backup_pg_to_r2 import run_backup


def test_run_backup_dumps_uploads_to_r2_and_cleans_temp(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:5432/db")
    monkeypatch.setenv("R2_BUCKET_NAME", "karriere-bucket")
    mock_client = MagicMock()

    def fake_pg_dump(cmd, **kwargs):
        dump_path = cmd[cmd.index("-f") + 1]
        with open(dump_path, "wb") as f:
            f.write(b"PGDMP")
        return MagicMock(returncode=0)

    with patch("scripts.backup_pg_to_r2.is_r2_configured", return_value=True), \
         patch("scripts.backup_pg_to_r2._get_s3_client", return_value=mock_client), \
         patch("scripts.backup_pg_to_r2.subprocess.run", side_effect=fake_pg_dump) as mock_run:
        key = run_backup()

    assert key.startswith("backups/karriere-") and key.endswith(".dump")
    mock_run.assert_called_once()
    mock_client.upload_file.assert_called_once()
    uploaded_local_path = mock_client.upload_file.call_args[0][0]
    assert not os.path.exists(uploaded_local_path)
