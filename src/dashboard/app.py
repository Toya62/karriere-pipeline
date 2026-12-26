"""FastAPI application for the Karriere Pipeline dashboard.

Mounts the JSON API routers, serves the static SPA assets and application PDFs,
and applies the loopback-only CORS policy. The public entrypoint lives in
:mod:`src.dashboard.server`.

Run standalone for development with::

    uvicorn src.dashboard.app:app --host 127.0.0.1 --port 8000
"""

import mimetypes
import os
import sys
import threading
import time
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from src.core.logger import get_logger
from src.dashboard import state
from src.dashboard.git_ops import (
    GIT_LOCK,
    git_current_branch,
    git_in_progress,
    git_root,
    reap_zombies,
    safe_pull_rebase,
)
from src.dashboard.routers import ALL_ROUTERS
from src.dashboard.routers.auth import get_current_user

logger = get_logger(__name__)

MAX_BODY_BYTES = 10 * 1024 * 1024
CACHE_CONTROL = "no-cache, no-store, must-revalidate"
STATIC_ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"

# --------------------------------------------------------------------------- #
# Asset resolution
# --------------------------------------------------------------------------- #
def _dashboard_asset_path(asset: str) -> str:
    """Resolve dashboard assets from a checkout or an installed distribution."""
    checkout_path = os.path.join(os.getcwd(), "dashboard", asset)
    if os.path.isfile(checkout_path):
        return checkout_path
    return os.path.join(sys.prefix, "dashboard", asset)


def _dashboard_build_dir() -> Path | None:
    """Resolve the Vite SPA build directory to an absolute repo-local path.

    Checks the checkout first (``<cwd>/dashboard/app``) then the installed
    distribution (``<sys.prefix>/dashboard/app``). Returns ``None`` when no
    build is present so callers can 404 cleanly instead of leaking arbitrary
    files from the repository.
    """
    repo_root = Path(os.getcwd())
    for candidate in (repo_root / "dashboard" / "app", Path(sys.prefix, "dashboard", "app")):
        resolved = candidate.resolve()
        try:
            resolved.relative_to(candidate.parent.resolve())
        except ValueError:
            continue
        if (resolved / "index.html").is_file():
            return resolved
    return None


def _application_pdf_path(request_path: str) -> str | None:
    """Resolve a safe, repo-local ``applications/**/*.pdf`` path (or ``None``).

    Rejects traversal, non-PDF suffixes, and symlinks escaping ``applications/``.
    """
    relative_path = urllib.parse.unquote(request_path).lstrip("/")
    if "\\" in relative_path or not relative_path.startswith("applications/"):
        return None
    requested_relative_path = relative_path[len("applications/"):]
    components = requested_relative_path.split("/")
    if not requested_relative_path or any(component in {"", ".", ".."} for component in components):
        return None
    if Path(requested_relative_path).suffix.lower() != ".pdf":
        return None

    applications_root = Path(os.getcwd(), "applications").resolve()
    for candidate in applications_root.rglob("*"):
        if candidate.is_symlink() or candidate.suffix.lower() != ".pdf" or not candidate.is_file():
            continue
        try:
            resolved_candidate = candidate.resolve(strict=True)
            resolved_candidate.relative_to(applications_root)
            candidate_relative_path = candidate.relative_to(applications_root).as_posix()
        except (OSError, ValueError):
            continue
        if candidate_relative_path == requested_relative_path:
            return str(resolved_candidate)
    return None


# --------------------------------------------------------------------------- #
# CORS policy (loopback-only)
# --------------------------------------------------------------------------- #
_ALLOWED_ORIGINS = {
    "http://localhost",
    "https://localhost",
    "http://127.0.0.1",
    "https://127.0.0.1",
    "http://localhost:3000",
    "https://localhost:3000",
    "http://127.0.0.1:3000",
    "https://127.0.0.1:3000",
    "http://localhost:8000",
    "https://localhost:8000",
    "http://127.0.0.1:8000",
    "https://127.0.0.1:8000",
    "https://karriere-pipeline.duckdns.org",
}


_CONFIGURED_EXTENSION_ORIGINS = {
    f"chrome-extension://{ext.strip()}"
    for ext in os.environ.get("SARATHI_EXTENSION_ID", "").split(",")
    if ext.strip()
}


_CONFIGURED_CORS_ORIGINS = {
    origin.strip().rstrip("/")
    for origin in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
}


def _cors_origin_header(origin: str) -> str | None:
    """Return the echoed origin when it is an allowed loopback, configured frontend, or trusted extension origin."""
    if not origin:
        return None
    if origin in _ALLOWED_ORIGINS:
        return origin
    if origin in _CONFIGURED_CORS_ORIGINS:
        return origin
    if origin in _CONFIGURED_EXTENSION_ORIGINS:
        return origin
    return None


def _is_origin_allowed(origin: str) -> bool:
    if not origin:
        return True
    return _cors_origin_header(origin) is not None


