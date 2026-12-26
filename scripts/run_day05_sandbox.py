"""启动 Day 05 任务使用的、需认证的本地 OpenSandbox 实例。"""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
api_key = os.getenv("OPEN_SANDBOX_API_KEY")
if not api_key:
    raise SystemExit("OPEN_SANDBOX_API_KEY is missing from the environment or .env")

env = os.environ.copy()
env["OPENSANDBOX_SERVER_API_KEY"] = api_key
# 服务端会把请求代理到本机 Docker 发布的端口。系统
# HTTP 代理不得拦截这些本地连接。
no_proxy_entries = [
    item.strip()
    for value in (env.get("NO_PROXY", ""), env.get("no_proxy", ""))
    for item in value.split(",")
    if item.strip()
]
local_no_proxy = ",".join(dict.fromkeys([*no_proxy_entries, "127.0.0.1", "localhost", "::1"]))
env["NO_PROXY"] = local_no_proxy
env["no_proxy"] = local_no_proxy
os.execvpe(
    "uvx",
    ["uvx", "--from", "opensandbox-server==1.3.1", "opensandbox-server", "--config", str(ROOT / "opensandbox-day05-local.toml")],
    env,
)
