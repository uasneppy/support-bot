import asyncio
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    Message,
    MessageOriginUser,
    PhotoSize,
    Update,
    User,
)

from app.bot.middlewares.album import MediaGroupAggregatorMiddleware
from app.bot.middlewares.throttling import ThrottlingMiddleware
from app.storage import Command, CommandStorage, Kind, UserData, UserStorage
from tests.telegram import BOT, GROUP_ID, FakeTelegram

ANN, BOHDAN, DEVELOPER = 7, 8, 5
NAMES = {ANN: "Ann", BOHDAN: "Bohdan <&>"}


class Unlimited(dict[float, Any]):
    def setdefault(self, key: float, default: Any = None) -> Any:
        return {}


# People who write to the bot and press its buttons, through the whole dispatcher
class World:
    def __init__(
        self, bot: Bot, telegram: FakeTelegram, dp: Dispatcher, users: UserStorage, commands: CommandStorage
    ) -> None:
        self.bot, self.telegram, self.dp, self.users, self.commands = bot, telegram, dp, users, commands
        self.updates = 0
        self.expected_errors: list[str] = []
        # Albums in the tests come at once
        for middleware in dp.update.outer_middleware:
            if isinstance(middleware, MediaGroupAggregatorMiddleware):
                middleware.delay = 0.01

    async def meet(self, user_id: int, language: str | None = "en", verified: bool = True) -> None:
        await self.users.create_user(
            UserData(
                message_thread_id=None,
                message_silent_id=None,
                message_silent_mode=False,
                id=user_id,
                full_name=NAMES[user_id],
                username="-",
                created_at="2026-01-01 10:00:00 UTC",
                language_code=language,
                is_verified=verified,
            )
        )

    async def feed(self, **event: Any) -> None:
        self.updates += 1
        # The limits have nothing to do with these tests, and the updates come at once
        for middleware in self.dp.message.middleware:
            if isinstance(middleware, ThrottlingMiddleware):
                middleware.messages.clear()
                middleware.flagged = Unlimited()
        await self.dp.feed_update(self.bot, Update(update_id=self.updates, **event))

    def message(self, user_id: int, shown_id: int, **content: Any) -> Message:
        user = User(id=user_id, is_bot=False, first_name=NAMES[user_id], language_code="en")
        chat = Chat(id=user_id, type="private")
        return Message(message_id=shown_id, date=datetime.now(UTC), chat=chat, from_user=user, **content)

    async def say(self, user_id: int, text: str, *, reply_to: int | None = None, **content: Any) -> int:
        shown_id = self.telegram.show(user_id, text, from_bot=False)
        if reply_to is not None:
            replied = self.telegram.chats[user_id][reply_to]
            author = BOT if replied.from_bot else None
            content["reply_to_message"] = self.message(user_id, reply_to, text=replied.text).model_copy(
                update={"from_user": author}
            )
        await self.feed(message=self.message(user_id, shown_id, text=text, **content))
        return shown_id

    async def send_photos(self, user_id: int, *names: str, forwarded: bool = False) -> list[int]:
        ids = [self.telegram.show(user_id, name, from_bot=False) for name in names]
        content: dict[str, Any] = {"photo": [PhotoSize(file_id="1", file_unique_id="1", width=1, height=1)]}
        if len(names) > 1:
            content["media_group_id"] = str(ids[0])
        if forwarded:
            origin = User(id=9, is_bot=False, first_name="Artist")
            content["forward_origin"] = MessageOriginUser(date=datetime.now(UTC), sender_user=origin)
        await asyncio.gather(*(self.feed(message=self.message(user_id, shown_id, **content)) for shown_id in ids))
        return ids

    async def edit(self, user_id: int, message_id: int, text: str) -> None:
        self.telegram.chats[user_id][message_id].text = text
        await self.feed(edited_message=self.message(user_id, message_id, text=text))

    # The newest button with this title: the message and the button's data
    def button(self, user_id: int, title: str) -> tuple[int, str]:
        for shown in reversed(self.telegram.chats[user_id].values()):
            for button in self.keyboard(shown.markup):
                if button.text == title:
                    return shown.id, button.callback_data or ""
        raise AssertionError(f"No button {title!r}: {self.buttons(user_id)}")

    async def press(self, user_id: int, message_id: int, data: str) -> None:
        message = self.message(user_id, message_id, text="…").model_copy(update={"from_user": BOT})
        user = User(id=user_id, is_bot=False, first_name=NAMES[user_id], language_code="en")
        call = CallbackQuery(id="1", from_user=user, chat_instance="1", message=message, data=data)
        await self.feed(callback_query=call)

    async def tap(self, user_id: int, title: str) -> None:
        await self.press(user_id, *self.button(user_id, title))

    @staticmethod
    def keyboard(markup: Any) -> list[InlineKeyboardButton]:
        return [button for row in markup.inline_keyboard for button in row] if markup else []

    # Of the newest message with buttons
    def buttons(self, user_id: int) -> list[str]:
        for shown in reversed(self.telegram.chats[user_id].values()):
            if shown.markup:
                return [button.text for button in self.keyboard(shown.markup)]
        return []

    def chat(self, user_id: int) -> list[str]:
        return self.telegram.texts(user_id)

    # Without the card that opens the topic
    async def topic(self, user_id: int) -> list[str]:
        user = await self.users.get_user(user_id)
        if user is None or user.message_thread_id is None:
            return []
        return self.telegram.texts(GROUP_ID, user.message_thread_id)[1:]

    # A visible command with one text
    async def text_command(self, name: str, text: str = "Text", language: str = "en") -> Command:
        command = await self.commands.create(name, Kind.TEXT)
        assert command is not None
        await self.commands.set_text(command.id, None, "text", language, text)
        return await self.publish(command, language)

    async def publish(self, command: Command, language: str = "en") -> Command:
        await self.commands.set_text(command.id, None, "description", language, f"About {command.name}")
        assert await self.commands.show(command.id) == []
        stored = await self.commands.get(command.id)
        assert stored is not None
        return stored

    async def questionnaire(self, name: str, *questions: str, intro: str | None = None) -> Command:
        command = await self.commands.create(name, Kind.QUESTIONS)
        assert command is not None
        await self.commands.set_text(command.id, None, "questions", "en", list(questions))
        if intro:
            await self.commands.set_text(command.id, None, "text", "en", intro)
        return await self.publish(command)

    # /join with 🐾 Furry (1 question) and 🎨 Art (3 questions)
    async def join(self) -> Command:
        command = await self.commands.create("join", Kind.CHOOSER)
        assert command is not None
        await self.commands.set_text(command.id, None, "text", "en", "Which chat?")
        for title, questions in (("🐾 Furry", ["Fursona?"]), ("🎨 Art", ["Born?", "City?", "Works?"])):
            await self.commands.add_choice(command.id, Kind.QUESTIONS, {"en": title}, questions={"en": questions})
        return await self.publish(command)
