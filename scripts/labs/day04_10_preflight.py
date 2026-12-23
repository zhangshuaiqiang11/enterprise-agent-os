from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import os
import re
import socket
import sys

from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]

sys.path.insert(0, str(ROOT))


def section(title):
    print("\n" + "=" * 65)
    print(title)
    print("=" * 65)


def show_location(obj):

    try:
        filename = inspect.getsourcefile(obj)
        _, line = inspect.getsourcelines(obj)

        print(f"    source: {filename}:{line}")

    except (OSError, TypeError):
        pass


def show_signature(obj):

    try:
        print("    signature:", inspect.signature(obj))
    except (ValueError, TypeError):
        print("    signature: unavailable")


def inspect_symbol(module_name, symbol_name):

    print(f"\n[{module_name}.{symbol_name}]")

    try:
        module = importlib.import_module(module_name)

        obj = getattr(module, symbol_name)

        print("    IMPORT PASS")
        print("    type:", type(obj).__name__)

        show_signature(obj)
        show_location(obj)

        if inspect.isclass(obj):

            for method_name in (
                "__init__",
                "run",
                "execute",
                "invoke",
                "ainvoke",
                "astream",
                "build",
                "compile",
            ):

                method = getattr(obj, method_name, None)

                if callable(method):

                    print(f"    method: {method_name}")

                    show_signature(method)
                    show_location(method)

    except Exception as exc:

        print(
            "    IMPORT FAILED:",
            type(exc).__name__,
            str(exc)[:300],
        )


def inspect_versions():

    section("01. Python 与依赖版本")

    print("Python:", sys.version.split()[0])

    for package in (
        "langgraph",
        "langchain-core",
        "fastapi",
        "pydantic",
        "aegra-api",
        "mcp",
        "pytest",
        "asyncpg",
    ):

        try:

            print(
                f"{package:<24}",
                importlib.metadata.version(package),
            )

        except importlib.metadata.PackageNotFoundError:

            print(f"{package:<24} NOT INSTALLED")


def inspect_modules():

    section("02. 核心模块与函数签名")

    targets = [
        (
            "packages.orchestration.planner",
            ("Plan", "Subagent", "execute"),
        ),
        (
            "packages.memory.runtime",
            ("MemoryRuntime", "RuntimeIdentity"),
        ),
        (
            "packages.memory.governance",
            ("MemoryGovernance",),
        ),
    ]

    for module_name, symbols in targets:

        for symbol in symbols:

            inspect_symbol(
                module_name,
                symbol,
            )


def inspect_admin_app():

    section("03. Admin API 路由检查")

    try:

        module = importlib.import_module("apps.admin_api.main")

        app = module.app

        print("Admin API import PASS")

        print("\n直接注册的路由：")

        for route in app.routes:

            path = getattr(route, "path", None)

            if path is None:

                print(
                    "SKIP lazy router:",
                    type(route).__name__,
                )

                continue

            methods = getattr(
                route,
                "methods",
                set(),
            )

            print(
                ",".join(sorted(methods)),
                path,
            )

        print("\nOpenAPI 路由：")

        schema = app.openapi()

        for path, methods in schema.get(
            "paths",
            {},
        ).items():

            print(
                ",".join(methods.keys()),
                path,
            )

    except Exception as exc:

        print(
            "Admin API inspection FAILED:",
            type(exc).__name__,
            str(exc)[:500],
        )


def inspect_local_openapi():

    section("04. 本地运行 API 检查")

    url = "http://127.0.0.1:18000/openapi.json"

    try:

        with urlopen(url, timeout=3) as response:

            import json

            schema = json.loads(response.read())

        print("HTTP OpenAPI PASS")

        keywords = (
            "trace",
            "span",
            "event",
            "graph",
            "chat",
            "memory",
            "studio",
            "agent",
            "planner",
            "task",
            "approval",
        )

        for path, methods in schema.get(
            "paths",
            {},
        ).items():

            if any(word in path.lower() for word in keywords):

                print(
                    ",".join(methods.keys()),
                    path,
                )

    except Exception as exc:

        print(
            "HTTP OpenAPI unavailable:",
            type(exc).__name__,
            str(exc)[:200],
        )


def inspect_environment():

    section("05. 环境地址检查")

    for key in (
        "DATABASE_URL",
        "REDIS_URL",
        "MCP_RESOURCE_URL",
        "MCP_ISSUER_URL",
    ):

        value = os.getenv(key)

        if not value:

            print(key, "NOT SET")
            continue

        parsed = urlsplit(value)

        print(
            key,
            {
                "scheme": parsed.scheme,
                "host": parsed.hostname,
                "port": parsed.port,
                "path": parsed.path,
            },
        )


def inspect_ports():

    section("06. 本地服务端口检查")

    ports = {
        "Admin API": 18000,
        "Aegra Runtime": 12026,
        "MCP Server": 18110,
        "Patent Agent": 18101,
        "PostgreSQL": 15432,
        "Runtime PostgreSQL": 15433,
        "Redis": 16379,
        "LiteLLM": 14000,
        "MinIO": 19000,
        "Vue Admin": 15173,
    }

    for name, port in ports.items():

        try:

            with socket.create_connection(
                ("127.0.0.1", port),
                timeout=0.5,
            ):

                print(f"PASS {name:<24} {port}")

        except OSError:

            print(f"DOWN {name:<23} {port}")


def scan_sources():

    section("07. 现有核心实现位置")

    pattern = re.compile(
        r"Trace|Span|Event|observability|"
        r"handoff|interrupt|checkpoint|"
        r"Subagent|fan.out|fan.in|"
        r"MemoryRuntime|MemoryGovernance|"
        r"outbox|resume|cancel",
        re.IGNORECASE,
    )

    roots = [
        ROOT / "packages",
        ROOT / "apps",
        ROOT / "tests",
    ]

    count = 0

    for base in roots:

        if not base.exists():
            continue

        for file in base.rglob("*.py"):

            if any(
                part
                in (
                    ".venv",
                    ".git",
                    "__pycache__",
                )
                for part in file.parts
            ):
                continue

            try:

                lines = file.read_text(
                    encoding="utf-8",
                    errors="ignore",
                ).splitlines()

            except OSError:
                continue

            for line_number, line in enumerate(
                lines,
                start=1,
            ):

                if pattern.search(line):

                    print(
                        f"{file.relative_to(ROOT)}:"
                        f"{line_number}: "
                        f"{line.strip()[:150]}"
                    )

                    count += 1

                    if count >= 100:
                        print("MATCH LIMIT REACHED")
                        return

    print("Total matches:", count)


def inspect_tests():

    section("08. 自动化测试文件")

    test_root = ROOT / "tests"

    if not test_root.exists():

        print("tests directory NOT FOUND")
        return

    keywords = (
        "agent",
        "memory",
        "planner",
        "workflow",
        "observ",
        "handoff",
        "concurrency",
        "fault",
        "day04",
    )

    for file in sorted(test_root.rglob("test_*.py")):

        if any(word in file.name.lower() for word in keywords):

            print(file.relative_to(ROOT))


def main():

    print("Enterprise Agent OS")
    print("Day04 / 10 Preflight")
    print("MODE: READ ONLY")
    print("ROOT:", ROOT)

    inspect_versions()

    inspect_modules()

    inspect_admin_app()

    inspect_local_openapi()

    inspect_environment()

    inspect_ports()

    scan_sources()

    inspect_tests()

    section("PREFLIGHT FINISHED")

    print("No project files were modified.")


if __name__ == "__main__":

    main()
