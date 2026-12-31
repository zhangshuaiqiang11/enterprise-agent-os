"""Real Redis atomic quota exercise; dedicated disposable Redis on port 16488 only."""
import asyncio
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(os.getenv("DAY06_QUOTA_LIVE") != "YES", reason="disposable Redis fixture only")


@pytest.mark.asyncio
async def test_atomic_search_and_studio_model_quotas():
    from packages.tooling.quota import acquire_public_search, acquire_studio_model
    assert urlsplit(os.environ["REDIS_URL"]).port == 16488
    tenant, user = uuid4().hex, uuid4().hex
    public = await asyncio.gather(*(acquire_public_search(tenant, user) for _ in range(20)))
    assert sum(public) == 6
    model = await asyncio.gather(*(acquire_studio_model(tenant, user) for _ in range(24)))
    assert sum(model) == 12
    assert await acquire_public_search(tenant, uuid4().hex)
    assert await acquire_studio_model(tenant, uuid4().hex)
