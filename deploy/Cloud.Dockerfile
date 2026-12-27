FROM node:22-bookworm-slim AS dashboard
WORKDIR /web
ENV NEXT_TELEMETRY_DISABLED=1 CLOUD_EXPORT=1 NEXT_PUBLIC_API_BASE_URL=""
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/tsconfig.json frontend/next.config.ts frontend/postcss.config.mjs ./
COPY frontend/app ./app
COPY frontend/lib ./lib
COPY frontend/public ./public
RUN npm run build -- --webpack

FROM python:3.12-slim-bookworm
WORKDIR /service
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MALLOC_ARENA_MAX=2 TRUSTRAIL_TEST_MODE_ONLY=1 ALLOWED_ORIGINS=""
RUN useradd --create-home --uid 10001 paypilot
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY backend/app ./app
COPY backend/static ./static
RUN python -m app.embeddings
COPY --from=dashboard /web/out /service/dashboard
USER paypilot
EXPOSE 10000
ENV SEARCH_USE_PRIMARY=1
CMD ["sh","-ec","python -m app.cloud && exec python -m uvicorn app.cloud:app --host 0.0.0.0 --port ${PORT:-10000} --no-proxy-headers --limit-concurrency 24 --no-access-log"]
