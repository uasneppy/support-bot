from collections.abc import AsyncIterator

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from fakeredis import FakeAsyncRedis

from app.__main__ import create_dispatcher
from app.config import BotConfig, Config, RedisConfig
from app.storage import CommandStorage, UserStorage
from tests.telegram import GROUP_ID, FakeTelegram
from tests.world import ANN, DEVELOPER, World


@pytest.fixture
async def redis() -> AsyncIterator[FakeAsyncRedis]:
    client = FakeAsyncRedis()
    await client.flushall()
    yield client
    await client.aclose()


@pytest.fixture
def commands(redis: FakeAsyncRedis) -> CommandStorage:
    return CommandStorage(redis)


@pytest.fixture
def config() -> Config:
    # The group and the people in the tests speak different languages
    bot = BotConfig(
        TOKEN="100:token", DEV_ID=5, GROUP_ID=GROUP_ID, BOT_EMOJI_ID="1", GROUP_LANGUAGE="uk", CAPTCHA_ENABLED=True
    )
    return Config(bot=bot, redis=RedisConfig(HOST="", PORT=0, DB=0))


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def bot(telegram: FakeTelegram) -> Bot:
    default = DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True)
    return Bot(token="100:token", session=telegram, default=default)


@pytest.fixture
async def users(redis: FakeAsyncRedis) -> UserStorage:
    storage = UserStorage(redis)
    await storage.init_first_group_id(GROUP_ID)
    return storage


# aiogram attaches a router to one dispatcher only
@pytest.fixture(scope="session")
def dispatcher() -> Dispatcher:
    return create_dispatcher()


@pytest.fixture
async def world(
    bot: Bot,
    telegram: FakeTelegram,
    config: Config,
    users: UserStorage,
    commands: CommandStorage,
    dispatcher: Dispatcher,
) -> AsyncIterator[World]:
    dispatcher.workflow_data.update(config=config, users=users, custom_commands=commands)
    result = World(bot, telegram, dispatcher, users, commands)
    await result.meet(ANN)
    yield result
    # Errors in the handlers go to the developer
    assert telegram.texts(DEVELOPER) == result.expected_errors
