import os

import httpx
from dotenv import load_dotenv, set_key

load_dotenv()

if os.getenv("AGENT_LLM_API_KEY"):
    print("Agent virtual key already exists.")
    raise SystemExit(0)

response = httpx.post(
    "http://127.0.0.1:14000/key/generate",
    headers={"Authorization": (f"Bearer {os.environ['LITELLM_MASTER_KEY']}")},
    json={
        "key_alias": "customer-service-agent",
        "models": ["agent-fast"],
        "rpm_limit": 30,
        "tpm_limit": 30000,
        "max_parallel_requests": 3,
        "max_budget": 1.0,
        "budget_duration": "30d",
    },
    timeout=30,
)

response.raise_for_status()

virtual_key = response.json()["key"]

set_key(
    ".env",
    "AGENT_LLM_API_KEY",
    virtual_key,
)

print("Virtual key created successfully.")
