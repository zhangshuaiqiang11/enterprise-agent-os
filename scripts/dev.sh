#!/usr/bin/env bash
# 一键启动本项目的基础设施和应用服务。
#   ./scripts/dev.sh          启动全部（已在运行的会跳过）
#   ./scripts/dev.sh status   查看状态
#   ./scripts/dev.sh stop     停止本项目应用服务（Docker 容器保留）
# 本地 API / Worker / Aegra / MCP 默认带热更新；前端 Vite 本身支持热更新。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

# 运行日志放到仓库外，避免生成物把项目目录撑大。
if [ -n "${AGENT_OS_DATA_DIR:-}" ]; then
  DATA_DIR="$AGENT_OS_DATA_DIR"
elif [ -n "$(sed -n 's/^AGENT_OS_DATA_DIR=//p' .env 2>/dev/null | tail -n 1 | tr -d "\"'\r")" ]; then
  DATA_DIR="$(sed -n 's/^AGENT_OS_DATA_DIR=//p' .env | tail -n 1 | tr -d "\"'\r")"
elif [ "$(uname -s)" = "Darwin" ]; then
  DATA_DIR="$HOME/Library/Application Support/enterprise-agent-os"
else
  DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/enterprise-agent-os"
fi
RUN_DIR="$DATA_DIR/run"
SERVICES="opensandbox worker aegra patent_agent mcp day04_07 admin_api preview_api admin_web"
TIMEOUT="${START_TIMEOUT:-90}"

env_value() {
  local value
  value="$(sed -n "s/^$1=//p" .env | tail -n 1 | tr -d "\"'\r")"
  echo "${value:-$2}"
}

url_port() {
  local value
  value="$(env_value "$1" "")"
  value="${value#*://}"
  value="${value%%/*}"
  case "$value" in
    *:[0-9]*) echo "${value##*:}" ;;
    *) echo "$2" ;;
  esac
}

[ -f .env ] || { echo "缺少 .env，无法启动" >&2; exit 1; }
[ -x .venv/bin/python ] || { echo "缺少 .venv，请先运行 uv sync" >&2; exit 1; }

ADMIN_PORT="${ADMIN_API_PORT:-$(env_value ADMIN_API_PORT 18000)}"
AEGRA_PORT="$(url_port AGENT_SERVER_URL 12026)"
PATENT_PORT="$(url_port PATENT_AGENT_URL 18101)"
MCP_PORT=18110
SANDBOX_PORT=18082
WEB_PORT="${ADMIN_WEB_PORT:-15173}"
PREVIEW_PORT="${CODING_PREVIEW_PORT:-$(env_value CODING_PREVIEW_PORT 18003)}"
export ADMIN_API_PORT="$ADMIN_PORT" ADMIN_WEB_PORT="$WEB_PORT"
export CODING_PREVIEW_PORT="$PREVIEW_PORT"

port_of() {
  case "$1" in
    opensandbox) echo "$SANDBOX_PORT" ;;
    aegra) echo "$AEGRA_PORT" ;;
    patent_agent) echo "$PATENT_PORT" ;;
    mcp) echo "$MCP_PORT" ;;
    day04_07) echo "18107" ;;
    admin_api) echo "$ADMIN_PORT" ;;
    preview_api) echo "$PREVIEW_PORT" ;;
    admin_web) echo "$WEB_PORT" ;;
    worker) echo "-" ;;
  esac
}

listening() {
  if [ "${AGENT_OS_OFFLINE:-0}" = "1" ]; then
    .venv/bin/python - "$1" <<'PY'
import socket, sys
with socket.socket() as s:
    s.settimeout(0.25)
    raise SystemExit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
    return $?
  fi
  lsof -nP -iTCP:"$1" -sTCP:LISTEN -t >/dev/null 2>&1
}

offline_pid_alive() {
  local file="$RUN_DIR/$1.pid" pid
  [ "${AGENT_OS_OFFLINE:-0}" = "1" ] && [ -f "$file" ] || return 1
  pid="$(cat "$file")"
  kill -0 "$pid" 2>/dev/null
}

