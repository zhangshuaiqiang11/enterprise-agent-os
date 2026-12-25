from typing import Any

from packages.queue.celery_app import celery_app, resolve_broker_url

TASK_NAME = "day05.sandbox.audit"
QUEUE_NAME = "sandbox"


def publish_sandbox_audit(run_id: str, *, task_id: str | None = None, celery: Any = None) -> Any:
    """Publish only the durable StudioRun identifier, never file bytes or credentials."""
    app = celery or celery_app
    if celery is None:
        app.conf.broker_url = resolve_broker_url()
    return app.send_task(
        TASK_NAME,
        args=[run_id],
        task_id=task_id or run_id,
        queue=QUEUE_NAME,
    )
