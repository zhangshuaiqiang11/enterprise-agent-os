import asyncio

from dataclasses import asdict
from time import perf_counter

from packages.governance.spec_cache import (
    ConfigRejected,
    SpecCache,
    TemporaryConfigError,
)


class FakeClock:

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds: float):
        self.now += seconds


class FakeNacos:

    def __init__(self):

        self.calls = 0
        self.value = "v1"
        self.mode = "normal"

    async def load(self):

        self.calls += 1

        await asyncio.sleep(0.03)

        if self.mode == "offline":
            raise TemporaryConfigError("Nacos unavailable")

        if self.mode == "invalid":
            raise ConfigRejected("Invalid configuration")

        return self.value


async def main():

    key = "public:review-en:1.0.0"

    clock = FakeClock()

    nacos = FakeNacos()

    cache = SpecCache[str](
        ttl_seconds=10,
        max_stale_seconds=30,
        retry_seconds=2,
        clock=clock,
    )

    print("\n=== 1. Cold start ===")

    result = await cache.get(
        key,
        nacos.load,
    )

    assert result.value == "v1"
    assert result.source == "remote"

    print("Source:", result.source)
    print("Remote calls:", nacos.calls)

    print("\n=== 2. Cache hit ===")

    start = perf_counter()

    for _ in range(1000):

        result = await cache.get(
            key,
            nacos.load,
        )

    elapsed = perf_counter() - start

    assert nacos.calls == 1

    print("1000 cache hits")
    print("Remote calls:", nacos.calls)
    print("Elapsed ms:", round(elapsed * 1000, 3))

    print("\n=== 3. Hot update ===")

    nacos.value = "v2"

    before = await cache.get(
        key,
        nacos.load,
    )

    assert before.value == "v1"

    clock.advance(11)

    after = await cache.get(
        key,
        nacos.load,
    )

    assert after.value == "v2"

    print("Before refresh:", before.value)
    print("After refresh:", after.value)

    print("\n=== 4. Singleflight ===")

    await cache.invalidate(key)

    previous_calls = nacos.calls

    results = await asyncio.gather(*[cache.get(key, nacos.load) for _ in range(100)])

    remote_calls = nacos.calls - previous_calls

    assert remote_calls == 1

    assert all(item.value == "v2" for item in results)

    print("Concurrent requests:", len(results))
    print("Remote calls:", remote_calls)

    print("\n=== 5. LKG fallback ===")

    clock.advance(11)

    nacos.mode = "offline"

    result = await cache.get(
        key,
        nacos.load,
    )

    assert result.source == "lkg"

    print("Source:", result.source)
    print("Value:", result.value)
    print("Age:", result.age_seconds)

    print("\n=== 6. Failure cooldown ===")

    previous_calls = nacos.calls

    results = await asyncio.gather(*[cache.get(key, nacos.load) for _ in range(100)])

    assert nacos.calls == previous_calls

    print("Concurrent requests:", len(results))
    print("Additional remote calls:", 0)

    print("\n=== 7. Expired LKG ===")

    clock.advance(31)

    try:

        await cache.get(key, nacos.load)

    except TemporaryConfigError:

        print("PASS | Expired LKG rejected")

    else:

        raise AssertionError("Expired LKG must not be used")

    print("\n=== 8. Configuration recovery ===")

    clock.advance(3)

    nacos.mode = "normal"
    nacos.value = "v3"

    result = await cache.get(
        key,
        nacos.load,
    )

    assert result.value == "v3"

    print("Recovered:", result.value)

    print("\n=== 9. Invalid configuration ===")

    clock.advance(11)

    nacos.mode = "invalid"

    try:

        await cache.get(key, nacos.load)

    except ConfigRejected:

        print("PASS | Invalid configuration rejected")

    else:

        raise AssertionError("Invalid configuration must be rejected")

    print("\n=== 10. Fail closed ===")

    strict_cache = SpecCache[str](
        ttl_seconds=10,
        max_stale_seconds=0,
        clock=clock,
    )

    nacos.mode = "normal"

    await strict_cache.get(
        key,
        nacos.load,
    )

    clock.advance(11)

    nacos.mode = "offline"

    try:

        await strict_cache.get(
            key,
            nacos.load,
        )

    except TemporaryConfigError:

        print("PASS | Sensitive task blocked")

    else:

        raise AssertionError("Sensitive task must fail closed")

    print("\n=== Cache statistics ===")

    print(asdict(cache.stats))

    print("\nAll cache tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
