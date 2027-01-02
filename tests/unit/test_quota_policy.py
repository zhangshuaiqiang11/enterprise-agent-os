"""配额分层解析：用户覆盖优先，缺省回退到内置默认值。"""

from types import SimpleNamespace

from packages.tooling.quota_policy import (
    DEFAULT_STUDIO_USER_DAILY,
    resolve_search_limits,
    resolve_studio_limits,
)


def row(**kwargs):
    defaults = dict(
        scope="global", tenant_id=None, user_id=None,
        studio_minute=None, studio_daily=None, search_minute=None,
        gateway_rpm=None, gateway_daily_micro_usd=None, request_tokens=None,
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def test_user_daily_override_beats_default():
    rows = [
        row(scope="global", studio_minute=24, studio_daily=600, search_minute=60),
        row(scope="user", tenant_id="shenzhen", user_id="user-002", studio_daily=500),
    ]
    limits = resolve_studio_limits(rows, "shenzhen", "user-002")
    assert limits.user_daily == 500
    assert limits.tenant_daily == 360
    assert resolve_studio_limits(rows, "shenzhen", "user-001").user_daily == DEFAULT_STUDIO_USER_DAILY


def test_search_user_override():
    rows = [row(scope="user", tenant_id="shenzhen", user_id="user-002", search_minute=20)]
    assert resolve_search_limits(rows, "shenzhen", "user-002").user_minute == 20
    assert resolve_search_limits(rows, "shenzhen", "user-001").user_minute == 6
