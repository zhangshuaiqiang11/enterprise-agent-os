import time
import logging

from uuid import uuid4

from fastapi import FastAPI, Request

logger = logging.getLogger("uvicorn.error")


def register_request_middleware(app: FastAPI):

    @app.middleware("http")
    async def request_context(request: Request, call_next):

        # 生成唯一请求ID
        request_id = str(uuid4())

        request.state.request_id = request_id

        request.state.principal = None

        start = time.perf_counter()

        status_code = 500

        try:

            response = await call_next(request)

            status_code = response.status_code

            elapsed = (time.perf_counter() - start) * 1000

            response.headers["X-Request-ID"] = request_id

            response.headers["X-Process-Time-Ms"] = f"{elapsed:.2f}"

            return response

        finally:

            principal = request.state.principal

            user_id = principal.user_id if principal else "anonymous"

            elapsed = (time.perf_counter() - start) * 1000

            logger.info(
                "request_id=%s method=%s "
                "path=%s user_id=%s "
                "status=%s latency_ms=%.2f",
                request_id,
                request.method,
                request.url.path,
                user_id,
                status_code,
                elapsed,
            )
