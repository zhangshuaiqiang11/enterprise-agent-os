"""Local course smoke test. Save status/latency only. No grants or role changes."""
import argparse
import json
import math
import os
from pathlib import Path
import time
from uuid import uuid4

from dotenv import load_dotenv
import httpx

QUESTIONS = (
    "我能查看的已发布报价有多少条", "已发布报价总金额", "已发布报价平均金额",
    "超过1000元的报价有多少条", "金额最高的前5条报价", "我的文件按类型统计", "我的文件有多少个",
)
REJECT = ("去年报价总金额", "报价成本明细", "金额最高的前51条报价", "报价多少")


def main(register=False):
    load_dotenv()
    base = f"http://127.0.0.1:{int(os.getenv('ADMIN_API_PORT', '18000'))}/api/v1/"
    with httpx.Client(base_url=base, trust_env=False, timeout=10) as c:
        login = c.post("auth/login", json={"username": "shanghai",
                                         "password": os.environ["LAB_SHANGHAI_PASSWORD"]})
        c.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["access_token"]
        sources = c.get("data-sources").raise_for_status().json()["items"]
        source = next((s for s in sources if s["connection_ref"] == "platform"), None)
        if source is None and register:
            source = c.post("data-sources", json={"name": "企业业务库", "kind": "postgresql",
                                                   "connection_ref": "platform"}).raise_for_status().json()
        if not source:
            raise SystemExit("请先登记 platform 数据源")
        path = "data-sources/" + source["id"]
        if source["status"] != "ready":
            if not register or not source["can_manage"]:
                raise SystemExit("需要管理员先发现结构")
            c.post(path + "/test").raise_for_status()
            c.post(path + "/discover").raise_for_status()
        times = []
        traces = set()
        for q in QUESTIONS * 3:
            start = time.perf_counter()
            result = c.post(path + "/ask-sql", json={"question": q}).raise_for_status().json()
            times.append(round(1000 * (time.perf_counter() - start), 2))
            traces.add(result["trace_id"])
            assert len(result["rows"]) <= 50 and "cost_cents" not in result["sql"]
        assert len(traces) == len(times)
        for q in REJECT:
            response = c.post(path + "/ask-sql", json={"question": q})
            assert response.status_code == 422 and "审计 ID" in response.json()["detail"]
        times.sort()
        report = {"scope": "local_http_smoke", "success": len(times), "expected_422": len(REJECT),
                  "p50_ms": times[len(times) // 2], "p95_ms": times[math.ceil(.95 * len(times)) - 1]}
        out = Path("local_data/experiments") / f"day05-09-{uuid4().hex}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2))
        print(report, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", action="store_true", help="为当前上海实验账号登记并发现 platform")
    main(parser.parse_args().register)
