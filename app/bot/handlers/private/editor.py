import logging
import re
from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command as CommandFilter
from aiogram.filters import MagicData
from aiogram.types import CallbackQuery, Message, User

from app.bot.chats.topic import is_group_admin
from app.bot.commands import command_name, set_private_menu
from app.bot.handlers.private.editor_screens import EditorCallback, Screen, Screens
from app.bot.locks import UserLocks
from app.bot.manager import Manager, answer_call
from app.bot.rich import MESSAGE_LIMIT, html, lines, size, units
from app.bot.run import run
from app.config import Config
from app.storage import Choice, Command, Kind
from app.texts import SUPPORTED_LANGUAGES

logger = logging.getLogger(__name__)

NAME = re.compile(r"/?([a-z0-9_]{1,32})")
# The bot's own commands in private chats
RESERVED = {"start", "delete", "language", "cancel", "commands"}
MAX_COMMANDS, MAX_CHOICES, MAX_QUESTIONS = 50, 20, 30
MAX_TITLE, MAX_DESCRIPTION, MAX_QUESTION = 64, 256, 1000

# Buttons don't wait for the chat's messages, and both change what the editor waits for
_lock = UserLocks()

router = Router()
router.message.filter(MagicData(~F.user_data.is_banned))
router.callback_query.filter(MagicData(~F.user_data.is_banned), MagicData(F.user_data.is_verified))


# For everyone else /commands is an unknown command and goes to the topic
async def from_admin(_: Message, bot: Bot, config: Config, event_from_user: User) -> bool:
    return await is_group_admin(bot, config, event_from_user.id)


@router.message(CommandFilter("commands"), from_admin)
async def handler(message: Message, manager: Manager) -> None:
    await manager.commands.stop_waiting(manager.user.id)
    await manager.send_message(*Screens(manager.text_message).registry(await manager.commands.all()))


@router.callback_query(EditorCallback.filter())
async def handler(call: CallbackQuery, callback_data: EditorCallback, manager: Manager) -> None:
    if not await is_group_admin(manager.bot, manager.config, manager.user.id):
        await answer_call(call, manager.text_message.get("editor_denied"))
        return
    async with _lock(manager.user.id):
        # A button ends the waiting; the title of a new button is kept there until its content comes
        waiting = await manager.commands.waiting(manager.user.id) or {}
        await manager.commands.stop_waiting(manager.user.id)

        result = await press(manager, callback_data, waiting)
        if isinstance(result, str):
            # The screen is the same, and so is its question
            if waiting:
                await manager.commands.wait_for(manager.user.id, waiting)
            await answer_call(call, result)
            return
        await answer_call(call)
        if result and call.message:
            await manager.edit_screen(call.message.message_id, *result)


# The next screen, a pop-up, or None if the answer is already in the chat
async def press(manager: Manager, data: EditorCallback, waiting: dict[str, str]) -> Screen | str | None:
    screens, commands = Screens(manager.text_message), manager.commands
    if data.action == "list":
        return screens.registry(await commands.all())
    if data.action == "new":
        if len(await commands.all()) >= MAX_COMMANDS:
            return screens.get("too_many").format(limit=MAX_COMMANDS)
        await commands.wait_for(manager.user.id, {"for": "name"})
        return screens.name(screens.back("button_cancel"))
    if data.action == "kind":
        created = await commands.create(data.command, Kind(data.value))
        if created is None:
            # Pressed twice: the same question again
            created = await commands.find(data.command)
            if created and waiting.get("new") and waiting["command"] == created.id:
                return await ask(manager, created, None, waiting["for"], waiting["language"], new=True)
            return screens.get("name_taken").format(name=data.command)
        logger.info("Command /%s created by %s", created.name, manager.user.id)
        field = "questions" if created.kind is Kind.QUESTIONS else "text"
        return await ask(manager, created, None, field, screens.language, new=True)

    command = await commands.get(data.command)
    choice = command.choice(data.choice) if command and data.choice else None
    if command is None or (data.choice and choice is None):
        await manager.send_message(*screens.registry(await commands.all()))
        # Its question has left the chat with the old screen
        waiting.clear()
        return screens.get("gone")
    item = choice or command

    match data.action:
        case "open":
            return screens.command(command)
        case "choices":
            return screens.choices(command)
        case "choice" if choice:
            return screens.choice(command, choice)
        case "edit":
            if len(SUPPORTED_LANGUAGES) == 1:
                return await ask(manager, command, choice, data.field, screens.language)
            filled = list(getattr(item, data.field))
            back = screens.back("button_back", command.id, data.choice)
            ids = {"command": command.id, "choice": data.choice, "field": data.field}
            return screens.languages("version", list(SUPPORTED_LANGUAGES), filled, back, **ids)
        case "version" if data.value in SUPPORTED_LANGUAGES:
            return await ask(manager, command, choice, data.field, data.value)
        case "remove":
            await commands.remove_text(command.id, data.choice or None, data.field, data.value)
            return await shown(manager, command.id, data.choice)
        case "rename":
            await commands.wait_for(manager.user.id, {"for": "rename", "command": command.id})
            return screens.name(screens.back("button_cancel", command.id), command.name)
        case "add":
            if len(command.choices) >= MAX_CHOICES:
                return screens.get("too_many").format(limit=MAX_CHOICES)
            return await ask(manager, command, None, "title", screens.language, new=True)
        case "choice_kind":
            # Cancelled, or an hour has passed: the title is gone. Pressed twice: the title is still there
            if not waiting.get("title") or waiting["command"] != command.id:
                return screens.choices(command)
            field = "questions" if data.value == Kind.QUESTIONS else "text"
            return await ask(manager, command, None, field, screens.language, title=waiting["title"], kind=data.value)
        case "show" | "hide":
            return await set_visible(manager, command, data.action == "show")
        case "preview":
            return await preview(manager, command, data.value)
        case "delete":
            return screens.delete(command, choice)
        case "delete_yes":
            return await delete(manager, command, choice)
    return None


