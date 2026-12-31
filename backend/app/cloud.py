"""Single-service Render entry point. Local Compose continues to use app.main."""
import os
import time

from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

for required in ("DATABASE_URL", "REDIS_URL", "MERCHANT_EMAIL", "MERCHANT_PASSWORD"):
    if not os.getenv(required):
        raise RuntimeError(f"Missing {required}")
if not os.getenv("RAZORPAY_KEY_ID") or not os.getenv("RAZORPAY_KEY_SECRET"):
    os.environ.update(RAZORPAY_KEY_ID="rzp_test_disabled", RAZORPAY_KEY_SECRET="disabled")
chat_enabled = bool(os.getenv("GEMINI_API_KEY"))
if not chat_enabled:
    os.environ["GEMINI_API_KEY"] = "disabled"


def initialize():
    from app.auth import Credentials, create_user
    from app.database import SessionLocal
    from app.models import User
    from app.search import connection
    from app.seed import seed

    seed()
    with connection() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("CREATE TABLE IF NOT EXISTS product_vectors (digest text PRIMARY KEY, embedding vector(384) NOT NULL)")
    with SessionLocal.begin() as db:
        email = os.environ["MERCHANT_EMAIL"].casefold()
        user = db.query(User).filter_by(email=email).first()
        if user is None:
            create_user(db, Credentials(email=email, password=os.environ["MERCHANT_PASSWORD"]), "merchant")
        elif user.role != "merchant":
            raise RuntimeError("Merchant email already in use")


if __name__ == "__main__":
    initialize()
else:
    from app.main import app
    from app.sessions import cache
    from redis import RedisError
    from starlette.concurrency import run_in_threadpool

    domain = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if domain:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[domain, "localhost", "127.0.0.1"])

    def limited(group, limit):
        key = f"public:{group}:{int(time.time()) // 60}"
        with cache.pipeline() as pipe:
            count, _ = pipe.incr(key).expire(key, 120).execute()
        return count > limit

    @app.middleware("http")
    async def public_policy(request, call_next):
        # Render terminates TLS. Never infer the origin from client-supplied forwarded headers.
        if domain:
            request.scope["scheme"] = "https"
        path = request.scope["path"]
        if path.rstrip("/") == "/api/agent/chat" and not chat_enabled:
            return JSONResponse({"detail": "Chat is disabled until the merchant connects Gemini."}, 503)
        if path.startswith("/api/") and request.method in {"POST", "DELETE", "PATCH", "PUT"} and path != "/api/webhooks/razorpay":
            group, limit = ("auth", 15) if path.startswith("/api/auth/") else ("writes", 60)
            if path.rstrip("/") == "/api/me/activity/events":
                group, limit = "activity", 120
            if path.startswith("/api/agent/"):
                group, limit = "agent", 6
            try:
                if await run_in_threadpool(limited, group, limit):
                    return JSONResponse({"detail": "Demo limit reached. Retry in a minute."}, 429)
            except RedisError:
                return JSONResponse({"detail": "Temporarily unavailable."}, 503)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse("static/home.html", headers={"Cache-Control": "no-cache"})

    @app.get("/merchant", include_in_schema=False)
    def merchant():
        return FileResponse("dashboard/index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse("dashboard/favicon.ico")

    app.mount("/_next", StaticFiles(directory="dashboard/_next"), name="dashboard-assets")
