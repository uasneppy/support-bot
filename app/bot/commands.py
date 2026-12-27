import logging
import re

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    Message,
)

from app.config import Config
from app.storage import CommandStorage, localized
from app.texts import DEFAULT_LANGUAGE, SUPPORTED_LANGUAGES, TextMessage

logger = logging.getLogger(__name__)
COMMAND = re.compile(r"/(\w+)(?:@(\w+))?(?:\s|$)")


# "/Join@support_bot now" -> "join"; a command for another bot is not ours
def command_name(message: Message, bot_username: str | None) -> str | None:
    match = COMMAND.match(message.text or "")
    if match is None or (match[2] and match[2].lower() != (bot_username or "").lower()):
        return None
    return match[1].lower()


def menu(language_code: str, prefix: str, names: list[str]) -> list[BotCommand]:
    text_message = TextMessage(language_code)
    return [BotCommand(command=name, description=text_message.get(f"{prefix}_{name}")) for name in names]


# The default language's menu is shown to everyone without a menu of their own language
def menu_language(language_code: str) -> str | None:
    return None if language_code == DEFAULT_LANGUAGE else language_code


# Again after every change of the custom commands; one that Telegram doesn't take still works when typed
async def set_private_menu(bot: Bot, custom_commands: CommandStorage) -> None:
    own = await custom_commands.visible()
    others = ["delete", "language"] if len(SUPPORTED_LANGUAGES) > 1 else ["delete"]
    try:
        for language_code in SUPPORTED_LANGUAGES:
            custom = [
                BotCommand(command=command.name, description=localized(command.description, language_code) or "")
                for command in own
            ]
            await bot.set_my_commands(
                commands=[*menu(language_code, "command", ["start"]), *custom, *menu(language_code, "command", others)],
                scope=BotCommandScopeAllPrivateChats(),
                language_code=menu_language(language_code),
            )
    except TelegramAPIError as ex:
        logger.warning("Menu of private chats not set: %r", ex)


async def setup(bot: Bot, config: Config, custom_commands: CommandStorage) -> None:
    group_commands = ["ban", "silent", "delete", "information"]

    try:
        for language_code in SUPPORTED_LANGUAGES:
            await bot.delete_my_commands(
                scope=BotCommandScopeChat(chat_id=config.bot.DEV_ID),
                language_code=menu_language(language_code),
            )
    except TelegramBadRequest as ex:
        raise ValueError(f"Chat with DEV_ID {config.bot.DEV_ID} not found.") from ex

    await set_private_menu(bot, custom_commands)
    await bot.set_my_commands(
        commands=menu(config.bot.GROUP_LANGUAGE, "group_command", group_commands),
        scope=BotCommandScopeAllGroupChats(),
    )
    # The group has one language: commands for a language_code would override it for admins with that language
    for language_code in SUPPORTED_LANGUAGES:
        if language_code != DEFAULT_LANGUAGE:
            await bot.delete_my_commands(scope=BotCommandScopeAllGroupChats(), language_code=language_code)


async def delete(bot: Bot) -> None:
    for language_code in SUPPORTED_LANGUAGES:
        await bot.delete_my_commands(
            scope=BotCommandScopeAllPrivateChats(),
            language_code=menu_language(language_code),
        )
        await bot.delete_my_commands(
            scope=BotCommandScopeAllGroupChats(),
            language_code=menu_language(language_code),
        )
