"""Bounded pacing/retry for evaluation traffic only. Never retry live writes.

The lab gateway has a shared 30 RPM allowance; leave headroom for interactive
traffic. This limiter is process-local, not a distributed quota guarantee.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import os
import threading
import time

_lock = threading.Lock()
_last_started = None


def _pace():
    global _last_started
    interval = float(os.getenv("EVAL_GATEWAY_MIN_INTERVAL_SECONDS", "2.5"))
    if not 0 <= interval <= 60:
        raise ValueError("EVAL_GATEWAY_MIN_INTERVAL_SECONDS must be between 0 and 60")
    with _lock:
        now = time.monotonic()
        if _last_started is not None:
            time.sleep(max(0, interval - (now - _last_started)))
        _last_started = time.monotonic()


def _retry_delay(value, attempt):
    if value:
        try:
            return max(0, float(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return 2 ** attempt


def post_eval(client, url, *, headers, payload):
    attempts = []
    for attempt in range(1, 4):
        _pace()
        response = client.post(url, headers=headers, json=payload)
        record = {"status": response.status_code}
        attempts.append(record)
        if response.status_code != 429 or attempt == 3:
            response.raise_for_status()
            return response, attempts
        delay = _retry_delay(response.headers.get("Retry-After"), attempt)
        # Fail visibly instead of ignoring the provider's instructed delay.
        if delay > 60:
            response.raise_for_status()
        record["retry_wait_seconds"] = delay
        time.sleep(delay)
    raise AssertionError("unreachable")
