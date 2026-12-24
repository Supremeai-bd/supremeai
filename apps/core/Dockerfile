# Stage 1: Runtime & Verification Runner
# Base interpreter is 3.12 to stay aligned with the CI runner toolchain.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    PYTHONPATH=/opt

# Render injects RENDER_GIT_COMMIT as a build arg for Docker services.
# Bake it into the runtime env so /release can report the running commit SHA
# (HTTP 200 alone is only PROCESS_ALIVE, never VERIFIED).
ARG RENDER_GIT_COMMIT=""
ENV RENDER_GIT_COMMIT=${RENDER_GIT_COMMIT} GIT_COMMIT=${RENDER_GIT_COMMIT}

RUN apt-get update && apt-get install -y --no-install-recommends curl perl-base bash && rm -rf /var/lib/apt/lists/* \
    && addgroup --system supremeai && adduser --system supremeai --ingroup supremeai

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

# Fail the image build rather than production boot if SQLAlchemy's async
# runtime dependency or required route packages are missing. litellm is the
# LLM gateway's only completion path: without it chat silently degrades to the
# canned fallback answer (it is imported lazily, so boot alone never notices).
RUN python -c "import aiohttp, boto3, bs4, email_validator, greenlet, litellm, sse_starlette; from sqlalchemy.ext.asyncio import create_async_engine; print('Runtime dependencies available')"

COPY --chown=supremeai:supremeai . .
RUN mkdir -p /app/data /app/uploads /app/logs /app/tmp && chown -R supremeai:supremeai /app/data /app/uploads /app/logs /app/tmp

# Make both `core` and `apps.core` importable packages at runtime
# (main.py/worker.py use `from core.xxx` while newer modules use `from apps.core.xxx`).
# Docker WORKDIR is /app (= core contents), so expose /opt/core and symlink /opt/apps/core -> /opt/core.
RUN rm -rf /opt/core /opt/apps && mkdir -p /opt/core /opt/apps \
    && cp -r /app/. /opt/core/ && touch /opt/core/__init__.py /opt/apps/__init__.py \
    && ln -s /opt/core /opt/apps/core

# Heavy verification belongs to the dedicated CI runner, not the production
# image build. Keeping it here makes every Render auto-deploy run the full
# suite and consumes the free build-minute budget twice when a CI API trigger
# is also present.

USER supremeai
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=5 \
  CMD python -c "import os, urllib.request; p=os.getenv('PORT','8080'); urllib.request.urlopen(f'http://127.0.0.1:{p}/health/live', timeout=4)" || exit 1

CMD ["python", "main.py"]
