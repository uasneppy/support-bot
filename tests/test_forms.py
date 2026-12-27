import asyncio
import re
from typing import Any

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage, TelegramMethod
from aiogram.types import PhotoSize

from app.bot.chats.delivery import retry_queue
from app.storage import Form
from app.texts import TextMessage
from tests.telegram import GROUP_ID
from tests.world import ANN, World

EN, UK = TextMessage("en"), TextMessage("uk")
SEND, CHANGE, RESTART = EN.get("form_send"), EN.get("form_change"), EN.get("form_restart")
NEXT, KEEP, BACK = EN.get("form_next"), EN.get("form_keep"), EN.get("form_back")
THREE_DAYS = 3 * 24 * 60 * 60
PHOTO = [PhotoSize(file_id="2", file_unique_id="2", width=1, height=1)]


# The developer gets the same error once in 10 minutes, so every test has its own
def lost(world: World, method: type[TelegramMethod[Any]], text: str) -> None:
    world.telegram.fail_next(method, TelegramNetworkError(None, text))  # type: ignore[arg-type]
    world.expected_errors = [f"[document] <b>TelegramNetworkError</b>: <code>HTTP Client says - {text}</code>"]


def question(number: int, total: int, text: str) -> str:
    return EN.get("form_question").format(number=number, total=total, question=text)


# The answers as the person or the admins see them
def answers(post: str) -> list[str]:
    return re.split(r"\n\n<b>\d+\.</b> ", post)[1:]


async def form(world: World) -> Form:
    result = await world.users.get_form(ANN)
    assert result is not None
    return result


async def fill(world: World, *texts: str) -> list[int]:
    return [await world.say(ANN, text) for text in texts]


async def test_from_the_chooser_to_the_topic(world: World) -> None:
    await world.join()
    await world.say(ANN, "/join")
    await world.tap(ANN, "🎨 Art")
    assert world.chat(ANN)[-1].startswith(question(1, 3, "Born?"))
    assert "/cancel" in world.chat(ANN)[-1]

    await world.say(ANN, "12.03.2001")
    assert world.chat(ANN)[-1] == question(2, 3, "City?")
    await fill(world, "Lviv <3", "None yet")
    assert world.buttons(ANN) == [SEND, CHANGE, RESTART]
    copy = world.chat(ANN)[-2]
    assert answers(copy) == ["Born?\n12.03.2001", "City?\nLviv &lt;3", "Works?\nNone yet"]
    assert await world.topic(ANN) == []

    await world.tap(ANN, SEND)

    [post] = await world.topic(ANN)
    assert post.startswith(UK.get("application_title").format(title="🎨 Art"))
    assert answers(post) == answers(copy)
    assert world.chat(ANN)[-2:] == [copy, EN.get("form_sent")]
    assert await world.users.get_form(ANN) is None
    await world.say(ANN, "thanks")
    assert (await world.topic(ANN))[-1] == "thanks"


async def test_a_questionnaire_without_a_chooser(world: World) -> None:
    await world.questionnaire("survey", "Age?", intro="A <b>short</b> survey")

    await world.say(ANN, "/survey")
    assert world.chat(ANN)[1] == "A <b>short</b> survey"
    await world.say(ANN, "20")
    await world.tap(ANN, SEND)

    [post] = await world.topic(ANN)
    assert post.startswith(UK.get("application_title").format(title="/survey"))


