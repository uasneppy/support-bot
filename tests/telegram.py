import asyncio
from collections import defaultdict
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from aiogram import Bot, methods
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import TelegramMethod
from aiogram.types import (
    Chat,
    ChatMemberAdministrator,
    ChatMemberMember,
    ForumTopic,
    InlineKeyboardMarkup,
    Message,
    MessageId,
    User,
)

from app.bot.rich import MESSAGE_LIMIT, size

GROUP_ID = -100500
BOT = User(id=100, is_bot=True, first_name="Bot", username="support_bot")


@dataclass
class Shown:
    id: int
    text: str
    from_bot: bool
    thread_id: int | None = None
    markup: InlineKeyboardMarkup | None = None
    reply_to: int | None = None
    forwarded: bool = False


# Telegram rejects a message with broken tags
class Tags(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.open: list[str] = []
        self.valid = True
        self.feed(html)
        self.close()
        self.valid = self.valid and not self.open

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.open.append(tag)
        self.valid = self.valid and tag in {"b", "i", "u", "s", "a", "code", "pre", "blockquote", "tg-spoiler"}

    def handle_endtag(self, tag: str) -> None:
        self.valid = self.valid and bool(self.open) and self.open.pop() == tag


# What the bot asks of Telegram happens here: chats keep messages, errors have Telegram's texts
@dataclass
class FakeTelegram(BaseSession):
    chats: dict[int, dict[int, Shown]] = field(default_factory=lambda: defaultdict(dict))
    threads: set[int] = field(default_factory=set)
    admins: set[int] = field(default_factory=set)
    menus: dict[tuple[str, str | None], list[str]] = field(default_factory=dict)
    alerts: list[str] = field(default_factory=list)
    failures: list[tuple[type[TelegramMethod[Any]], Exception]] = field(default_factory=list)
    last_id: int = 0
    # Seconds the next calls take: other updates are handled meanwhile
    delays: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        super().__init__()

    async def close(self) -> None:
        pass

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes, None]:
        raise NotImplementedError
        yield b""

    # The next call of the method fails
    def fail_next(self, method: type[TelegramMethod[Any]], error: Exception) -> None:
        self.failures.append((method, error))

    def show(self, chat_id: int, text: str, **shown: Any) -> int:
        self.last_id += 1
        self.chats[chat_id][self.last_id] = Shown(id=self.last_id, text=text, **shown)
        return self.last_id

    def texts(self, chat_id: int, thread_id: int | None = None) -> list[str]:
        return [shown.text for shown in self.chats[chat_id].values() if thread_id in (None, shown.thread_id)]

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None) -> Any:
        await asyncio.sleep(self.delays.pop(0) if self.delays else 0)
        for index, (kind, error) in enumerate(self.failures):
            if isinstance(method, kind):
                del self.failures[index]
                raise error
        handler = getattr(self, f"on_{type(method).__name__}", None)
        if handler is None:
            raise NotImplementedError(type(method).__name__)
        return handler(bot, method)

    def send(self, bot: Bot, method: Any, text: str) -> Message:
        thread_id = method.message_thread_id
        if method.chat_id == GROUP_ID and thread_id not in self.threads:
            raise TelegramBadRequest(method, "Bad Request: message thread not found")
        reply_to = method.reply_parameters.message_id if method.reply_parameters else None
        message_id = self.show(
            method.chat_id, text, from_bot=True, thread_id=thread_id, markup=method.reply_markup, reply_to=reply_to
        )
        return self.message(bot, method.chat_id, message_id)

    def message(self, bot: Bot, chat_id: int, message_id: int) -> Message:
        chat = Chat(id=chat_id, type="supergroup" if chat_id < 0 else "private")
        text = self.chats[chat_id][message_id].text
        return Message(message_id=message_id, date=datetime.now(UTC), chat=chat, from_user=BOT, text=text).as_(bot)

    @staticmethod
    def check(method: Any, html: str) -> str:
        if not size(html):
            raise TelegramBadRequest(method, "Bad Request: message text is empty")
        if size(html) > MESSAGE_LIMIT:
            raise TelegramBadRequest(method, "Bad Request: message is too long")
        if not Tags(html).valid:
            raise TelegramBadRequest(method, "Bad Request: can't parse entities")
        return html

    def on_GetMe(self, bot: Bot, method: methods.GetMe) -> User:
        return BOT

    def on_SendMessage(self, bot: Bot, method: methods.SendMessage) -> Message:
        return self.send(bot, method, self.check(method, method.text))

    def on_SendPhoto(self, bot: Bot, method: methods.SendPhoto) -> Message:
        return self.send(bot, method, f"[photo] {method.caption}")

    def on_SendDocument(self, bot: Bot, method: methods.SendDocument) -> Message:
        return self.send(bot, method, f"[document] {method.caption}")

    def on_CopyMessage(self, bot: Bot, method: methods.CopyMessage) -> MessageId:
        source = self.chats[int(method.from_chat_id)].get(method.message_id)
        if source is None:
            raise TelegramBadRequest(method, "Bad Request: message to copy not found")
        return MessageId(message_id=self.send(bot, method, source.text).message_id)

    def copy(self, method: methods.CopyMessages | methods.ForwardMessages, forwarded: bool) -> list[MessageId]:
        ids = method.message_ids
        assert ids == sorted(set(ids)), "Telegram takes IDs only in strictly ascending order"
        if method.message_thread_id not in self.threads:
            raise TelegramBadRequest(method, "Bad Request: message thread not found")
        sources = [self.chats[int(method.from_chat_id)][i] for i in ids if i in self.chats[int(method.from_chat_id)]]
        if not sources:
            raise TelegramBadRequest(method, "Bad Request: there are no messages to forward")
        chat_id, thread_id = int(method.chat_id), method.message_thread_id
        return [
            MessageId(message_id=self.show(chat_id, s.text, from_bot=True, thread_id=thread_id, forwarded=forwarded))
            for s in sources
        ]

    def on_CopyMessages(self, bot: Bot, method: methods.CopyMessages) -> list[MessageId]:
        return self.copy(method, False)

    def on_ForwardMessages(self, bot: Bot, method: methods.ForwardMessages) -> list[MessageId]:
        return self.copy(method, True)

    def on_DeleteMessage(self, bot: Bot, method: methods.DeleteMessage) -> bool:
        if self.chats[int(method.chat_id)].pop(method.message_id, None) is None:
            raise TelegramBadRequest(method, "Bad Request: message to delete not found")
        return True

    def edited(self, method: methods.EditMessageText | methods.EditMessageReplyMarkup) -> Shown:
        shown = self.chats[int(method.chat_id or 0)].get(method.message_id or 0)
        if shown is None:
            raise TelegramBadRequest(method, "Bad Request: message to edit not found")
        return shown

    def on_EditMessageText(self, bot: Bot, method: methods.EditMessageText) -> Message:
        shown = self.edited(method)
        text = self.check(method, method.text or "")
        if (shown.text, shown.markup) == (text, method.reply_markup):
            raise TelegramBadRequest(method, "Bad Request: message is not modified")
        shown.text, shown.markup = text, method.reply_markup
        return self.message(bot, int(method.chat_id or 0), shown.id)

    def on_EditMessageReplyMarkup(self, bot: Bot, method: methods.EditMessageReplyMarkup) -> Message:
        shown = self.edited(method)
        shown.markup = method.reply_markup
        return self.message(bot, int(method.chat_id or 0), shown.id)

    def on_CreateForumTopic(self, bot: Bot, method: methods.CreateForumTopic) -> ForumTopic:
        self.last_id += 1
        self.threads.add(self.last_id)
        return ForumTopic(message_thread_id=self.last_id, name=method.name, icon_color=0)

    def on_PinChatMessage(self, bot: Bot, method: methods.PinChatMessage) -> bool:
        return True

    def on_GetChatMember(self, bot: Bot, method: methods.GetChatMember) -> Any:
        user = User(id=method.user_id, is_bot=False, first_name="Someone")
        if method.user_id in self.admins:
            # Without the two dozen rights, the bot looks only at the status
            fields: Any = {"user": user, "status": "administrator"}
            return ChatMemberAdministrator.model_construct(**fields)
        return ChatMemberMember(user=user)

    def on_SetMyCommands(self, bot: Bot, method: methods.SetMyCommands) -> bool:
        assert method.scope is not None
        self.menus[method.scope.type, method.language_code] = [command.command for command in method.commands]
        return True

    def on_DeleteMyCommands(self, bot: Bot, method: methods.DeleteMyCommands) -> bool:
        assert method.scope is not None
        self.menus.pop((method.scope.type, method.language_code), None)
        return True

    def on_AnswerCallbackQuery(self, bot: Bot, method: methods.AnswerCallbackQuery) -> bool:
        if method.text:
            self.alerts.append(method.text)
        return True
