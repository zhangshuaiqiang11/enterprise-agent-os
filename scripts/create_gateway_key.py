"""Create the local workbench key in LiteLLM and save it directly to Keychain."""

import os
import sys

import httpx
from dotenv import load_dotenv

from packages.security.workbench_gateway import add_keychain, local_service, read_keychain


def main():
    load_dotenv()
    base = os.getenv("AGENT_LLM_BASE_URL", "").rstrip("/")
    master = os.getenv("LITELLM_MASTER_KEY", "")
    service = local_service(base)
    if sys.platform != "darwin" or service is None or not master:
        raise SystemExit("Requires macOS, a loopback LiteLLM gateway, and configured administrator credentials.")

    try:
        existing = read_keychain(service)
    except OSError as exc:
        raise SystemExit(str(exc)) from None
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=15) as client:
        if existing:
            response = client.get(base + "/models", headers={"Authorization": "Bearer " + existing})
            if response.is_success:
                print("The existing workbench Keychain credential is accepted by LiteLLM.")
                return
            raise SystemExit(f"The existing workbench credential returned HTTP {response.status_code}. It was preserved.")
        result = client.post(base.removesuffix("/v1") + "/key/generate", headers={"Authorization": "Bearer " + master}, json={
            "key_alias": "enterprise-agent-os-workbench",
            "models": ["agent-fast"],
            "allowed_routes": ["/v1/models", "/models", "/v1/chat/completions", "/chat/completions"],
            "rpm_limit": 12,
            "tpm_limit": 20000,
            "max_parallel_requests": 2,
            "max_budget": 0.25,
            "budget_duration": "1d",
            "duration": "90d",
        })
        if not result.is_success:
            raise SystemExit(f"LiteLLM key creation returned HTTP {result.status_code}.")
        key = result.json().get("key")
        if not isinstance(key, str) or not key or key == master:
            raise SystemExit("LiteLLM did not return a virtual key.")
        try:
            add_keychain(service, key)
        except OSError as exc:
            raise SystemExit(str(exc)) from None
        print("Created the restricted workbench key and saved it to the macOS Keychain.")


if __name__ == "__main__":
    main()