class DashboardCORSMiddleware(BaseHTTPMiddleware):
    """Loopback CORS handling with an explicit 403 for disallowed preflights."""

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("Origin", "")
        cors_origin = _cors_origin_header(origin)

        if request.method == "OPTIONS":
            if origin and not _is_origin_allowed(origin):
                return Response(status_code=403)
            response = Response(status_code=204)
        else:
            response = await call_next(request)

        if cors_origin:
            response.headers["Access-Control-Allow-Origin"] = cors_origin
            response.headers["Vary"] = "Origin"
        elif not origin:
            response.headers["Access-Control-Allow-Origin"] = "http://localhost:8000"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Max-Age"] = "86400"
        return response


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Attach correlation request_id and baseline security headers to responses."""

    async def dispatch(self, request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        start_time = time.monotonic()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.monotonic() - start_time) * 1000, 2)
            logger.error(f"[{req_id}] {request.method} {request.url.path} failed after {duration_ms}ms")
            raise
        duration_ms = round((time.monotonic() - start_time) * 1000, 2)
        response.headers["X-Request-ID"] = req_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized request bodies with a JSON 413 before routing."""

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("Content-Length")
        if content_length is not None:
            try:
                length = int(content_length)
            except ValueError:
                return JSONResponse(status_code=400, content={"error": "Invalid Content-Length header"})
            if length < 0 or length > MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"error": f"Payload exceeds limit ({MAX_BODY_BYTES} bytes)"},
                )
        return await call_next(request)


# --------------------------------------------------------------------------- #
# Background workers
# --------------------------------------------------------------------------- #
def _prewarm_cache() -> None:
    """Verify database connectivity at server startup."""
    def _load():
        try:
            from src.db.database import get_db_connection, is_postgres, setup_db
            db_path = os.path.join('data', 'karriere.db')
            if is_postgres() or os.path.exists(db_path):
                conn = setup_db(db_path)
                cursor = conn.cursor()
                cursor.execute("SELECT COUNT(*) FROM jobs")
                cnt = cursor.fetchone()[0]
                conn.close()
                db_type = "PostgreSQL" if is_postgres() else "SQLite"
                logger.info(f"Database prewarm check: {cnt} jobs in {db_type}")
        except Exception as e:
            logger.debug(f"Cache pre-warm check error: {e}")

    threading.Thread(target=_load, daemon=True).start()


def _auto_pull_worker() -> None:
    """Periodically pull fresh data from origin/main in the background."""
    root_dir = git_root()
    while True:
        try:
            time.sleep(60)
            with GIT_LOCK:
                # Never touch a repo that is mid-operation or on a feature branch.
                branch = git_current_branch(root_dir)
                if branch not in ("main", "master") or git_in_progress(root_dir):
                    continue
                import subprocess
                subprocess.run(["git", "fetch", "origin", "main"], cwd=root_dir, capture_output=True)
                res = subprocess.run(["git", "log", "HEAD..origin/main", "--oneline"],
                                     cwd=root_dir, capture_output=True, text=True)
                new_commits = res.stdout.strip()
                if new_commits:
                    logger.info(f"[Auto-Pull] Detected new commits on origin/main:\n{new_commits}")
                    ok, detail = safe_pull_rebase(root_dir)
                    if ok:
                        logger.info("✓ [Auto-Pull] Successfully synchronized local repository with latest GitHub commits!")
                        try:
                            from src.db import sync_remote_git_db
                            sync_remote_git_db()
                        except Exception as sync_err:
                            logger.warning(f"[Auto-Pull] DB sync error: {sync_err}")
                        state.clear_data_caches()
                    else:
                        logger.warning(f"[Auto-Pull] {detail}")
        except Exception as e:
            logger.debug(f"Auto-pull background check error: {e}")
        finally:
            reap_zombies()


@asynccontextmanager
async def _lifespan(app: FastAPI):
    _prewarm_cache()
    if os.environ.get("KARRIERE_GIT_SYNC", "true").lower() not in {"0", "false", "no"}:
        threading.Thread(target=_auto_pull_worker, daemon=True).start()
    yield
    try:
        from src.dashboard.cache import close_redis_client
        close_redis_client()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------------- #
