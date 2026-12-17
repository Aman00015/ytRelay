import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from time import monotonic

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .api import callbacks, router
from .config import DEFAULT_TEMPLATE, Settings, configure_logging
from .db import database
from .events import recover
from .models import Preference
from .scheduler import start_scheduler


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
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=False,
                                     transport=transport, trust_env=False) as client:
            app.state.client = client
            scheduler = start_scheduler(session, client, settings) if schedule else None
            try:
                yield
            finally:
                if scheduler:
                    scheduler.shutdown(wait=False)
        engine.dispose()

    app = FastAPI(title="ytRelay", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    windows = OrderedDict()

    @app.middleware("http")
    async def limit_requests(request: Request, call_next):
        path = request.url.path
        if path.startswith(("/api/", "/webhooks/youtube/")) and request.method != "OPTIONS":
            action = request.method == "POST" and (path.endswith("/test") or "/retry/" in path)
            group = "callbacks" if path.startswith("/webhooks/") else ("send" if action else "api")
            quota = {"callbacks": 360, "api": 600, "send": 20}[group]
            key = (request.client.host if request.client else "", group)
            minute = int(monotonic() // 60)
            window, count = windows.get(key, (minute, 0))
            count = count + 1 if window == minute else 1
            windows[key] = minute, count
            windows.move_to_end(key)
            if len(windows) > 2048:
                windows.popitem(last=False)
            if count > quota:
                return JSONResponse({"detail": "Too many requests. Try again shortly."}, status_code=429,
                                    headers={"Retry-After": "60"})
        return await call_next(request)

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
    app.include_router(callbacks)
    app.add_middleware(CORSMiddleware,
                       allow_origins=[v.strip() for v in settings.cors_origins.split(",") if v.strip()],
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
    return app


logging.getLogger("ytrelay").setLevel(logging.INFO)
app = create_app()