async def shown(manager: Manager, command_id: str, choice_id: str = "") -> Screen:
    screens, command = Screens(manager.text_message), await manager.commands.get(command_id)
    if command is None:
        return screens.registry(await manager.commands.all())
    # The start screen and the menu show it at once
    if command.visible:
        await set_private_menu(manager.bot, manager.commands)
    choice = command.choice(choice_id) if choice_id else None
    return screens.choice(command, choice) if choice else screens.command(command)


# `new`: a part of a new command or button, the next question follows.
# `title` and `kind`: the button they belong to is stored when its content comes, so it is never empty
async def ask(
    manager: Manager,
    command: Command,
    choice: Choice | None,
    field: str,
    language: str,
    *,
    new: bool = False,
    title: str = "",
    kind: str = "",
) -> Screen | None:
    screens = Screens(manager.text_message)
    item, choice_id = choice or command, choice.id if choice else ""
    waiting = {"for": field, "command": command.id, "choice": choice_id, "language": language}
    await manager.commands.wait_for(manager.user.id, {**waiting, "new": "1" * new, "title": title, "kind": kind})

    code = field
    if field == "text" and (kind or item.kind) == Kind.QUESTIONS:
        code = "intro"
    if title or (field == "title" and new):
        back = screens.button("button_cancel", "choices", command=command.id)
        return screens.prompt(code, language, None, back, None)

    versions = getattr(item, field)
    current, remove = versions.get(language), None
    if current and (len(versions) > 1 or code == "intro"):
        ids = {"command": command.id, "choice": choice_id, "field": field}
        remove = screens.button("button_remove", "remove", value=language, **ids)
    screen = screens.prompt(code, language, current, screens.back("button_cancel", command.id, choice_id), remove)
    if current and field in ("text", "questions"):
        # As a message of its own, to be copied, corrected and sent back
        await manager.answer(current if field == "text" else numbered(current))
        await manager.send_message(*screen)
        return None
    return screen


def numbered(questions: list[str]) -> str:
    return "\n".join(f"{number}. {question}" for number, question in enumerate(questions, 1))


async def set_visible(manager: Manager, command: Command, visible: bool) -> Screen | str:
    if not visible:
        await manager.commands.hide(command.id)
    elif missing := await manager.commands.show(command.id):
        return incomplete(manager, missing)
    logger.info("Command /%s %s by %s", command.name, "shown" if visible else "hidden", manager.user.id)
    await set_private_menu(manager.bot, manager.commands)
    return await shown(manager, command.id)


def incomplete(manager: Manager, missing: list[str]) -> str:
    names = ", ".join(manager.text_message.get(f"editor_missing_{name}") for name in missing)
    return manager.text_message.get("editor_incomplete").format(missing=names)


# What people would see, also of a hidden command; the languages are asked for if there are several
async def preview(manager: Manager, command: Command, language: str) -> Screen | str | None:
    if missing := [name for name in command.missing() if name != "description"]:
        return incomplete(manager, missing)
    codes = {*command.text, *command.questions}
    for choice in command.choices:
        codes |= {*choice.title, *choice.text, *choice.questions}
    filled = [code for code in SUPPORTED_LANGUAGES if code in codes]
    if not language and len(filled) > 1:
        screens = Screens(manager.text_message)
        return screens.languages("preview", filled, filled, screens.back("button_back", command.id), command=command.id)
    await run(manager, command, preview=language or next(iter(filled), manager.text_message.language_code))
    return None