def create_app() -> FastAPI:
    """Build the dashboard FastAPI application."""
    app = FastAPI(title="Karriere Pipeline Dashboard", version="2.1.0", lifespan=_lifespan)

    # Enable Gzip compression for all API payloads > 1KB (shrinks /api/jobs & /api/tracker by ~90%)
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    # Innermost first: CORS wraps the size guard so preflights and 413s still
    # carry the loopback CORS headers.
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(DashboardCORSMiddleware)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": f"Invalid JSON payload: {exc.errors()}"})

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception):
        req_id = getattr(request.state, "request_id", "")
        logger.error(f"Unhandled error on {request.url.path} [{req_id}]: {exc}")
        return JSONResponse(
            status_code=500,
            content={"error": "Internal server error. Reference: " + (req_id or "unknown")},
        )

    build_dir = _dashboard_build_dir()

    def _serve_dashboard_asset(asset: str, content_type: str):
        file_path = _dashboard_asset_path(asset)
        if not os.path.isfile(file_path):
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(file_path, media_type=content_type, headers={"Cache-Control": CACHE_CONTROL})

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    def index():
        if build_dir is None:
            raise HTTPException(status_code=404, detail="Dashboard build not found")
        index_path = os.path.join(str(build_dir), "index.html")
        if not os.path.isfile(index_path):
            raise HTTPException(status_code=404, detail="Dashboard index not found")
        return FileResponse(index_path, media_type="text/html; charset=utf-8", headers={"Cache-Control": CACHE_CONTROL})

    @app.get("/style.css", include_in_schema=False)
    def style_css():
        return _serve_dashboard_asset("style.css", "text/css; charset=utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    @app.get("/favicon.svg", include_in_schema=False)
    @app.get("/favicon-16x16.png", include_in_schema=False)
    @app.get("/favicon-32x32.png", include_in_schema=False)
    @app.get("/apple-touch-icon.png", include_in_schema=False)
    @app.get("/site.webmanifest", include_in_schema=False)
    def serve_root_brand_asset(request: Request):
        filename = request.url.path.lstrip("/")
        target: Path | None = None
        if build_dir is not None:
            candidate = (build_dir / filename).resolve()
            try:
                candidate.relative_to(build_dir)
                if candidate.is_file() and not candidate.is_symlink():
                    target = candidate
            except ValueError:
                pass
        if target is None:
            public_dir = (Path(os.getcwd()) / "frontend" / "public").resolve()
            candidate = (public_dir / filename).resolve()
            try:
                candidate.relative_to(public_dir)
                if candidate.is_file() and not candidate.is_symlink():
                    target = candidate
            except ValueError:
                pass
        if target is None or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return FileResponse(target, media_type=media_type, headers={"Cache-Control": CACHE_CONTROL})

    @app.get("/app/{asset_path:path}", include_in_schema=False)
    def serve_app_asset(asset_path: str):
        # Contained SPA asset serving: only real, non-symlink files that resolve
        # under the build directory are served, with a mimetype-derived type.
        clean_path = urllib.parse.unquote(asset_path).strip("/")
        if clean_path in ("", "index.html") and build_dir is not None:
            index_path = os.path.join(str(build_dir), "index.html")
            if os.path.isfile(index_path):
                return FileResponse(index_path, media_type="text/html; charset=utf-8", headers={"Cache-Control": CACHE_CONTROL})
        if build_dir is not None:
            requested = build_dir / clean_path
            target = requested.resolve()
            try:
                target.relative_to(build_dir)
                if not requested.is_symlink() and target.is_file():
                    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                    # Hashed static assets in assets/ or font files get immutable caching headers
                    is_immutable = clean_path.startswith("assets/") or target.suffix.lower() in {".js", ".css", ".woff", ".woff2", ".ttf"}
                    cache_header = STATIC_ASSET_CACHE_CONTROL if is_immutable else CACHE_CONTROL
                    return FileResponse(target, media_type=media_type, headers={"Cache-Control": cache_header})
            except ValueError:
                pass

        # Dev/test fallback: check frontend/public if SPA build is absent
        public_dir = (Path(os.getcwd()) / "frontend" / "public").resolve()
        candidate = (public_dir / clean_path).resolve()
        try:
            candidate.relative_to(public_dir)
            if candidate.is_file() and not candidate.is_symlink():
                media_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
                return FileResponse(candidate, media_type=media_type, headers={"Cache-Control": CACHE_CONTROL})
        except ValueError:
            pass

        raise HTTPException(status_code=404, detail="Not found")

    @app.get("/applications/{request_path:path}", include_in_schema=False)
    def serve_application_pdf(
        request_path: str,
        download: bool = False,
        current_user: dict = Depends(get_current_user),
    ):
        user_id = current_user.get("id", 0)
        if user_id <= 0:
            raise HTTPException(status_code=401, detail="Authentication required to access application documents.")

        is_admin = current_user.get("role") == "admin" or user_id == 1
        file_path = _application_pdf_path("/applications/" + request_path)
        if not file_path:
            raise HTTPException(status_code=404, detail="Not found")

        # Tenant ownership validation
        clean_req = request_path.lstrip("/").replace("\\", "/")
        if clean_req.startswith("user_"):
            parts = clean_req.split("/", 1)
            path_owner_str = parts[0][len("user_"):]
            if not path_owner_str.isdigit():
                raise HTTPException(status_code=403, detail="Access denied.")
            path_owner_id = int(path_owner_str)
            if path_owner_id != user_id and not is_admin:
                raise HTTPException(status_code=403, detail="Access denied: document belongs to another account.")
        elif not is_admin:
            from src.db.repositories import TrackerRepository
            if not TrackerRepository.user_owns_application_pdf(user_id, clean_req):
                raise HTTPException(status_code=403, detail="Access denied: document not found in your application records.")

        headers = {"Cache-Control": CACHE_CONTROL}
        if download:
            filename = os.path.basename(file_path)
            encoded_fn = urllib.parse.quote(filename)
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded_fn}"
        return FileResponse(file_path, media_type="application/pdf", headers=headers)

    for api_router in ALL_ROUTERS:
        app.include_router(api_router)

    return app


app = create_app()
