FROM ghcr.io/astral-sh/uv:0.11.33@sha256:77280f2f771df71f90786c314fe1bbc1e023feac652969bbf139c280babf2eb7 AS uv
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    uv sync --frozen --no-dev --no-cache --no-install-project && \
    useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin syncbot && \
    mkdir data artifacts && chown syncbot:syncbot data artifacts
COPY optibot ./optibot
COPY main.py ask.py web.py ./
COPY static ./static
USER syncbot
ENTRYPOINT ["python", "main.py"]
