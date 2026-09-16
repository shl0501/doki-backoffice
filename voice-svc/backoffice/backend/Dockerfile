# Voice backoffice API image (Python). Build context is backoffice/backend/ (NOT the repository
# root — the Node image that built from the root is gone):
#   docker build -t voice-backoffice backoffice/backend
# The ml extra (torch, speechbrain, ...) and ffmpeg stay out of this image; the worker and the
# evaluation commands run on the operator PC with `uv sync --extra ml`.
# Runtime env (API_TOKEN, ALLOWED_ORIGINS, DATABASE_URL, S3_*, ...) comes from the container.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
RUN pip install --no-cache-dir uv

# Dependencies first so source edits do not invalidate this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
# Files read at runtime from next to app/ (voice seed data, later pipeline configs).
COPY resources ./resources
RUN uv sync --frozen --no-dev

EXPOSE 8788
CMD ["voice-backoffice", "serve"]