managed_pid() {
  local file="$RUN_DIR/$1.pid" pid
  [ -f "$file" ] || return 1
  pid="$(cat "$file")"
  # 进程组组长且工作目录在本项目内，避免误认被复用的 PID。
  [ "$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')" = "$pid" ] || return 1
  case "$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')" in
    "$ROOT"|"$ROOT"/*) echo "$pid" ;;
    *) return 1 ;;
  esac
}

external_worker() {
  local pid
  if [ "${AGENT_OS_OFFLINE:-0}" = "1" ]; then
    .venv/bin/python - <<'PY'
from dotenv import load_dotenv
load_dotenv(".env", override=False)
from celery.app.utils import find_app
app = find_app("packages.queue.celery_app:celery_app")
raise SystemExit(0 if (app.control.inspect(timeout=1).ping() or {}) else 1)
PY
    return $?
  fi
  for pid in $(pgrep -f 'celery -A packages.queue.celery_app' || true); do
    if [ "$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')" = "$ROOT" ]; then
      return 0
    fi
  done
  return 1
}

is_up() {
  local port
  port="$(port_of "$1")"
  if [ "$port" = "-" ]; then
    managed_pid "$1" >/dev/null || external_worker
  else
    listening "$port"
  fi
}

launch() {
  local name="$1"
  shift
  if managed_pid "$name" >/dev/null || is_up "$name"; then
    echo "  跳过 ${name}（已在运行）"
    return
  fi
  echo "  启动 $name"
  # 独立会话，关掉终端后服务仍在，停止时也能整组结束。
  nohup .venv/bin/python -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' \
    "$@" >"$RUN_DIR/$name.log" 2>&1 </dev/null &
  echo $! >"$RUN_DIR/$name.pid"
}

py() {
  local name="$1"
  shift
  if [ "${AGENT_OS_OFFLINE:-0}" = "1" ]; then
    launch "$name" .venv/bin/python -c \
      'import os,sys; from dotenv import load_dotenv; load_dotenv(".env", override=False); os.environ["PATH"] = os.path.abspath(".venv/bin") + os.pathsep + os.environ["PATH"]; os.execvp(sys.argv[1], sys.argv[1:])' "$@"
  else
    launch "$name" uv run --no-sync --env-file .env "$@"
  fi
}

wait_for() {
  local name="$1" port waited=0
  port="$(port_of "$name")"
  while [ "$waited" -lt "$TIMEOUT" ]; do
    if [ "$port" = "-" ]; then
      if ! managed_pid "$name" >/dev/null && external_worker; then return 0; fi
      if managed_pid "$name" >/dev/null && grep -q ' ready\.' "$RUN_DIR/$name.log"; then return 0; fi
    elif listening "$port"; then
      return 0
    fi
    if [ "${AGENT_OS_OFFLINE:-0}" = "1" ]; then
      offline_pid_alive "$name" || break
    elif ! managed_pid "$name" >/dev/null; then
      break
    fi
    sleep 1
    waited=$((waited + 1))
  done
  echo "  失败 ${name}，请查看日志：$RUN_DIR/$name.log" >&2
  return 1
}

status() {
  local failed=0 name port state
  echo "Docker 基础设施："
  docker compose ps -a --format '  {{.Service}}  {{.Status}}  {{.Ports}}' || failed=1
  echo "应用服务："
  for name in $SERVICES; do
    port="$(port_of "$name")"
    if is_up "$name"; then state="运行中"; else state="未运行"; failed=1; fi
    printf '  %-13s %-6s %s\n' "$name" "$port" "$state"
  done
  return "$failed"
}

start() {
  local name failed=0
  mkdir -p "$RUN_DIR"
  chmod 700 "$RUN_DIR"
  # 首次切换时把旧 local_data 复制到仓库外；不删除原目录。
  if [ -d "$ROOT/local_data" ] && [ ! -f "$DATA_DIR/.relocated-from-repo" ]; then
    PYTHONPATH="$ROOT" "$ROOT/.venv/bin/python" "$ROOT/scripts/relocate_runtime_data.py" >/dev/null
  fi

  docker info >/dev/null 2>&1 || { echo "Docker 没有运行，请先打开 Docker Desktop" >&2; exit 1; }
  if [ "${AGENT_OS_OFFLINE:-0}" = "1" ]; then
    echo "离线模式：使用已启动的基础设施和本地文件存储"
    export OBJECT_STORE_BACKEND=filesystem
    SERVICES="worker aegra patent_agent mcp day04_07 admin_api admin_web"
    for port in 15432 16379 15433; do
      listening "$port" || { echo "离线依赖端口 $port 未启动" >&2; exit 1; }
    done
  else
    echo "启动 Docker 基础设施..."
    docker compose up -d --wait --wait-timeout 180
  fi

  if [ ! -x apps/admin_web/node_modules/.bin/vite ]; then
    [ "${AGENT_OS_OFFLINE:-0}" != "1" ] || { echo "离线模式缺少前端依赖" >&2; exit 1; }
    (cd apps/admin_web && npm ci)
  fi

  echo "启动应用服务..."
  # 本地开发默认热更新：改 apps/packages 后进程自动重载。
  if [ "${AGENT_OS_OFFLINE:-0}" != "1" ]; then
    py opensandbox watchfiles --filter all --target-type command \
      "python scripts/run_day05_sandbox.py" \
      opensandbox-day05-local.toml scripts/run_day05_sandbox.py
  fi
  py worker watchfiles --filter python --target-type command \
    --ignore-paths .venv,local_data,apps/admin_web \
    "celery -A packages.queue.celery_app:celery_app worker --loglevel=${CELERY_LOG_LEVEL:-INFO} --concurrency=${CELERY_CONCURRENCY:-1}" \
    packages apps
  py aegra aegra dev --host 127.0.0.1 --port "$AEGRA_PORT" \
    --config aegra.secure.json --env-file .env --no-db-check
  py patent_agent uvicorn apps.patent_agent.main:app --host 127.0.0.1 --port "$PATENT_PORT" \
    --reload --reload-dir apps --reload-dir packages
  py mcp uvicorn apps.ip_mcp_server.server:create_app --factory \
    --host 127.0.0.1 --port "$MCP_PORT" \
    --reload --reload-dir apps --reload-dir packages
  py day04_07 uvicorn scripts.labs.day04_07:api --host 127.0.0.1 --port 18107 \
    --reload --reload-dir scripts/labs
  py admin_api uvicorn apps.admin_api.main:app --host 127.0.0.1 --port "$ADMIN_PORT" \
    --reload --reload-dir apps --reload-dir packages
  py preview_api uvicorn apps.coding_preview.main:app --host 127.0.0.1 --port "$PREVIEW_PORT" \
    --reload --reload-dir apps --reload-dir packages
  launch admin_web sh -c 'cd apps/admin_web && exec ./node_modules/.bin/vite'

  sleep 1
  for name in $SERVICES; do
    wait_for "$name" || failed=1
  done

  status || failed=1
  echo "日志目录：$RUN_DIR"
  if [ "$failed" -eq 0 ]; then
    echo "管理后台：http://127.0.0.1:$WEB_PORT"
    echo "接口文档：http://127.0.0.1:$ADMIN_PORT/docs"
  fi
  return "$failed"
}

stop_pid() {
  local pid="$1" waited=0
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt 15 ]; do
    sleep 1
    waited=$((waited + 1))
  done
  kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
}

stop_project_port() {
  local port="$1" pid cwd
  [ "$port" = "-" ] && return
  for pid in $(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null || true); do
    cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')"
    case "$cwd" in
      "$ROOT"|"$ROOT"/*)
        echo "停止占用端口 ${port} 的本项目进程 $pid"
        stop_pid "$pid"
        ;;
    esac
  done
}

stop() {
  local name pid port
  for name in $SERVICES; do
    if pid="$(managed_pid "$name")"; then
      echo "停止 $name"
      stop_pid "$pid"
    fi
    port="$(port_of "$name")"
    stop_project_port "$port"
    rm -f "$RUN_DIR/$name.pid"
  done
  echo "本脚本启动的应用服务已停止。Docker 容器保持原样。"
}

case "${1:-start}" in
  start) start ;;
  status) status ;;
  stop) stop ;;
  *) echo "用法：$0 [start|status|stop]" >&2; exit 2 ;;
esac
