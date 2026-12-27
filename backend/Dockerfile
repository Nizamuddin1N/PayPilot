FROM python:3.12-slim-bookworm AS base
WORKDIR /service
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN useradd --create-home --uid 10001 trustrail
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY . .
RUN python -m app.embeddings
USER trustrail

FROM base AS tests
CMD ["python", "-m", "unittest", "-v", "test_phase1"]

FROM base AS api
EXPOSE 8000
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-proxy-headers"]
