import secrets
import time
from contextlib import suppress
from enum import Enum, auto

from aiogram.enums import ContentType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup as Markup

from app.bot.chats.application import part, post, steps
from app.bot.chats.delivery import flush, report_queued
from app.bot.commands import command_name
from app.bot.exceptions import TopicException
from app.bot.locks import UserLocks
from app.bot.manager import Manager, answer_call
from app.storage import Choice, Command, Form, UserData, localized
from app.texts import TextMessage

# What can be copied to the topic later
ANSWERS = {
    ContentType.TEXT,
    ContentType.ANIMATION,
    ContentType.AUDIO,
    ContentType.CONTACT,
    ContentType.DICE,
    ContentType.DOCUMENT,
    ContentType.LOCATION,
    ContentType.PHOTO,
    ContentType.STICKER,
    ContentType.VENUE,
    ContentType.VIDEO,
    ContentType.VIDEO_NOTE,
    ContentType.VOICE,
}
PICK_WIDTH = 5

# Buttons don't wait for the chat's messages (middlewares/chat_order.py), and both change the form.
# The functions without "_" take the lock, the others are called under it
_lock = UserLocks()


class FormCallback(CallbackData, prefix="form"):
    token: str
    action: str
    index: int = 0


class Taken(Enum):
    # There is no questionnaire
    NOTHING = auto()
    ANSWER = auto()
    # For admins: goes to the topic, then `repeat`
    ASIDE = auto()
    # Goes to the topic, then `expire`
    EXPIRED = auto()


async def start(
    manager: Manager, command: Command, choice: Choice | None, language: str, *, preview: bool = False
) -> None:
    async with _lock(manager.user.id):
        await _start(manager, command, choice, language, preview)


async def drop(manager: Manager) -> bool:
    async with _lock(manager.user.id):
        return await manager.users.clear_form(manager.user.id)


# The current question or the check screen, after something else came between
async def repeat(manager: Manager) -> None:
    async with _lock(manager.user.id):
        form = await manager.users.get_form(manager.user.id)
        if form and not form.expired(time.time()):
            await _show(manager, form)


async def expire(manager: Manager) -> None:
    async with _lock(manager.user.id):
        form = await manager.users.get_form(manager.user.id)
        # A button may have begun a new one meanwhile
        if form is None or not form.expired(time.time()):
            return
        await manager.users.clear_form(manager.user.id)
    text = manager.text_message.get("form_expired")
    command = await manager.commands.get(form.command_id)
    if command and command.visible:
        text += "\n\n" + manager.text_message.get("form_start_again").format(command=command.name)
    await manager.answer(text)


async def take(manager: Manager, messages: list[Message]) -> Taken:
    message = messages[0]
    async with _lock(manager.user.id):
        form = await manager.users.get_form(manager.user.id)
        if form is None:
            return Taken.NOTHING
        if form.expired(time.time()):
            return Taken.EXPIRED
        if await _is_reply_to_admin(manager, message):
            return Taken.ASIDE

        refusal = None
        if command_name(message, (await manager.bot.me()).username):
            refusal = "form_unknown_command"
        elif form.at_check:
            refusal = "form_not_sent"
        elif not ANSWERS.issuperset(m.content_type for m in messages):
            refusal = "form_unsupported"
        if refusal:
            await manager.answer(manager.text_message.get(refusal))
            await _show(manager, form)
            return Taken.ANSWER

        form.draft += [part(m) for m in messages]
        form.updated_at = time.time()
        # Before the messages: if one of them fails, the answer is not lost
        await manager.users.set_form(manager.user.id, form)
        # Several pictures often come one by one, so files wait for "Next"
        if any(item.file for item in form.draft):
            await _show_files(manager, form)
        else:
            await _accept(manager, form)
        return Taken.ANSWER


