from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import CopyMessages, SendMessage

from app.bot.chats.delivery import flush, retry_queue
from app.config import Config
from app.storage import Form, UserData, UserStorage
from tests.telegram import GROUP_ID, FakeTelegram

USER = 7


@pytest.fixture
async def user(users: UserStorage) -> UserData:
    data = UserData(None, None, False, id=USER, full_name="Ann", username="-", created_at="2026-01-01 10:00:00 UTC")
    return await users.create_user(data)


@pytest.fixture
def send(bot: Bot, users: UserStorage, config: Config, user: UserData) -> Callable[[], Awaitable[None]]:
    return lambda: flush(bot, users, config, user)


# Without the card that opens the topic
async def topic(telegram: FakeTelegram, users: UserStorage) -> list[str]:
    user = await users.get_user(USER)
    assert user is not None
    assert user.message_thread_id is not None
    return telegram.texts(GROUP_ID, user.message_thread_id)[1:]


def says(telegram: FakeTelegram, *texts: str) -> list[int]:
    return [telegram.show(USER, text, from_bot=False) for text in texts]


def files(*ids: int, forwarded: bool = False) -> dict[str, Any]:
    return {"ids": list(ids), "forwarded": forwarded}


async def test_an_application_takes_its_turn_in_the_queue(
    telegram: FakeTelegram, users: UserStorage, send: Callable[[], Awaitable[None]]
) -> None:
    before, photo, copy, after = says(telegram, "before", "photo", "copy", "after")
    await users.queue_add(USER, [str(after), str(before)])
    await users.submit_form(USER, copy, [{"html": "<b>post</b>", "copy": copy}, files(photo)])

    await send()

    assert await topic(telegram, users) == ["before", "<b>post</b>", "photo", "after"]
    assert await users.queue_get(USER) == []
    assert await users.redis.keys("applications*") == []


async def test_a_failure_does_not_repeat_what_was_sent(
    telegram: FakeTelegram, users: UserStorage, bot: Bot, config: Config, send: Callable[[], Awaitable[None]]
) -> None:
    photo, video, copy = says(telegram, "photo", "video", "copy")
    steps: list[dict[str, Any]] = [
        {"html": "one", "copy": copy},
        {"html": "two", "copy": None},
        files(photo),
        files(video, forwarded=True),
    ]
    await users.submit_form(USER, copy, steps)
    telegram.fail_next(CopyMessages, TelegramNetworkError(None, "down"))  # type: ignore[arg-type]

    with pytest.raises(TelegramNetworkError):
        await send()
    assert await topic(telegram, users) == ["one", "two"]

    await retry_queue(bot, users, config, USER)
    assert await topic(telegram, users) == ["one", "two", "photo", "video"]
    await retry_queue(bot, users, config, USER)
    assert await topic(telegram, users) == ["one", "two", "photo", "video"]


async def test_deleted_files_do_not_hold_the_rest_back(
    telegram: FakeTelegram, users: UserStorage, send: Callable[[], Awaitable[None]]
) -> None:
    photo, video, copy = says(telegram, "photo", "video", "copy")
    del telegram.chats[USER][photo]
    await users.submit_form(USER, copy, [{"html": "post", "copy": copy}, files(photo), files(video)])

    await send()

    assert await topic(telegram, users) == ["post", "video"]
    assert await users.queue_get(USER) == []


async def test_an_application_goes_to_a_new_topic_if_the_old_one_was_deleted(
    telegram: FakeTelegram, users: UserStorage, send: Callable[[], Awaitable[None]]
) -> None:
    await send()
    telegram.threads.clear()
    photo, copy = says(telegram, "photo", "copy")
    await users.submit_form(USER, copy, [{"html": "post", "copy": copy}, files(photo)])

    await send()

    assert await topic(telegram, users) == ["post", "photo"]


async def test_a_topic_deleted_halfway_gets_the_whole_application_again(
    telegram: FakeTelegram, users: UserStorage, bot: Bot, config: Config, send: Callable[[], Awaitable[None]]
) -> None:
    photo, copy = says(telegram, "photo", "copy")
    await users.submit_form(USER, copy, [{"html": "one", "copy": copy}, {"html": "two", "copy": None}, files(photo)])
    telegram.fail_next(CopyMessages, TelegramNetworkError(None, "down"))  # type: ignore[arg-type]
    with pytest.raises(TelegramNetworkError):
        await send()
    telegram.threads.clear()

    await retry_queue(bot, users, config, USER)

    assert await topic(telegram, users) == ["one", "two", "photo"]


async def test_the_post_and_the_copy_are_a_pair(
    telegram: FakeTelegram, users: UserStorage, send: Callable[[], Awaitable[None]]
) -> None:
    [copy] = says(telegram, "copy")
    await users.submit_form(USER, copy, [{"html": "post", "copy": copy}])

    await send()

    pair = await users.get_link(USER, copy)
    assert pair is not None
    assert telegram.chats[GROUP_ID][pair[1]].text == "post"
    assert await users.get_link(*pair) == (USER, copy)


async def test_an_application_of_a_banned_user_is_dropped(
    telegram: FakeTelegram, users: UserStorage, bot: Bot, config: Config, user: UserData
) -> None:
    [copy] = says(telegram, "copy")
    await users.submit_form(USER, copy, [{"html": "post", "copy": copy}])
    await users.patch_user(USER, is_banned=True)

    await retry_queue(bot, users, config, USER)

    assert telegram.texts(GROUP_ID) == []
    assert await users.queued_users() == []
    assert await users.redis.keys("applications*") == []


async def test_the_form_is_kept_until_it_is_sent(users: UserStorage) -> None:
    form = Form("t", "1", None, "/survey", "en", ["Age?"])
    assert await users.get_form(USER) is None

    await users.set_form(USER, form)
    assert await users.get_form(USER) == form
    assert await users.redis.ttl(f"form:{USER}") == 30 * 24 * 60 * 60

    await users.submit_form(USER, 9, [{"html": "post", "copy": 9}])
    assert await users.get_form(USER) is None
    assert await users.queue_get(USER) == ["9:a"]

    await users.set_form(USER, form)
    assert await users.clear_form(USER) is True
    assert await users.clear_form(USER) is False


async def test_sending_fails_before_the_first_step(
    telegram: FakeTelegram, users: UserStorage, bot: Bot, config: Config, send: Callable[[], Awaitable[None]]
) -> None:
    await send()
    [copy] = says(telegram, "copy")
    await users.submit_form(USER, copy, [{"html": "post", "copy": copy}])
    telegram.fail_next(SendMessage, TelegramNetworkError(None, "down"))  # type: ignore[arg-type]

    with pytest.raises(TelegramNetworkError):
        await send()
    assert await users.queued_users() == [USER]
    await retry_queue(bot, users, config, USER)

    assert await topic(telegram, users) == ["post"]
