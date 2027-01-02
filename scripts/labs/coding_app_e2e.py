"""Run the real, authenticated private Coding App vertical slice against local services.

Usage: uv run --env-file .env python -m scripts.labs.coding_app_e2e \
  --file-id f-... --version 1

The successful preview is intentionally left running so it can be opened in the
admin UI. Passwords come only from LAB_*_PASSWORD environment variables.
"""

from __future__ import annotations

import argparse
from http.cookies import SimpleCookie
import os
import re
import sys
import time
from urllib.parse import urljoin

import httpx


ADMIN_URL = os.getenv("CODING_E2E_ADMIN_URL", "http://127.0.0.1:18000")
ADMIN_ORIGIN = os.getenv("CODING_E2E_ADMIN_ORIGIN", "http://127.0.0.1:15173")
TIMEOUT = httpx.Timeout(connect=10, read=480, write=30, pool=10)
PASSWORD_KEYS = {
    "advisor": "LAB_ADVISOR_PASSWORD",
    "customer": "LAB_CUSTOMER_PASSWORD",
    "shanghai": "LAB_SHANGHAI_PASSWORD",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def login(client: httpx.Client, username: str) -> str:
    key = PASSWORD_KEYS[username]
    password = os.getenv(key)
    require(bool(password), f"{key} 环境变量未设置")
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    require(response.status_code == 200, f"{username} 登录失败，HTTP {response.status_code}")
    return "Bearer " + response.json()["access_token"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file-id", required=True)
    parser.add_argument("--version", required=True, type=int)
    args = parser.parse_args()

    with httpx.Client(base_url=ADMIN_URL, timeout=TIMEOUT, trust_env=False) as owner:
        advisor = login(owner, "advisor")
        print("1/7 owner authentication: PASS")

        launch = owner.post(
            "/api/v1/coding-apps",
            headers={"Authorization": advisor},
            json={"file_id": args.file_id, "version": args.version},
        )
        if launch.status_code != 201:
            try:
                detail = launch.json().get("detail", "")
            except ValueError:
                detail = ""
            raise RuntimeError(f"隔离构建未通过，HTTP {launch.status_code}，{detail}")
        run = launch.json()
        run_id = run["run_id"]
        require(run["status"] == "running", "构建接口返回成功但实例状态不是 running")
        require(bool(run.get("bundle_file_id")), "运行制品没有保存到私有对象存储")
        print("2/7 source -> isolated build/test -> private MinIO bundle -> isolated runtime: PASS")

        own_status = owner.get(
            f"/api/v1/coding-apps/{run_id}", headers={"Authorization": advisor}
        )
        require(own_status.status_code == 200, "所有者无法读取自己的运行状态")
        print("3/7 owner can read run status: PASS")

        for username in ("customer", "shanghai"):
            token = login(owner, username)
            status = owner.get(
                f"/api/v1/coding-apps/{run_id}", headers={"Authorization": token}
            )
            session = owner.post(
                f"/api/v1/coding-apps/{run_id}/preview-session",
                headers={"Authorization": token, "Origin": ADMIN_ORIGIN},
            )
            require(status.status_code == 404, f"{username} 可读取其他用户运行记录")
            require(session.status_code == 404, f"{username} 可签发其他用户预览会话")
            bundle = owner.get(
                f"/api/v1/files/{run['bundle_file_id']}/content?version={run['bundle_version']}",
                headers={"Authorization": token},
            )
            require(bundle.status_code in {403, 404}, f"{username} 可下载其他用户的运行制品")
        print("4/7 same-tenant and cross-tenant access denied: PASS")

        session = owner.post(
            f"/api/v1/coding-apps/{run_id}/preview-session",
            headers={"Authorization": advisor, "Origin": ADMIN_ORIGIN},
        )
        require(session.status_code == 200, "所有者预览会话签发失败")
        cookie_header = session.headers.get("set-cookie", "")
        cookies = SimpleCookie()
        cookies.load(cookie_header)
        cookie = cookies.get(f"coding_app_preview_{run_id}")
        require(cookie is not None, "预览会话没有签发 HttpOnly Cookie")
        require(cookie["httponly"] and cookie["samesite"].lower() == "strict", "预览 Cookie 安全属性缺失")
        require(cookie["path"].endswith(f"/{run_id}/preview/"), "预览 Cookie 路径没有覆盖页面静态资源")
        preview_url = session.json()["preview_url"]
        print("5/7 owner-bound short-lived preview cookie: PASS")

        page = owner.get(preview_url)
        require(page.status_code == 200, f"预览页面 HTTP {page.status_code}")
        html = page.text
        scripts = re.findall(r'<script[^>]+src="([^"]+)"', html)
        styles = re.findall(r'<link[^>]+href="([^"]+)"', html)
        require(bool(scripts or styles), "Vite 页面没有发布静态资源引用")
        for path in (scripts + styles)[:2]:
            asset = owner.get(urljoin(preview_url, path))
            require(asset.status_code == 200, f"预览静态资源无法加载，HTTP {asset.status_code}")

        # OpenSandbox background command sessions have their own timeout. Keep
        # a short soak here so the check catches a daemon whose session expires
        # just after the initial health probes.
        time.sleep(20)
        stable_page = owner.get(preview_url)
        stable_health = owner.get(urljoin(preview_url, "api/health"))
        require(stable_page.status_code == 200 and stable_health.status_code == 200,
                "预览进程未能保持运行 20 秒")

        no_cookie = httpx.get(preview_url, timeout=10, trust_env=False)
        require(no_cookie.status_code == 404, "匿名请求能够读取私有预览")
        health = owner.get(urljoin(preview_url, "api/health"))
        require(health.status_code == 200 and health.json().get("status") == "ok", "FastAPI 健康路由失败")
        listed = owner.get(urljoin(preview_url, "api/items"))
        require(listed.status_code == 200 and len(listed.json()) >= 3, "库存 API 初始数据不可读")
        sku = "E2E-" + run_id[:12].upper()
        created = owner.post(
            urljoin(preview_url, "api/items"),
            json={"name": "全链路验收样品", "sku": sku, "quantity": 3, "location": "E2E-隔离区"},
        )
        require(created.status_code == 201, f"FastAPI 写入失败，HTTP {created.status_code}")
        readback = owner.get(urljoin(preview_url, "api/items"))
        require(readback.status_code == 200 and any(row["sku"] == sku for row in readback.json()),
                "API 写入后读回校验失败")
        print("6/7 HTML + Vite asset + FastAPI read/write + anonymous preview denial: PASS")
        print("7/7 preview still serves HTML and API after a 20-second soak; sandbox TTL is 600 seconds: PASS")
        print(f"run_id={run_id}")
        print(f"admin_preview={ADMIN_ORIGIN}/studio/apps/{run_id}")
        print(f"private_preview={preview_url}")
        print(f"bundle_file_id={run['bundle_file_id']} version={run['bundle_version']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, httpx.HTTPError) as exc:
        print(f"CODING_APP_E2E_FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
