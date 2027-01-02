"""Serve user-generated previews from an origin isolated from the admin UI."""

from fastapi import FastAPI

from apps.admin_api.routers.coding_apps import preview_router
from packages.middlewares.request_context import register_request_middleware

app = FastAPI(title="Coding App Preview", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(preview_router)
register_request_middleware(app)