async def delete(manager: Manager, command: Command, choice: Choice | None) -> Screen | str:
    screens = Screens(manager.text_message)
    if choice:
        if not await manager.commands.delete_choice(command.id, choice.id):
            return screens.get("last_button")
        stored = await manager.commands.get(command.id)
        return screens.choices(stored) if stored else screens.registry(await manager.commands.all())
    await manager.commands.delete(command.id)
    logger.info("Command /%s deleted by %s", command.name, manager.user.id)
    await set_private_menu(manager.bot, manager.commands)
    return screens.registry(await manager.commands.all())


# True: the message was meant for the editor
async def take_input(manager: Manager, message: Message) -> bool:
    async with _lock(manager.user.id):
        return await _take_input(manager, message)


async def _take_input(manager: Manager, message: Message) -> bool:
    waiting = await manager.commands.waiting(manager.user.id)
    if waiting is None:
        return False
    is_command = command_name(message, (await manager.bot.me()).username) is not None
    # A name may be sent as "/join"; any other command means that the admin has left the editor
    left = is_command and waiting["for"] not in ("name", "rename")
    if left or not await is_group_admin(manager.bot, manager.config, manager.user.id):
        await manager.commands.stop_waiting(manager.user.id)
        return False
    try:
        screen = await save(manager, waiting, read(Screens(manager.text_message), waiting["for"], message))
    except Refusal as ex:
        await manager.answer(str(ex))
    else:
        await manager.send_message(*screen)
    return True


# The text can't be used, and why; the editor waits for another one
class Refusal(Exception):
    pass


def read(screens: Screens, field: str, message: Message) -> str | list[str]:
    if field in ("kind", "button"):
        raise Refusal(screens.get("use_buttons"))
    if message.text is None:
        raise Refusal(screens.get("text_only"))
    if field in ("name", "rename"):
        match = NAME.fullmatch(message.text.strip().lower())
        if match is None:
            raise Refusal(screens.get("bad_name"))
        if match[1] in RESERVED:
            raise Refusal(screens.get("name_reserved").format(name=match[1]))
        return match[1]
    if field in ("title", "description"):
        value, limit = " ".join(message.text.split()), MAX_TITLE if field == "title" else MAX_DESCRIPTION
        if units(value) > limit:
            raise Refusal(screens.get("too_long").format(limit=limit))
        return value
    if field == "text":
        return html(message)

    questions = lines(message)
    if not questions:
        raise Refusal(screens.get("no_questions"))
    if len(questions) > MAX_QUESTIONS:
        raise Refusal(screens.get("too_many_questions").format(limit=MAX_QUESTIONS))
    for number, question in enumerate(questions, 1):
        if size(question) > MAX_QUESTION:
            raise Refusal(screens.get("long_question").format(number=number, limit=MAX_QUESTION))
    # The editor shows them in one message
    if size(numbered(questions)) > MESSAGE_LIMIT:
        raise Refusal(screens.get("too_long").format(limit=MESSAGE_LIMIT))
    return questions


async def save(manager: Manager, waiting: dict[str, str], value: str | list[str]) -> Screen:
    screens, commands, user_id = Screens(manager.text_message), manager.commands, manager.user.id
    field, command_id, choice_id = waiting["for"], waiting.get("command", ""), waiting.get("choice", "")
    if field in ("name", "rename"):
        other = await commands.find(str(value))
        if other and other.id != command_id:
            raise Refusal(screens.get("name_taken").format(name=value))
    if field == "name":
        await commands.wait_for(user_id, {"for": "kind"})
        text = screens.get("ask_kind").format(name=value)
        return screens.kinds(text, "kind", list(Kind), screens.back("button_cancel"), command=str(value))

    command = await commands.get(command_id)
    if command is None or (choice_id and command.choice(choice_id) is None):
        await commands.stop_waiting(user_id)
        await manager.answer(screens.get("gone"))
        return screens.registry(await commands.all())
    if field == "rename":
        await commands.rename(command_id, str(value))
    elif field == "title" and waiting["new"]:
        await commands.wait_for(user_id, {"for": "button", "command": command_id, "title": str(value)})
        text = screens.get("ask_choice_kind").format(title=escape(str(value)))
        back = screens.button("button_cancel", "choices", command=command_id)
        return screens.kinds(text, "choice_kind", [Kind.TEXT, Kind.QUESTIONS], back, command=command_id)
    elif waiting["title"]:
        language = waiting["language"]
        await commands.add_choice(
            command_id,
            Kind(waiting["kind"]),
            {language: waiting["title"]},
            text={language: value} if isinstance(value, str) else None,
            questions={language: value} if isinstance(value, list) else None,
        )
        await commands.stop_waiting(user_id)
        return screens.choices(await commands.get(command_id) or command)
    else:
        await commands.set_text(command_id, choice_id or None, field, waiting["language"], value)
        # The menu needs a description, so it is asked for right after the content
        if waiting["new"] and field != "description":
            screen = await ask(manager, command, None, "description", waiting["language"], new=True)
            return screen or await shown(manager, command_id)
    await commands.stop_waiting(user_id)
    return await shown(manager, command_id, choice_id)
