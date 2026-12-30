from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import ALLOWED_ORIGINS
from app.database import Base, engine
from app import auth, activity, recommendations, shopping_memory, recovery, security
from app.sessions import cache
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from redis import RedisError
from app.routers import agent, analytics, audit, cart, catalog, limits, orders, webhooks

Base.metadata.create_all(bind=engine)

@asynccontextmanager
async def lifespan(app):
    stop = asyncio.Event()
    task = asyncio.create_task(activity.worker(stop))
    try:
        yield
    finally:
        stop.set()
        await task


app = FastAPI(title="TrustRail — Agentic Commerce", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(activity.router)
app.include_router(recommendations.router)
app.include_router(shopping_memory.router)
app.include_router(recovery.router)
app.include_router(security.router)
app.include_router(analytics.router)
app.include_router(cart.router)
app.include_router(limits.router)
app.include_router(catalog.router)
app.include_router(orders.router)
app.include_router(webhooks.router)
app.include_router(agent.router)
app.include_router(audit.router)

app.mount("/test", StaticFiles(directory="static", html=True), name="static")


@app.middleware("http")
async def browser_policy(request: Request, call_next):
    origin = request.headers.get("origin")
    if (request.method in {"POST", "PATCH", "PUT", "DELETE"} and request.url.path != "/api/webhooks/razorpay"
            and origin and origin not in ALLOWED_ORIGINS and origin != str(request.base_url).rstrip("/")):
        return JSONResponse({"detail": "Untrusted origin"}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith(("/api/", "/test/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/approvals/"):
        return JSONResponse({"detail": "Check the approval request."}, status_code=422)
    if request.url.path.startswith("/api/me/limits"):
        return JSONResponse({"detail": "Check the spending limits and field types."}, status_code=422)
    if request.url.path.startswith("/api/auth/"):
        return JSONResponse({"detail": "Use a valid email and a password of 12–128 characters."}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """Fail readiness without disclosing connection strings or provider keys."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1 FROM products LIMIT 1"))
        cache.ping()
    except (SQLAlchemyError, RedisError):
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}
