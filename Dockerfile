# ── Builder stage ─────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Copy dependency manifests first (layer cache)
COPY pyproject.toml uv.lock ./

# Install production deps only into an isolated venv
RUN uv sync --frozen --no-dev --no-install-project

# ── Runtime stage ──────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime

WORKDIR /app

# Non-root user for security
RUN addgroup --system appgroup && adduser --system --ingroup appgroup appuser

# Copy the synced venv from builder
COPY --from=builder /app/.venv /app/.venv

# Copy source
COPY agents/       ./agents/
COPY orchestrator/ ./orchestrator/
COPY pipeline/     ./pipeline/
COPY observability/ ./observability/
COPY mappings/     ./mappings/
COPY prompts/      ./prompts/
COPY config/       ./config/
COPY scripts/      ./scripts/
COPY db/schema.sql ./db/schema.sql
COPY db/migrations/ ./db/migrations/

# Runtime directories (bind-mount in production)
RUN mkdir -p outputs/briefs outputs/audit db/cache && \
    chown -R appuser:appgroup /app

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

USER appuser

CMD ["python", "scripts/run_monthly.py", "--help"]
