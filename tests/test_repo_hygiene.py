"""Tests for repository secret hygiene, gitignore enforcement, and sensitive credential protection."""

import subprocess
from pathlib import Path


def test_private_config_files_in_gitignore():
    root = Path(__file__).parent.parent
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    
    assert ".env" in gitignore
    assert "user_profile.yml" in gitignore
    assert "*.db" in gitignore or "data/*" in gitignore


def test_tracked_git_files_contain_no_live_private_keys():
    """Verify no live private keys or tokens are tracked in git."""
    root = Path(__file__).parent.parent
    res = subprocess.run(
        ["git", "grep", "-E", "AIzaSy[0-9A-Za-z_-]{33}", "--", ":!tests/fixtures*"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0, f"Found exposed Gemini API key in git tracked files: {res.stdout}"


def test_no_invisible_ai_unicode_watermarks():
    """Verify tracked source/doc files contain no invisible AI Unicode watermarks."""
    import re

    root = Path(__file__).parent.parent
    pat = re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]")
    tracked = subprocess.run(
        ["git", "ls-files", "*.py", "*.ts", "*.js", "*.md"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    hits = []
    for rel in tracked:
        p = root / rel
        if p.is_file() and pat.search(p.read_text(encoding="utf-8", errors="ignore")):
            hits.append(rel)
    assert not hits, f"Invisible AI Unicode characters found in: {hits}"
