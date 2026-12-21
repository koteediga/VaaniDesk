import logging
import logging.handlers
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import dashboard_metrics, get_conn, init_db, list_all_events
from .seed import seed_if_needed
from .ws import router as ws_router

Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
file_handler = logging.handlers.RotatingFileHandler(
    Path(settings.log_dir) / "app.log", maxBytes=2_000_000, backupCount=3
)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    handlers=[file_handler, logging.StreamHandler()],
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if settings.seed_on_start:
        seeded = seed_if_needed()
        logging.getLogger("vaniidesk").info("Seed data %s", "created" if seeded else "already present")
    yield


app = FastAPI(title="VaaniDesk", version="1.0", lifespan=lifespan)
app.include_router(ws_router)
static_dir = Path(__file__).parent / "static"
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "voice_available": settings.available,
        "database": settings.database_path,
        "demo_mode": settings.demo_mode,
    }


@app.get("/api/events")
def api_events() -> dict:
    conn = get_conn()
    try:
        return {"events": list_all_events(conn)}
    finally:
        conn.close()


@app.get("/api/metrics")
def api_metrics() -> dict:
    conn = get_conn()
    try:
        return dashboard_metrics(conn)
    finally:
        conn.close()
