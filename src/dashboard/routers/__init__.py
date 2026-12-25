"""Dashboard API routers.

Each module owns one resource area and is mounted by
:func:`src.dashboard.app.create_app`.
"""

from src.dashboard.routers import (
    ai_keys,
    application_download,
    auth,
    billing,
    dismissals,
    documents,
    extension_dist,
    generation,
    gmail_sync,
    jobs,
    scraper,
    seeds,
    sync,
    tracker,
)

ALL_ROUTERS = [
    auth.router,
    billing.router,
    ai_keys.router,
    jobs.router,
    tracker.router,
    documents.router,
    application_download.router,
    seeds.router,
    dismissals.router,
    scraper.router,
    generation.router,
    sync.router,
    gmail_sync.router,
    extension_dist.router,
]

__all__ = ["ALL_ROUTERS"]