async def test_answers_sent_at_once_keep_their_order(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?", "C?")
    await world.say(ANN, "/survey")

    await asyncio.gather(*(world.say(ANN, text) for text in ("a", "b", "c")))

    assert [[part.html for part in answer] for answer in (await form(world)).answers] == [[["a"]], [["b"]], [["c"]]]
    assert await world.topic(ANN) == []


async def test_a_command_and_an_answer_sent_at_once(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?", intro="Hello")
    await world.bot.me()
    # The intro is still on its way when the answer comes
    world.telegram.delays = [0.02]

    await asyncio.gather(world.say(ANN, "/survey"), world.say(ANN, "a"))

    assert (await form(world)).position == 1
    assert await world.topic(ANN) == []


async def test_files_wait_for_more(world: World) -> None:
    await world.questionnaire("survey", "Works?", "City?")
    await world.say(ANN, "/survey")

    await world.send_photos(ANN, "one", "two")
    assert world.chat(ANN)[-1] == EN.get("form_files").format(count=2)
    await world.send_photos(ANN, "three", forwarded=True)
    await world.say(ANN, "in oil")
    assert world.chat(ANN)[-1] == EN.get("form_files").format(count=3)
    assert world.chat(ANN).count(EN.get("form_files").format(count=2)) == 0
    assert (await form(world)).position == 0

    await world.tap(ANN, NEXT)
    assert world.chat(ANN)[-1] == question(2, 2, "City?")
    assert EN.get("form_files").format(count=3) not in world.chat(ANN)
    await world.say(ANN, "Lviv")
    await world.tap(ANN, SEND)

    post, *files = await world.topic(ANN)
    assert answers(post)[0] == "Works?\nin oil\n" + UK.get("application_files").format(count=3)
    assert files == ["one", "two", "three"]


# The album waits for its other pictures before it is handled, the text does not
async def test_a_text_right_behind_an_album(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")

    album = asyncio.create_task(world.send_photos(ANN, "one", "two"))
    await asyncio.sleep(0.002)
    await asyncio.gather(album, world.say(ANN, "in oil"))

    survey = await form(world)
    assert survey.position == 0
    assert [part.file for part in survey.draft] == [True, True, False]


async def test_an_old_next_button_skips_nothing(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?", "C?")
    await world.say(ANN, "/survey")
    await world.send_photos(ANN, "one")
    button = world.button(ANN, NEXT)

    await world.press(ANN, *button)
    await world.press(ANN, *button)
    await world.send_photos(ANN, "two")
    await world.press(ANN, *button)

    assert (await form(world)).position == 1


async def test_a_button_and_a_message_at_once(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    await world.send_photos(ANN, "one")
    world.telegram.delays = [0.02]

    await asyncio.gather(world.tap(ANN, NEXT), world.say(ANN, "b"))

    first, second = (await form(world)).answers
    assert [part.file for part in first] == [True]
    assert [part.html for part in second] == [["b"]]


async def test_one_answer_is_given_again(world: World) -> None:
    await world.join()
    await world.say(ANN, "/join")
    await world.tap(ANN, "🎨 Art")
    await fill(world, "2001", "Lviv", "none")

    await world.tap(ANN, CHANGE)
    assert world.buttons(ANN) == ["1", "2", "3", BACK]
    await world.tap(ANN, BACK)
    assert world.buttons(ANN) == [SEND, CHANGE, RESTART]

    await world.tap(ANN, CHANGE)
    await world.tap(ANN, "3")
    assert world.chat(ANN)[-1] == question(3, 3, "Works?")
    assert world.buttons(ANN) == [KEEP]
    await world.send_photos(ANN, "one")
    await world.tap(ANN, NEXT)
    assert answers(world.chat(ANN)[-2])[2] == "Works?\n" + EN.get("application_files").format(count=1)

    await world.tap(ANN, CHANGE)
    await world.tap(ANN, "1")
    await world.tap(ANN, KEEP)
    await world.tap(ANN, SEND)

    post, photo = await world.topic(ANN)
    assert answers(post)[:2] == ["Born?\n2001", "City?\nLviv"]
    assert photo == "one"
    # One check screen is left in the chat, not one for each change
    assert sum("Born?\n2001" in text for text in world.chat(ANN)) == 1


async def test_editing_a_message_edits_the_answer(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    first = await world.say(ANN, "a")
    await world.edit(ANN, first, "aa")
    second = await world.say(ANN, "b")
    assert answers(world.chat(ANN)[-2]) == ["A?\naa", "B?\nb"]

    await world.edit(ANN, second, "bb")

    assert answers(world.chat(ANN)[-2]) == ["A?\naa", "B?\nbb"]
    assert world.buttons(ANN) == [SEND, CHANGE, RESTART]
    await world.tap(ANN, SEND)
    assert answers((await world.topic(ANN))[0]) == ["A?\naa", "B?\nbb"]
    assert EN.get("message_edited") not in world.chat(ANN)


async def test_two_presses_send_one_application(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    button = world.button(ANN, SEND)

    await asyncio.gather(world.press(ANN, *button), world.press(ANN, *button))

    assert len(await world.topic(ANN)) == 1
    assert world.telegram.alerts == [EN.get("form_over")]


async def test_a_reply_to_an_admin_is_not_an_answer(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "hello")
    user = await world.users.get_user(ANN)
    assert user is not None
    from_admin = world.telegram.show(ANN, "Hi! Fill in /survey", from_bot=True)
    in_topic = world.telegram.show(GROUP_ID, "Hi!", from_bot=False, thread_id=user.message_thread_id)
    await world.users.add_links(GROUP_ID, [in_topic], ANN, [from_admin])
    await world.say(ANN, "/survey")
    asked = world.chat(ANN)[-1]

    await world.say(ANN, "a minute please", reply_to=from_admin)

    assert (await world.topic(ANN))[-1] == "a minute please"
    assert world.chat(ANN)[-1] == asked
    assert (await form(world)).position == 0


async def test_a_reply_to_the_question_is_an_answer(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    asked = max(world.telegram.chats[ANN])

    await world.say(ANN, "a", reply_to=asked)

    assert (await form(world)).position == 1


async def test_a_message_at_the_check_screen(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await fill(world, "a", "one more thing")

    assert EN.get("form_not_sent") in world.chat(ANN)
    assert world.chat(ANN)[-1] == EN.get("form_check")
    assert world.chat(ANN).count(EN.get("form_check")) == 1
    assert await world.topic(ANN) == []
    assert answers(world.chat(ANN)[-2]) == ["A?\na"]


async def test_an_unknown_command_is_not_an_answer(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    asked = world.chat(ANN)[-1]

    await world.say(ANN, "/hlep")

    assert world.chat(ANN)[-2:] == [EN.get("form_unknown_command"), asked]
    assert await world.topic(ANN) == []


async def test_the_ways_out(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/cancel")
    assert world.chat(ANN)[-1] == EN.get("nothing_to_cancel")

    await world.say(ANN, "/survey")
    await world.say(ANN, "/cancel")
    assert world.chat(ANN)[-1] == EN.get("form_cancelled")
    await world.say(ANN, "/survey")
    await world.say(ANN, "/start")
    assert world.chat(ANN)[-2] == EN.get("form_cancelled")

    await world.say(ANN, "hello")
    assert await world.topic(ANN) == ["hello"]


async def test_another_questionnaire_replaces_the_first(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.join()
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    old = world.button(ANN, SEND)

    await world.say(ANN, "/join")
    await world.tap(ANN, "🐾 Furry")
    await world.press(ANN, *old)

    assert world.telegram.alerts == [EN.get("form_over")]
    assert (await form(world)).questions == ["Fursona?"]
    assert await world.topic(ANN) == []


async def test_a_text_command_and_the_language_do_not_stop_it(world: World) -> None:
    await world.text_command("rules", "Be kind")
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")

    await world.say(ANN, "/rules")
    assert world.chat(ANN)[-2:] == ["Be kind", question(2, 2, "B?")]

    await world.say(ANN, "/language")
    await world.tap(ANN, UK.get("language"))
    assert world.chat(ANN)[-1] == UK.get("form_question").format(number=2, total=2, question="B?")
    await world.say(ANN, "b")
    assert world.buttons(ANN)[0] == UK.get("form_send")


async def test_a_repeated_question_keeps_the_files(world: World) -> None:
    await world.text_command("rules", "Be kind")
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    await world.send_photos(ANN, "one")

    await world.say(ANN, "/rules")
    assert world.chat(ANN)[-1] == EN.get("form_files").format(count=1)
    await world.tap(ANN, NEXT)

    assert (await form(world)).position == 1


async def make_old(world: World) -> None:
    old = await form(world)
    old.updated_at -= THREE_DAYS + 1
    await world.users.set_form(ANN, old)


async def test_a_message_after_three_days_goes_to_admins(world: World) -> None:
    survey = await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await make_old(world)

    await world.say(ANN, "hello")
    assert await world.topic(ANN) == ["hello"]
    assert world.chat(ANN)[-1].startswith(EN.get("form_expired"))
    assert "/survey" in world.chat(ANN)[-1]
    await world.say(ANN, "again")
    assert world.chat(ANN)[-1] == "again"

    await world.say(ANN, "/survey")
    await world.commands.hide(survey.id)
    await make_old(world)
    await world.say(ANN, "hello")
    assert world.chat(ANN)[-1] == EN.get("form_expired")


async def test_an_expired_check_screen_sends_nothing(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    await make_old(world)

    await world.tap(ANN, SEND)

    assert world.telegram.alerts == [EN.get("form_over")]
    assert await world.topic(ANN) == []


async def test_changes_by_admins_wait_for_the_next_start(world: World) -> None:
    survey = await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    await world.commands.set_text(survey.id, None, "questions", "en", ["New?"])

    await fill(world, "a", "b")
    assert answers(world.chat(ANN)[-2]) == ["A?\na", "B?\nb"]
    await world.commands.hide(survey.id)
    await world.tap(ANN, RESTART)
    assert world.telegram.alerts == [EN.get("command_unavailable")]
    assert len((await form(world)).answers) == 2

    await world.commands.show(survey.id)
    await world.tap(ANN, RESTART)
    assert world.chat(ANN)[-1].startswith(question(1, 1, "New?"))


async def test_an_application_waits_for_telegram(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "hello")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    world.telegram.fail_next(SendMessage, TelegramNetworkError(None, "down"))  # type: ignore[arg-type]
    world.expected_errors = ["[document] <b>TelegramNetworkError</b>: <code>HTTP Client says - down</code>"]

    await world.tap(ANN, SEND)
    assert world.chat(ANN)[-2:] == [EN.get("form_sent"), EN.get("message_queued")]
    assert await world.topic(ANN) == ["hello"]

    await retry_queue(world.bot, world.users, world.dp["config"], ANN)
    assert len(await world.topic(ANN)) == 2


async def test_a_ban_stops_the_questionnaire(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    await world.users.patch_user(ANN, is_banned=True)

    await world.tap(ANN, SEND)

    assert await world.topic(ANN) == []


@pytest.mark.parametrize("length", [4000, 4096])
async def test_long_answers_are_sent_whole(world: World, length: int) -> None:
    await world.questionnaire("survey", "A" * 1000, "B" * 1000)
    await world.say(ANN, "/survey")
    await fill(world, "😀" * (length // 2), "ж" * length)
    await world.tap(ANN, SEND)

    posts = await world.topic(ANN)
    assert sum(post.count("😀") for post in posts) == length // 2
    assert sum(post.count("ж") for post in posts) == length


@pytest.mark.parametrize("method", [SendMessage, DeleteMessage])
async def test_a_file_is_kept_when_its_note_fails(world: World, method: type[TelegramMethod[Any]]) -> None:
    await world.questionnaire("survey", "Works?")
    await world.say(ANN, "/survey")
    await world.send_photos(ANN, "one")
    lost(world, method, f"note {method.__name__}")

    await world.send_photos(ANN, "two")
    await world.send_photos(ANN, "three")
    await world.tap(ANN, NEXT)
    await world.tap(ANN, SEND)

    assert (await world.topic(ANN))[1:] == ["one", "two", "three"]


async def test_a_button_pressed_long_ago_still_works(world: World) -> None:
    await world.join()
    await world.say(ANN, "/join")
    too_old = TelegramBadRequest(None, "Bad Request: query is too old")  # type: ignore[arg-type]
    world.telegram.fail_next(AnswerCallbackQuery, too_old)
    await world.tap(ANN, "🐾 Furry")
    await world.say(ANN, "fox")

    world.telegram.fail_next(AnswerCallbackQuery, too_old)
    await world.tap(ANN, RESTART)
    await world.say(ANN, "wolf")
    world.telegram.fail_next(AnswerCallbackQuery, too_old)
    await world.tap(ANN, SEND)

    [post] = await world.topic(ANN)
    assert answers(post) == ["Fursona?\nwolf"]


async def test_a_text_edited_into_a_photo_stays_in_the_answer(world: World) -> None:
    await world.questionnaire("survey", "Works?", "City?")
    await world.say(ANN, "/survey")
    [first, _] = await fill(world, "soon", "Lviv")

    world.telegram.chats[ANN][first].text = "photo"
    await world.feed(edited_message=world.message(ANN, first, photo=PHOTO))
    await world.tap(ANN, SEND)

    post, photo = await world.topic(ANN)
    assert answers(post)[0] == "Works?\n" + UK.get("application_files").format(count=1)
    assert photo == "photo"


async def test_a_sent_file_can_be_deleted_but_not_changed(world: World) -> None:
    await world.questionnaire("survey", "Works?")
    await world.say(ANN, "/survey")
    [photo] = await world.send_photos(ANN, "one")
    await world.tap(ANN, NEXT)
    await world.tap(ANN, SEND)

    await world.feed(edited_message=world.message(ANN, photo, photo=PHOTO))
    assert world.chat(ANN)[-1] == EN.get("message_edited")
    assert (await world.topic(ANN))[1:] == ["one"]

    await world.say(ANN, "/delete", reply_to=photo)
    assert (await world.topic(ANN))[1:] == []


# Telegram got the message with the buttons, but its answer with the ID was lost
async def test_buttons_work_when_their_message_is_not_known(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    unsaved = await form(world)
    unsaved.screen = unsaved.screen[:-1]
    await world.users.set_form(ANN, unsaved)

    await world.tap(ANN, CHANGE)
    await world.tap(ANN, BACK)
    await world.tap(ANN, SEND)

    assert len(await world.topic(ANN)) == 1
    assert world.chat(ANN)[-1] == EN.get("form_sent")


async def test_the_check_screen_is_remembered_message_by_message(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    world.expected_errors = ["[document] <b>TelegramNetworkError</b>: <code>HTTP Client says - check screen</code>"]
    original = world.telegram.on_SendMessage

    def no_buttons(bot: Any, method: SendMessage) -> Any:
        if method.reply_markup:
            raise TelegramNetworkError(method, "check screen")
        return original(bot, method)

    world.telegram.on_SendMessage = no_buttons  # type: ignore[method-assign]
    await world.say(ANN, "a")
    world.telegram.on_SendMessage = original  # type: ignore[method-assign]
    await world.say(ANN, "hello?")

    # The half that was shown is replaced, not doubled
    assert sum("A?\na" in text for text in world.chat(ANN)) == 1
    assert world.buttons(ANN) == [SEND, CHANGE, RESTART]


async def test_an_application_is_delivered_though_the_note_about_it_fails(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/survey")
    await world.say(ANN, "a")
    world.telegram.fail_next(EditMessageText, TelegramNetworkError(None, "sent"))  # type: ignore[arg-type]

    await world.tap(ANN, SEND)

    assert len(await world.topic(ANN)) == 1


async def test_a_new_questionnaire_is_not_taken_for_the_expired_one(world: World) -> None:
    await world.questionnaire("survey", "A?")
    await world.say(ANN, "/start")
    await world.say(ANN, "/survey")
    await make_old(world)
    # The topic is still being created when the person presses the button
    world.telegram.delays = [0.02]
    late = asyncio.create_task(world.say(ANN, "hello"))
    await asyncio.sleep(0.005)

    await asyncio.gather(late, world.tap(ANN, "About survey"))

    assert await world.topic(ANN) == ["hello"]
    assert not (await form(world)).expired((await form(world)).updated_at)
    assert not any(text.startswith(EN.get("form_expired")) for text in world.chat(ANN))


async def test_an_edit_of_an_expired_answer_is_not_swallowed(world: World) -> None:
    await world.questionnaire("survey", "A?", "B?")
    await world.say(ANN, "/survey")
    first = await world.say(ANN, "a")
    await make_old(world)

    await world.edit(ANN, first, "aa")

    assert world.chat(ANN)[-1] == EN.get("message_edited")
