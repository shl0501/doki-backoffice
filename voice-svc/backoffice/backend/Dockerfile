# Voice backoffice images (Python). Build context is backoffice/backend/.
#   docker build -t voice-backoffice backoffice/backend                    # API (default = last stage)
#   docker build --target worker -t voice-backoffice-worker backoffice/backend
#
# Two images from one package: the API stays slim; the worker adds the ml extra (torch, speechbrain,
# soundfile, parselmouth, msgpack) and ffmpeg, and runs `voice-backoffice worker`. The worker's
# disk is a cache — the run record is the DB snapshot plus S3 `generation-work/*` (app.worker.sync),
# so mount a volume at /work only to keep caches (hf-cache, acceptance/stress audio) warm.
# Runtime env (API_TOKEN, ALLOWED_ORIGINS, DATABASE_URL, S3_*, FISH_AUDIO_API_KEY, ...) comes from
# the container.

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
RUN pip install --no-cache-dir uv
COPY pyproject.toml uv.lock ./

# ── worker: generation pipeline, evaluation commands ────────────────────────────────────────
FROM base AS worker

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-nanum \
 && rm -rf /var/lib/apt/lists/*

# CPU-only torch. The lock resolves torch from PyPI, whose Linux wheel pulls the CUDA stack
# (nvidia-*, triton — the image was 19 GB). Speaker embeddings (ECAPA) run fine on CPU, so every
# package below is skipped from the locked sync and torch/torchaudio come from the PyTorch CPU
# index at the locked versions instead. Keep TORCH_VERSION/TORCHAUDIO_VERSION equal to uv.lock.
ARG TORCH_VERSION=2.14.0
ARG TORCHAUDIO_VERSION=2.11.0
ARG TORCH_CPU_INDEX=https://download.pytorch.org/whl/cpu
ENV UV_SKIP_CUDA="--no-install-package torch --no-install-package torchaudio \
--no-install-package triton --no-install-package cuda-bindings --no-install-package cuda-pathfinder \
--no-install-package cuda-toolkit --no-install-package nvidia-cublas --no-install-package nvidia-cuda-cupti \
--no-install-package nvidia-cuda-nvrtc --no-install-package nvidia-cuda-runtime \
--no-install-package nvidia-cudnn-cu13 --no-install-package nvidia-cufft --no-install-package nvidia-cufile \
--no-install-package nvidia-curand --no-install-package nvidia-cusolver --no-install-package nvidia-cusparse \
--no-install-package nvidia-cusparselt-cu13 --no-install-package nvidia-nccl-cu13 \
--no-install-package nvidia-nvjitlink --no-install-package nvidia-nvshmem-cu13 --no-install-package nvidia-nvtx"
# Dependencies first so source edits do not invalidate this (large) layer.
RUN uv sync --frozen --no-dev --extra ml --no-install-project $UV_SKIP_CUDA \
 && uv pip install --no-deps --index-url "$TORCH_CPU_INDEX" \
      "torch==${TORCH_VERSION}+cpu" "torchaudio==${TORCHAUDIO_VERSION}+cpu"
COPY app ./app
COPY resources ./resources
# --inexact: keep the CPU torch the locked sync would not install itself.
RUN uv sync --frozen --no-dev --extra ml --inexact $UV_SKIP_CUDA

ENV VOICE_WORK_ROOT=/work \
    HF_HOME=/work/hf-cache \
    FFMPEG_FONT_PATH=/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf
VOLUME ["/work"]
CMD ["voice-backoffice", "worker"]

# ── api (default): FastAPI backoffice API ────────────────────────────────────────────────────
FROM base AS api

RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
# Files read at runtime from next to app/ (voice seed data, pipeline configs and profiles).
COPY resources ./resources
RUN uv sync --frozen --no-dev

EXPOSE 8788
CMD ["voice-backoffice", "serve"]
