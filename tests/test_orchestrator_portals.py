import subprocess
import sys
import src.scrapers.orchestrator as orch


def test_orchestrator_imports_greenhouse():
    assert hasattr(orch, "run_scrape_greenhouse")


def test_run_safe_isolates_portal_exception():
    called = []

    def boom():
        raise RuntimeError("portal down")

    def ok():
        called.append("ok")

    assert orch._run_safe("broken", boom) is False
    assert orch._run_safe("healthy", ok) is True
    assert called == ["ok"]


def test_orchestrator_cli_exposes_greenhouse_flag():
    res = subprocess.run(
        [sys.executable, "-m", "src.scrapers.orchestrator", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--greenhouse" in res.stdout
