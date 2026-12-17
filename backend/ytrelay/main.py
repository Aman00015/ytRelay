import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from time import monotonic

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import demo
from .api import callbacks, public, router
from .config import DEFAULT_TEMPLATE, Settings, configure_logging
from .db import database
from .events import recover
from .models import Preference
from .scheduler import start_scheduler, stop_scheduler


def create_app(settings: Settings | None = None, *, transport=None, schedule: bool = True):
    settings = settings or Settings()
    configure_logging()

    @asynccontextmanager
    async def lifespan(app):
        settings.cipher
        engine, session = database(settings)
        app.state.session = session
        with session.begin() as db:
            if not db.get(Preference, 1):
                db.add(Preference(poll_interval_minutes=settings.poll_interval_minutes, default_template=DEFAULT_TEMPLATE))
            if schedule:
                recover(db)
            demo.expire_workspaces(db, settings)
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=False,
                                     transport=transport, trust_env=False) as client:
            app.state.client = client
            scheduler = start_scheduler(session, client, settings) if schedule else None
            try:
                yield
            finally:
                if scheduler:
                    await stop_scheduler(*scheduler)
        engine.dispose()

    app = FastAPI(title="ytRelay", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    windows = OrderedDict()

    def over_limit(key, quota):
        minute = int(monotonic() // 60)
        window, count = windows.get(key, (minute, 0))
        count = count + 1 if window == minute else 1
        windows[key] = minute, count
        windows.move_to_end(key)
        if len(windows) > 4096:
            windows.popitem(last=False)
        return count > quota

    @app.middleware("http")
    async def limit_requests(request: Request, call_next):
        path = request.url.path
        is_demo = path.startswith("/api/demo/")
        peer = request.client.host if request.client else ""
        if is_demo and request.method != "OPTIONS":
            key = demo.session_id(request.cookies.get(demo.COOKIE))
            if request.method != "GET":
                total_quota = max(120, settings.demo_mutations_per_minute * 10)
                limited = (over_limit(("demo-mutation-total",), total_quota)
                           or over_limit(("demo-mutation", key or peer), settings.demo_mutations_per_minute))
            else:
                limited = over_limit(("demo-read", key or peer), 600)
            if limited:
                return JSONResponse({"detail": "Too many demo requests. Try again shortly."}, status_code=429,
                                    headers={"Retry-After": "60", "Cache-Control": "no-store"})
            if request.method == "PUT" or path == "/api/demo/channels/resolve":
                size = request.headers.get("content-length", "")
                if not size.isascii() or not size.isdecimal() or len(size) > 5 or int(size) > 32768:
                    return JSONResponse({"detail": "Use a request body of 32 KiB or less."}, status_code=413,
                                        headers={"Cache-Control": "no-store"})
        elif path.startswith(("/api/", "/webhooks/youtube/")) and request.method != "OPTIONS":
            action = request.method == "POST" and (path.endswith("/test") or "/retry/" in path)
            group = "callbacks" if path.startswith("/webhooks/") else ("send" if action else "api")
            quota = {"callbacks": 360, "api": 600, "send": 20}[group]
            if over_limit((group, peer), quota):
                return JSONResponse({"detail": "Too many requests. Try again shortly."}, status_code=429,
                                    headers={"Retry-After": "60"})
        response = await call_next(request)
        if is_demo or path == "/api/mode":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, error):
        fields = [".".join(str(part) for part in item["loc"][1:]) for item in error.errors()[:3]]
        names = ", ".join(filter(None, fields))
        detail = f"Check the input fields ({names})." if names else "Check the request input."
        return JSONResponse({"detail": detail}, status_code=422)

    @app.get("/health")
    async def health():
        with app.state.session() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(router)
    app.include_router(public)
    app.include_router(callbacks)
    app.add_middleware(CORSMiddleware,
                       allow_origins=[v.strip() for v in settings.cors_origins.split(",") if v.strip()],
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
    if settings.frontend_dir:
        index = settings.frontend_dir / "index.html"
        app.mount("/assets", StaticFiles(directory=settings.frontend_dir / "assets"), name="assets")

        @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        async def frontend(path: str):
            if path.split("/", 1)[0] in {"api", "webhooks", "health"}:
                raise HTTPException(404, "This route could not be found.")
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return app


logging.getLogger("ytrelay").setLevel(logging.INFO)
app = create_app()
