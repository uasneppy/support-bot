from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup as Markup

from app.bot import forms
from app.bot.manager import Manager
from app.storage import Choice, Command, Kind, localized

# More buttons would push the text of the start screen away; the menu has them all
START_BUTTONS = 10


# A button that runs a command, or one of the choices of a chooser
class RunCallback(CallbackData, prefix="run"):
    command: str
    choice: str = ""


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
    if action.kind is Kind.QUESTIONS:
        await forms.start(manager, command, choice, language)
        return
    text = localized(action.text, language) or ""
    if action.kind is Kind.CHOOSER:
        await manager.answer(text, chooser_markup(command, language))
        return
    await manager.answer(text)
    await forms.repeat(manager)
