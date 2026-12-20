import os

import httpx
from dotenv import load_dotenv

load_dotenv()


class NacosConfigClient:

    def __init__(self):
        self.base_url = os.environ["NACOS_BASE_URL"]
        self.namespace = os.getenv("NACOS_NAMESPACE", "public")
        self.group = os.getenv("NACOS_GROUP", "AGENT_PLATFORM")

        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=5.0,
            trust_env=False,
        )

    def login(self) -> str:
        response = self.client.post(
            "/nacos/v3/auth/user/login",
            data={
                "username": os.environ["NACOS_USERNAME"],
                "password": os.environ["NACOS_PASSWORD"],
            },
        )

        response.raise_for_status()

        return response.json()["accessToken"]

    def get_config(self, data_id: str) -> dict:

        token = self.login()

        response = self.client.get(
            "/nacos/v3/client/cs/config",
            headers={
                "accessToken": token,
            },
            params={
                "namespaceId": self.namespace,
                "groupName": self.group,
                "dataId": data_id,
            },
        )

        response.raise_for_status()

        result = response.json()

        if result.get("code") != 0:
            raise RuntimeError("Nacos configuration query failed")

        data = result["data"]

        if data.get("content") is None:
            raise RuntimeError("Configuration content is missing")

        return {
            "content": data["content"],
            "md5": data["md5"],
        }

    def close(self):
        self.client.close()
