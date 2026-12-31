#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

exec uv run --env-file .env watchfiles --filter python --target-type command \
  --ignore-paths .venv,local_data,apps/admin_web \
  "celery -A packages.queue.celery_app:celery_app worker --loglevel=${CELERY_LOG_LEVEL:-INFO} --concurrency=${CELERY_CONCURRENCY:-1}" \
  packages apps
