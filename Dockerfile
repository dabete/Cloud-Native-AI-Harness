FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# folders shared from Windows belong to another user, which git refuses without safe.directory
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*'

WORKDIR /app

ENV PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock README.md ./ 
RUN uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN uv sync --locked --no-dev

RUN mkdir -p workspace logs

CMD ["uv", "run", "--no-sync", "fastapi", "run", "src/harness/api.py"]
