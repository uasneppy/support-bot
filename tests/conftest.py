from collections.abc import AsyncIterator

import pytest
from fakeredis import FakeAsyncRedis

from app.storage import CommandStorage


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis()
    await client.flushall()
    yield client
    await client.aclose()


@pytest.fixture
def commands(redis: FakeAsyncRedis) -> CommandStorage:
    return CommandStorage(redis)
