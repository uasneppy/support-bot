import re

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup as Markup
from aiogram.types import Message

from app.bot.manager import Manager
from app.storage import Choice, Command, Kind, localized

COMMAND = re.compile(r"/(\w+)(?:@(\w+))?(?:\s|$)")
# More buttons would push the text of the start screen away; the menu has them all
START_BUTTONS = 10


# A button that runs a command, or one of the choices of a chooser
class RunCallback(CallbackData, prefix="run"):
    command: str
    choice: str = ""


# "/Join@support_bot now" -> "join"; a command for another bot is not ours
def command_name(message: Message, bot_username: str | None) -> str | None:
    match = COMMAND.match(message.text or "")
    if match is None or (match[2] and match[2].lower() != (bot_username or "").lower()):
        return None
    return match[1].lower()


def start_markup(commands: list[Command], language: str) -> Markup | None:
    rows = [
        [
            Button(
                text=(localized(command.description, language) or "")[:64],
                callback_data=RunCallback(command=command.id).pack(),
            )
        ]
        for command in commands[:START_BUTTONS]
    ]
    return Markup(inline_keyboard=rows) if rows else None


def chooser_markup(command: Command, language: str) -> Markup:
    return Markup(
        inline_keyboard=[
            [
                Button(
                    text=localized(choice.title, language) or "",
                    callback_data=RunCallback(command=command.id, choice=choice.id).pack(),
                )
            ]
            for choice in command.choices
        ]
    )


# A command, or the choice made in it
async def run(manager: Manager, command: Command, choice: Choice | None = None) -> None:
    action = choice or command
    language = manager.text_message.language_code
    markup = chooser_markup(command, language) if action.kind is Kind.CHOOSER else None
    await manager.answer(localized(action.text, language) or "", markup)
