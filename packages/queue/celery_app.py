import os
from urllib.parse import urlsplit, urlunsplit

from celery import Celery
from celery.signals import worker_init
from dotenv import load_dotenv

load_dotenv()
NAMESPACE = os.getenv("AUDIT_QUEUE_NAMESPACE", "main")
QUEUE_NAME = "sandbox" if NAMESPACE == "main" else f"sandbox.{NAMESPACE}"


def resolve_broker_url() -> str:
    """Use an explicit Celery URL or a separate Redis DB from the app cache."""
    configured = os.getenv("CELERY_BROKER_URL")
    if configured:
        parsed = urlsplit(configured)
        if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
            raise RuntimeError("CELERY_BROKER_URL must be a redis:// or rediss:// URL")
        return configured

    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        raise RuntimeError("Set CELERY_BROKER_URL or REDIS_URL before starting Celery")
    parsed = urlsplit(redis_url)
    if parsed.scheme not in {"redis", "rediss"} or not parsed.hostname:
        raise RuntimeError("REDIS_URL must be a redis:// or rediss:// URL")
    # Keep the same host and credentials while isolating queue keys from cache keys.
    return urlunsplit((parsed.scheme, parsed.netloc, "/5", parsed.query, parsed.fragment))


try:
    broker_url = resolve_broker_url()
except RuntimeError:
    # Allow unrelated API routes to start even when the broker is unconfigured.
    # The publisher validates the setting when a job is submitted.
    broker_url = None

celery_app = Celery(
    "enterprise-agent-os",
    broker=broker_url,
    include=["packages.queue.tasks"],
)
celery_app.conf.update(
    task_default_queue=QUEUE_NAME,
    task_serializer="json",
    accept_content=["json"],
    result_backend=None,
    task_ignore_result=True,
    task_track_started=False,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 600, "socket_connect_timeout": 3, "socket_timeout": 3},
    task_publish_retry=False,
    task_acks_late=False,
    broker_connection_retry_on_startup=True,
)


@worker_init.connect(weak=False)
def validate_worker_broker(sender, **_kwargs):
    if sender.app is not celery_app:
        return
    try:
        celery_app.conf.broker_url = resolve_broker_url()
    except RuntimeError as exc:
        raise SystemExit(f"Celery Worker configuration error: {exc}") from exc
