import asyncio
import time

from collections import OrderedDict
from dataclasses import dataclass
from typing import Awaitable, Callable, Generic, TypeVar

T = TypeVar("T")


class TemporaryConfigError(RuntimeError):
    """配置源暂时不可用。"""


class ConfigRejected(RuntimeError):
    """配置被拒绝或不满足运行要求。"""


@dataclass(frozen=True)
class CacheEntry(Generic[T]):

    value: T
    loaded_at: float


@dataclass(frozen=True)
class CacheResult(Generic[T]):

    value: T
    source: str
    age_seconds: float


@dataclass
class CacheStats:

    hits: int = 0
    loads: int = 0
    fallbacks: int = 0
    failures: int = 0


class SpecCache(Generic[T]):

    def __init__(
        self,
        *,
        ttl_seconds: float = 30,
        max_stale_seconds: float = 0,
        retry_seconds: float = 2,
        max_entries: int = 500,
        clock: Callable[[], float] = time.monotonic,
    ):

        if ttl_seconds <= 0:
            raise ValueError("TTL must be positive")

        if max_stale_seconds < 0:
            raise ValueError("Invalid max stale time")

        if retry_seconds < 0:
            raise ValueError("Invalid retry time")

        if max_entries <= 0:
            raise ValueError("Invalid cache capacity")

        self.ttl = ttl_seconds

        self.max_stale = max_stale_seconds

        self.retry_seconds = retry_seconds

        self.max_entries = max_entries

        self.clock = clock

        self.entries: OrderedDict[
            str,
            CacheEntry[T],
        ] = OrderedDict()

        self.retry_after: OrderedDict[
            str,
            float,
        ] = OrderedDict()

        self.locks = [asyncio.Lock() for _ in range(64)]

        self.stats = CacheStats()

    def _read_fresh(
        self,
        key: str,
    ) -> CacheResult[T] | None:

        entry = self.entries.get(key)

        if entry is None:
            return None

        age = self.clock() - entry.loaded_at

        if age >= self.ttl:
            return None

        self.entries.move_to_end(key)

        self.stats.hits += 1

        return CacheResult(
            value=entry.value,
            source="cache",
            age_seconds=age,
        )

    def _fallback(
        self,
        key: str,
    ) -> CacheResult[T] | None:

        if self.max_stale <= 0:
            return None

        entry = self.entries.get(key)

        if entry is None:
            return None

        age = self.clock() - entry.loaded_at

        if age >= self.ttl + self.max_stale:

            self.entries.pop(key, None)

            return None

        self.stats.fallbacks += 1

        return CacheResult(
            value=entry.value,
            source="lkg",
            age_seconds=age,
        )

    async def get(
        self,
        key: str,
        loader: Callable[[], Awaitable[T]],
    ) -> CacheResult[T]:

        fresh = self._read_fresh(key)

        if fresh is not None:
            return fresh

        lock = self.locks[hash(key) % len(self.locks)]

        async with lock:

            fresh = self._read_fresh(key)

            if fresh is not None:
                return fresh

            if self.clock() < self.retry_after.get(
                key,
                0,
            ):

                fallback = self._fallback(key)

                if fallback is not None:
                    return fallback

                raise TemporaryConfigError("Configuration refresh cooling down")

            try:

                self.stats.loads += 1

                value = await loader()

            except TemporaryConfigError:

                self.stats.failures += 1

                self.retry_after[key] = self.clock() + self.retry_seconds

                self.retry_after.move_to_end(key)

                while len(self.retry_after) > self.max_entries:
                    self.retry_after.popitem(last=False)

                fallback = self._fallback(key)

                if fallback is not None:
                    return fallback

                raise

            except Exception:

                self.stats.failures += 1

                self.entries.pop(key, None)

                self.retry_after.pop(key, None)

                raise

            self.entries[key] = CacheEntry(
                value=value,
                loaded_at=self.clock(),
            )

            self.entries.move_to_end(key)

            self.retry_after.pop(key, None)

            while len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)

            return CacheResult(
                value=value,
                source="remote",
                age_seconds=0,
            )

    async def invalidate(
        self,
        key: str,
    ) -> None:

        lock = self.locks[hash(key) % len(self.locks)]

        async with lock:

            self.entries.pop(key, None)

            self.retry_after.pop(key, None)
