"""Daily pg_dump backup of PostgreSQL uploaded to Cloudflare R2."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.core.r2_storage import R2_BUCKET, _get_s3_client, is_r2_configured


def run_backup() -> str:
    """Dump DATABASE_URL via pg_dump -Fc and upload to R2 backups/ prefix."""
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if not db_url:
        raise RuntimeError("DATABASE_URL is not set")
    if not is_r2_configured():
        raise RuntimeError("Cloudflare R2 credentials are not configured")

    client = _get_s3_client()
    if not client:
        raise RuntimeError("Failed to initialize R2 S3 client")

    stamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d_%H%M")
    r2_key = f"backups/karriere-{stamp}.dump"
    bucket = os.environ.get("R2_BUCKET_NAME", R2_BUCKET)

    fd, tmp_path = tempfile.mkstemp(prefix="karriere_pg_", suffix=".dump")
    os.close(fd)
    try:
        subprocess.run(
            ["pg_dump", "-Fc", "-f", tmp_path, db_url],
            check=True,
        )
        client.upload_file(tmp_path, bucket, r2_key)
        return r2_key
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


if __name__ == "__main__":
    print("Uploaded backup:", run_backup())
