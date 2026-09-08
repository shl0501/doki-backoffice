FROM ghcr.io/astral-sh/uv:0.8.0 AS uv

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /opt/relationship-quest-eval

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev --no-editable

USER 65532:65532
ENV PATH="/opt/relationship-quest-eval/.venv/bin:${PATH}"
ENTRYPOINT ["relationship-quest-eval"]
CMD ["--help"]