# False: not an answer of the current questionnaire
async def take_edit(manager: Manager, messages: list[Message]) -> bool:
    async with _lock(manager.user.id):
        form = await manager.users.get_form(manager.user.id)
        if form is None or form.expired(time.time()):
            return False
        # The whole part: a text can be edited into a photo
        edited = {m.message_id: part(m) for m in messages}
        before = [*form.answers, form.draft]
        if not any(item.id in edited for answer in before for item in answer):
            return False
        *form.answers, form.draft = [[edited.get(item.id, item) for item in answer] for answer in before]
        if [*form.answers, form.draft] != before:
            await manager.users.set_form(manager.user.id, form)
            if form.at_check:
                await _show(manager, form)
        return True


async def press(manager: Manager, user_data: UserData, call: CallbackQuery, data: FormCallback) -> None:
    assert call.message is not None, "only inline messages have none"
    # Not the last of form.screen: the bot does not know a message if Telegram's answer about it was lost
    pressed = call.message.message_id
    async with _lock(manager.user.id):
        form = await manager.users.get_form(manager.user.id)
        if form is None or form.token != data.token or form.expired(time.time()):
            await answer_call(call, manager.text_message.get("form_over"))
            return
        if data.action == "restart" and form.at_check:
            await _restart(manager, call, form)
            return
        await answer_call(call)

        if data.action == "next" and form.draft and data.index == form.position:
            await _accept(manager, form)
        elif data.action == "keep" and form.changing is not None:
            form.draft, form.changing = [], None
            await _show(manager, form)
        elif not form.at_check:
            return
        elif data.action == "change":
            await _edit(manager, pressed, "form_pick", _pick_markup(manager, form))
        elif data.action == "back":
            await _edit(manager, pressed, "form_check", _check_markup(manager, form))
        elif data.action == "pick" and 0 <= data.index < len(form.questions):
            form.changing = data.index
            form.screen = [message_id for message_id in form.screen if message_id != pressed]
            await _delete(manager, pressed)
            await _show(manager, form)
        elif data.action == "send" and form.preview:
            await manager.users.clear_form(manager.user.id)
            await _edit(manager, pressed, "form_preview_sent", None)
            return
        elif data.action == "send":
            await _submit(manager, form, pressed)
    if data.action == "send":
        await _deliver(manager, user_data)


async def _is_reply_to_admin(manager: Manager, message: Message) -> bool:
    reply = message.reply_to_message
    if reply is None or reply.from_user is None or reply.from_user.id != manager.bot.id:
        return False
    link = await manager.users.get_link(message.chat.id, reply.message_id)
    return link is not None and link[0] == manager.config.bot.GROUP_ID


async def _start(manager: Manager, command: Command, choice: Choice | None, language: str, preview: bool) -> None:
    action = choice or command
    form = Form(
        token=secrets.token_hex(4),
        command_id=command.id,
        choice_id=choice.id if choice else None,
        title=(localized(choice.title, language) or "") if choice else f"/{command.name}",
        language=language,
        questions=localized(action.questions, language) or [],
        preview=preview,
        updated_at=time.time(),
    )
    if intro := localized(action.text, language):
        await manager.answer(intro)
    await _show(manager, form)


async def _restart(manager: Manager, call: CallbackQuery, form: Form) -> None:
    command = await manager.commands.get(form.command_id)
    choice = command.choice(form.choice_id) if command and form.choice_id else None
    hidden = command is None or not (command.visible or form.preview)
    if command is None or hidden or (form.choice_id and choice is None):
        await answer_call(call, manager.text_message.get("command_unavailable"))
        return
    await answer_call(call)
    await _clear_screen(manager, form)
    language = form.language if form.preview else manager.text_message.language_code
    await _start(manager, command, choice, language, form.preview)


async def _accept(manager: Manager, form: Form) -> None:
    if form.changing is None:
        form.answers.append(form.draft)
    else:
        form.answers[form.changing] = form.draft
    form.draft, form.changing = [], None
    await _show(manager, form)


