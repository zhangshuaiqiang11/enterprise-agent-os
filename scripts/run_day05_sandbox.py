"""Start the authenticated local OpenSandbox instance for Day 05 jobs."""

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
# The server proxies requests to local Docker-published endpoints. The system
# HTTP proxy must not intercept these local connections.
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
