from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import MagicData
from aiogram.types import Message

from app.bot import forms
from app.bot.chats import relay
from app.bot.chats.delivery import deliver, queue_entry, queued_message_ids, report_queued
from app.bot.commands import command_name
from app.bot.exceptions import TopicException
from app.bot.handlers.private import editor
from app.bot.manager import Manager, delete_later
from app.bot.run import run
from app.config import Config
from app.storage import UserData, UserStorage

# Messages before the captcha are handled by the captcha router
router = Router()
router.message.filter(MagicData(~F.user_data.is_banned))
router.edited_message.filter(MagicData(~F.user_data.is_banned), MagicData(F.user_data.is_verified))


# The copy in the topic follows the edit; without a pair (older than the link, deleted by admins) the user is told
@router.edited_message()
async def handle_edited_message(
    message: Message,
    bot: Bot,
    users: UserStorage,
    user_data: UserData,
    manager: Manager,
    album: list[Message] | None = None,
) -> None:
    messages = album or [message]
    if await forms.take_edit(manager, messages):
        return
    not_edited = [m.message_id for m in messages if not await relay.edit(bot, users, m)]
    # A queued message is sent later as it is then, the edit included
    if set(not_edited) - await queued_message_ids(users, user_data.id):
        delete_later(await message.reply(manager.text_message.get("message_edited")))


@router.message()
async def handle_incoming_message(
    message: Message,
    bot: Bot,
    config: Config,
    users: UserStorage,
    user_data: UserData,
    manager: Manager,
    album: list[Message] | None = None,
) -> None:
    await incoming(message, album or [message], bot, config, users, user_data, manager)


# Everything that is not a built-in command. Decided here and not in filters: they run before the chat's earlier
# messages are handled
async def incoming(
    message: Message,
    messages: list[Message],
    bot: Bot,
    config: Config,
    users: UserStorage,
    user_data: UserData,
    manager: Manager,
) -> None:
    if await editor.take_input(manager, message):
        return
    name = command_name(message, (await bot.me()).username)
    command = await manager.commands.find(name) if name else None
    if command and command.visible:
        await run(manager, command)
        return
    taken = await forms.take(manager, messages)
    if taken is forms.Taken.ANSWER:
        return
    try:
        await send_to_topic(message, messages, bot, config, users, user_data, manager)
    finally:
        # Also when the message was only queued
        if taken is forms.Taken.ASIDE:
            await forms.repeat(manager)
        elif taken is forms.Taken.EXPIRED:
            await forms.expire(manager)


# What can't be delivered now waits in the queue for the background retry or the user's next message
async def send_to_topic(
    message: Message,
    messages: list[Message],
    bot: Bot,
    config: Config,
    users: UserStorage,
    user_data: UserData,
    manager: Manager,
) -> None:
    try:
        await deliver(bot, users, config, user_data, messages)
    except (TopicException, TelegramAPIError) as ex:
        await users.queue_add(user_data.id, [queue_entry(m) for m in messages])
        await message.reply(manager.text_message.get("message_queued"))
        report_queued(ex, user_data.id, f"{len(messages)} message(s)")