# Saves the form and shows what it waits for
async def _show(manager: Manager, form: Form) -> None:
    # Before the messages: if one of them fails, the answer is not lost
    await manager.users.set_form(manager.user.id, form)
    if form.at_check:
        await _show_check(manager, form)
        return
    text = manager.text_message.get("form_question").format(
        number=form.position + 1, total=len(form.questions), question=form.questions[form.position]
    )
    if form.position == 0 and form.changing is None:
        text += "\n\n" + manager.text_message.get("form_cancel_hint")
    await manager.answer(text, _markup(manager, form, "keep") if form.changing is not None else None)
    await _show_files(manager, form)


# One message under the latest file, or none
async def _show_files(manager: Manager, form: Form) -> None:
    if form.hint is not None:
        await _delete(manager, form.hint)
        form.hint = None
    if files := sum(item.file for item in form.draft):
        text = manager.text_message.get("form_files").format(count=files)
        form.hint = await manager.answer(text, _markup(manager, form, "next"))
    await manager.users.set_form(manager.user.id, form)


async def _show_check(manager: Manager, form: Form) -> None:
    if form.hint is not None:
        await _delete(manager, form.hint)
        form.hint = None
    await _clear_screen(manager, form)
    for text in post(form, manager.text_message):
        form.screen.append(await manager.answer(text))
        # One by one: a screen shown in part is still replaced by the next one
        await manager.users.set_form(manager.user.id, form)
    form.screen.append(await manager.answer(manager.text_message.get("form_check"), _check_markup(manager, form)))
    await manager.users.set_form(manager.user.id, form)


async def _clear_screen(manager: Manager, form: Form) -> None:
    for message_id in form.screen:
        await _delete(manager, message_id)
    form.screen = []


async def _submit(manager: Manager, form: Form, buttons: int) -> None:
    copies = [message_id for message_id in form.screen if message_id != buttons]
    group_texts = TextMessage(manager.config.bot.GROUP_LANGUAGE)
    await manager.users.submit_form(manager.user.id, buttons, steps(form, group_texts, copies))
    # The application is in the queue: nothing may stop its delivery now
    with suppress(TelegramAPIError):
        await _edit(manager, buttons, "form_sent", None)


async def _deliver(manager: Manager, user_data: UserData) -> None:
    try:
        await flush(manager.bot, manager.users, manager.config, user_data)
    except (TopicException, TelegramAPIError) as ex:
        await manager.answer(manager.text_message.get("message_queued"))
        report_queued(ex, user_data.id, "application")


async def _edit(manager: Manager, message_id: int, text_code: str, markup: Markup | None) -> None:
    text = manager.text_message.get(text_code)
    # Pressed twice, or deleted by the person
    with suppress(TelegramBadRequest):
        await manager.bot.edit_message_text(text, chat_id=manager.user.id, message_id=message_id, reply_markup=markup)


async def _delete(manager: Manager, message_id: int) -> None:
    # Older than 48 hours, or deleted by the person
    with suppress(TelegramBadRequest):
        await manager.bot.delete_message(manager.user.id, message_id)


def _button(manager: Manager, form: Form, action: str) -> Button:
    data = FormCallback(token=form.token, action=action, index=form.position)
    return Button(text=manager.text_message.get(f"form_{action}"), callback_data=data.pack())


def _markup(manager: Manager, form: Form, action: str) -> Markup:
    return Markup(inline_keyboard=[[_button(manager, form, action)]])


def _check_markup(manager: Manager, form: Form) -> Markup:
    return Markup(inline_keyboard=[[_button(manager, form, action)] for action in ("send", "change", "restart")])


def _pick_markup(manager: Manager, form: Form) -> Markup:
    numbers = [
        Button(text=str(i + 1), callback_data=FormCallback(token=form.token, action="pick", index=i).pack())
        for i in range(len(form.questions))
    ]
    rows = [numbers[i : i + PICK_WIDTH] for i in range(0, len(numbers), PICK_WIDTH)]
    return Markup(inline_keyboard=[*rows, [_button(manager, form, "back")]])
