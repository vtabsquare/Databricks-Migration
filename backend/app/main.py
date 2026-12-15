from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import hash_password
from app.api.routes import router
from app.api.connectors import router as connector_router
from app.api.agent import router as agent_router
from app.models.entities import User
from app.models import canonical
from app.services.engine import uid
from app.core.schema_upgrade import ensure_source_columns, ensure_project_columns, ensure_auth_columns
from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as DatabaseTimeout
from fastapi.responses import JSONResponse

s=get_settings()
Base.metadata.create_all(engine)
ensure_source_columns(engine)
ensure_project_columns(engine)
ensure_auth_columns(engine)
with SessionLocal() as db:
    # Preserve explicit user roles; only normalize missing roles to ENGINEER (never auto-promote to ADMIN)
    users = db.scalars(select(User)).all()
    for u in users:
        if u.email and "@" in u.email:
            u.username = u.email
            if not u.role:
                u.role = "ENGINEER"
    db.commit()
from contextlib import asynccontextmanager
from app.services.scheduler_service import start_scheduler, stop_scheduler

@asynccontextmanager
async def lifespan(app: FastAPI):
    if s.incremental_sync_enabled:
        start_scheduler()
    yield
    stop_scheduler()

app=FastAPI(title=s.app_name,version="3.0.0",lifespan=lifespan)

@app.exception_handler(DatabaseTimeout)
async def database_busy(request, exc):
    return JSONResponse(status_code=503, content={"detail":"Control database is busy; retry shortly"}, headers={"Retry-After":"5"})
app.add_middleware(CORSMiddleware,allow_origins=s.origins,allow_credentials=True,allow_methods=["*"],allow_headers=["*"])

class SecurityHeaders(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path in {"/health", "/healthz"}:
            return await call_next(request)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["Referrer-Policy"]="strict-origin-when-cross-origin"
        # Allow iframe embedding on client websites and portal integration
        if "X-Frame-Options" in response.headers:
            del response.headers["X-Frame-Options"]
        if request.url.path.startswith("/docs") or request.url.path.startswith("/redoc"):
            response.headers["Content-Security-Policy"]=("default-src 'self' https: data:; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https:; font-src 'self' data: https:; frame-ancestors *;")
        else:
            response.headers["Content-Security-Policy"]="default-src 'self' 'unsafe-inline' 'unsafe-eval' https: data: blob:; img-src 'self' https: data: blob:; font-src 'self' https: data:; connect-src 'self' https: http: ws: wss:; frame-ancestors *;"
        return response
app.add_middleware(SecurityHeaders)
app.include_router(router)
app.include_router(connector_router)
app.include_router(agent_router)
@app.get("/health", tags=["System"])
@app.get("/healthz", tags=["System"])
async def root_health():
    return {"status": "ok", "service": "migration-factory"}

frontend_dir = Path("/app/frontend_dist")
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
