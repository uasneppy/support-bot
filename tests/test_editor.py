import asyncio

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import AnswerCallbackQuery, GetChatMember
from aiogram.types import MessageEntity

from app.storage import Command, Kind
from app.texts import TextMessage
from tests.telegram import GROUP_ID
from tests.world import ANN, BOHDAN, World

EN, UK = TextMessage("en"), TextMessage("uk")


def t(code: str) -> str:
    return EN.get(f"editor_{code}")


# Ann is an admin of the group, Bohdan is not
@pytest.fixture(autouse=True)
async def people(world: World) -> None:
    world.telegram.admins.add(ANN)
    await world.meet(BOHDAN)


async def command(world: World, name: str) -> Command:
    result = await world.commands.find(name)
    assert result is not None
    return result


async def open_command(world: World, name: str) -> None:
    await world.say(ANN, "/commands")
    [title] = [title for title in world.buttons(ANN) if title.startswith(f"/{name} ")]
    await world.tap(ANN, title)


async def create(world: World, name: str, kind: str, *texts: str) -> None:
    await world.say(ANN, "/commands")
    await world.tap(ANN, t("button_new"))
    await world.say(ANN, name)
    await world.tap(ANN, t(f"do_{kind}"))
    for text in texts:
        await world.say(ANN, text)


async def add_button(world: World, title: str, kind: str, content: str) -> None:
    await world.tap(ANN, t("button_add"))
    await world.say(ANN, title)
    await world.tap(ANN, t(f"do_{kind}"))
    await world.say(ANN, content)


async def test_only_admins_of_the_group_open_the_editor(world: World) -> None:
    await world.say(BOHDAN, "/commands")
    assert await world.topic(BOHDAN) == ["/commands"]

    await world.say(ANN, "/commands")
    assert world.chat(ANN)[-1] == t("empty")
    assert await world.topic(ANN) == []


async def test_a_former_admin_changes_nothing(world: World) -> None:
    await world.text_command("rules")
    await open_command(world, "rules")
    await world.tap(ANN, t("button_rename"))
    world.telegram.admins.clear()

    await world.say(ANN, "about")
    assert await world.topic(ANN) == ["about"]
    await world.tap(ANN, t("button_cancel"))

    assert world.telegram.alerts == [t("denied")]
    assert (await command(world, "rules")).visible


async def test_no_answer_about_the_rights_is_a_no(world: World) -> None:
    await world.text_command("rules")
    await open_command(world, "rules")
    world.telegram.fail_next(GetChatMember, TelegramNetworkError(None, "down"))  # type: ignore[arg-type]

    await world.tap(ANN, t("button_hide"))

    assert world.telegram.alerts == [t("denied")]
    assert (await command(world, "rules")).visible


async def test_a_text_command_from_nothing(world: World) -> None:
    await create(world, "/Rules", "text")
    bold = MessageEntity(type="bold", offset=3, length=4)
    await world.say(ANN, "Be kind <3", entities=[bold])
    await world.say(ANN, "Our\nrules")

    await world.say(BOHDAN, "/rules")
    assert await world.topic(BOHDAN) == ["/rules"]
    assert ("all_private_chats", None) not in world.telegram.menus

    await world.tap(ANN, t("button_show"))
    await world.say(BOHDAN, "/rules")
    assert world.chat(BOHDAN)[-1] == "Be <b>kind</b> &lt;3"
    assert world.telegram.menus["all_private_chats", None] == ["start", "rules", "delete", "language"]
    assert (await command(world, "rules")).description == {"en": "Our rules"}
    assert await world.topic(ANN) == []

    await world.tap(ANN, t("button_hide"))
    assert world.telegram.menus["all_private_chats", None] == ["start", "delete", "language"]


async def test_a_chooser_with_questionnaires(world: World) -> None:
    await create(world, "join", "chooser", "Which chat?", "Join a chat")
    await world.tap(ANN, t("button_show"))
    assert t("missing_choices") in world.telegram.alerts[-1]

    await world.tap(ANN, t("button_choices"))
    await add_button(world, "🐾 Furry", "questions", "1. Fursona?\n2. City?")
    await add_button(world, "🎨 <R&D>", "text", "Closed for now")
    await world.tap(ANN, t("button_back"))
    await world.tap(ANN, t("button_show"))

    await world.say(BOHDAN, "/join")
    assert world.buttons(BOHDAN) == ["🐾 Furry", "🎨 <R&D>"]
    await world.tap(BOHDAN, "🎨 <R&D>")
    assert world.chat(BOHDAN)[-1] == "Closed for now"
    await world.tap(BOHDAN, "🐾 Furry")
    form = await world.users.get_form(BOHDAN)
    assert form is not None
    assert form.questions == ["Fursona?", "City?"]


async def test_special_characters_are_shown_as_they_are(world: World) -> None:
    await create(world, "join", "chooser", "A < B & C?", "<Join> & go")
    await world.tap(ANN, t("button_choices"))
    await add_button(world, "<R&D>", "questions", "a < b?")
    await world.tap(ANN, "<R&D>")
    assert "&lt;R&amp;D&gt;" in world.chat(ANN)[-1]
    await world.tap(ANN, t("button_back"))
    await world.tap(ANN, t("button_back"))
    assert "&lt;Join&gt; &amp; go" in world.chat(ANN)[-1]
    await world.tap(ANN, t("button_show"))

    await world.say(BOHDAN, "/join")
    await world.tap(BOHDAN, "<R&D>")
    await world.say(BOHDAN, "yes")
    await world.tap(BOHDAN, EN.get("form_send"))
    [post] = await world.topic(BOHDAN)
    assert "&lt;R&amp;D&gt;" in post
    assert "a &lt; b?\nyes" in post


async def test_what_the_bot_does_not_accept(world: World) -> None:
    await world.text_command("rules")
    await world.say(ANN, "/commands")
    await world.tap(ANN, t("button_new"))
    for name, error in (
        ("Привіт", t("bad_name")),
        ("a" * 33, t("bad_name")),
        ("two words", t("bad_name")),
        ("start", t("name_reserved").format(name="start")),
        ("/Rules", t("name_taken").format(name="rules")),
    ):
        await world.say(ANN, name)
        assert world.chat(ANN)[-1] == error
    await world.send_photos(ANN, "one")
    assert world.chat(ANN)[-1] == t("text_only")
    await world.send_photos(ANN, "one", "two")
    assert world.chat(ANN)[-1] == t("text_only")
    # And still waits for a good one
    await world.say(ANN, "survey")
    await world.say(ANN, "questions, please")
    assert world.chat(ANN)[-1] == t("use_buttons")

    await world.tap(ANN, t("do_questions"))
    await world.say(ANN, "\n".join(["A?"] * 31))
    assert world.chat(ANN)[-1] == t("too_many_questions").format(limit=30)
    await world.say(ANN, "A?\n" + "b" * 1001)
    assert world.chat(ANN)[-1] == t("long_question").format(number=2, limit=1000)
    # Fits into a message, but not together with the numbers
    await world.say(ANN, "\n".join(["q" * 1000] * 4 + ["q" * 90]))
    assert world.chat(ANN)[-1] == t("too_long").format(limit=4096)
    await world.say(ANN, "1.")
    assert world.chat(ANN)[-1] == t("no_questions")
    await world.say(ANN, "A?")
    await world.say(ANN, "d" * 257)
    assert world.chat(ANN)[-1] == t("too_long").format(limit=256)
    await world.say(ANN, "d" * 256)
    assert (await command(world, "survey")).missing() == []
    assert await world.topic(ANN) == []


async def test_a_long_title_and_too_many_buttons(world: World) -> None:
    join = await world.join()
    await open_command(world, "join")
    await world.tap(ANN, t("button_choices"))
    await world.tap(ANN, t("button_add"))
    await world.say(ANN, "t" * 65)
    assert world.chat(ANN)[-1] == t("too_long").format(limit=64)

    for number in range(18):
        await world.commands.add_choice(join.id, Kind.TEXT, {"en": str(number)}, text={"en": "a"})
    await world.tap(ANN, t("button_cancel"))
    await world.tap(ANN, t("button_add"))
    assert world.telegram.alerts == [t("too_many").format(limit=20)]


async def test_fifty_commands(world: World) -> None:
    for number in range(50):
        await world.text_command(f"c{number}")
    await world.say(ANN, "/commands")
    assert len(world.buttons(ANN)) == 51

    await world.tap(ANN, t("button_new"))

    assert world.telegram.alerts == [t("too_many").format(limit=50)]


async def test_a_visible_chooser_keeps_a_button(world: World) -> None:
    await world.join()
    await open_command(world, "join")
    await world.tap(ANN, t("button_choices"))
    await world.tap(ANN, "🐾 Furry")
    await world.tap(ANN, t("button_delete"))
    assert len((await command(world, "join")).choices) == 2
    await world.tap(ANN, t("button_delete"))
    assert len((await command(world, "join")).choices) == 1

    await world.tap(ANN, "🎨 Art")
    await world.tap(ANN, t("button_delete"))
    await world.tap(ANN, t("button_delete"))

    assert world.telegram.alerts == [t("last_button")]
    assert len((await command(world, "join")).choices) == 1


async def test_deleting_a_command(world: World) -> None:
    await world.text_command("rules")
    await open_command(world, "rules")

    await world.tap(ANN, t("button_delete"))
    assert world.chat(ANN)[-1] == t("delete_command").format(name="rules")
    await world.tap(ANN, t("button_back"))
    assert await world.commands.find("rules") is not None
    await world.tap(ANN, t("button_delete"))
    await world.tap(ANN, t("button_delete"))

    assert await world.commands.find("rules") is None
    assert world.chat(ANN)[-1] == t("empty")
    assert world.telegram.menus["all_private_chats", None] == ["start", "delete", "language"]


async def test_the_shown_questions_can_be_sent_back(world: World) -> None:
    await create(world, "survey", "questions")
    bold = MessageEntity(type="bold", offset=0, length=3)
    await world.say(ANN, "Age 😀?\nCity?", entities=[bold])
    await world.say(ANN, "A survey")
    before = (await command(world, "survey")).questions
    assert before == {"en": ["<b>Age</b> 😀?", "City?"]}

    await world.tap(ANN, t("button_questions"))
    await world.tap(ANN, f"✓ {EN.get('language')}")
    shown = world.chat(ANN)[-2]
    assert shown == "1. <b>Age</b> 😀?\n2. City?"
    await world.say(ANN, "1. Age 😀?\n2. City?", entities=[MessageEntity(type="bold", offset=3, length=3)])

    assert (await command(world, "survey")).questions == before


async def test_a_second_language(world: World) -> None:
    await world.text_command("rules", "Rules")
    await world.users.patch_user(BOHDAN, language_code="uk")
    await open_command(world, "rules")
    await world.tap(ANN, t("button_text"))
    assert f"✓ {EN.get('language')}" in world.buttons(ANN)

    await world.tap(ANN, UK.get("language"))
    await world.say(ANN, "Правила")
    await world.say(BOHDAN, "/rules")
    await world.say(ANN, "/rules")
    assert (world.chat(BOHDAN)[-1], world.chat(ANN)[-1]) == ("Правила", "Rules")

    await open_command(world, "rules")
    await world.tap(ANN, t("button_text"))
    await world.tap(ANN, f"✓ {UK.get('language')}")
    await world.tap(ANN, t("button_remove"))
    await world.say(BOHDAN, "/rules")
    assert world.chat(BOHDAN)[-1] == "Rules"
    # The only version stays
    await world.tap(ANN, t("button_text"))
    await world.tap(ANN, f"✓ {EN.get('language')}")
    assert t("button_remove") not in world.buttons(ANN)


async def test_an_intro_can_be_removed(world: World) -> None:
    await world.questionnaire("survey", "A?", intro="Hello")
    await open_command(world, "survey")
    await world.tap(ANN, t("button_intro"))
    await world.tap(ANN, f"✓ {EN.get('language')}")

    await world.tap(ANN, t("button_remove"))

    assert (await command(world, "survey")).text == {}


async def test_renaming(world: World) -> None:
    await world.text_command("rules", "Rules")
    await open_command(world, "rules")
    await world.tap(ANN, t("button_rename"))
    await world.say(ANN, "about")

    assert world.telegram.menus["all_private_chats", None] == ["start", "about", "delete", "language"]
    await world.say(BOHDAN, "/about")
    assert world.chat(BOHDAN)[-1] == "Rules"


async def test_the_editor_stops_waiting(world: World) -> None:
    await world.text_command("rules", "Rules")

    async def wait() -> None:
        await open_command(world, "rules")
        await world.tap(ANN, t("button_description"))
        await world.tap(ANN, f"✓ {EN.get('language')}")

    await wait()
    await world.tap(ANN, t("button_cancel"))
    await world.say(ANN, "after cancel")
    for text in ("/start", "/language", "/rules", "/nothing"):
        await wait()
        await world.say(ANN, text)
        await world.say(ANN, f"after {text}")
    await wait()
    await world.say(ANN, "/cancel")
    assert world.chat(ANN)[-1] == t("cancelled")
    await world.say(ANN, "after /cancel")
    await wait()
    await world.users.redis.delete(f"editor:{ANN}")
    await world.say(ANN, "after an hour")

    assert await world.topic(ANN) == [
        "after cancel",
        "after /start",
        "after /language",
        "after /rules",
        "/nothing",
        "after /nothing",
        "after /cancel",
        "after an hour",
    ]
    assert (await command(world, "rules")).description == {"en": "About rules"}


async def test_a_preview_goes_nowhere(world: World) -> None:
    join = await world.join()
    await world.commands.hide(join.id)
    await open_command(world, "join")

    await world.tap(ANN, t("button_preview"))
    assert world.chat(ANN)[-1] == "Which chat?"
    await world.tap(ANN, "🐾 Furry")
    await world.say(ANN, "fox")
    await world.tap(ANN, EN.get("form_restart"))
    await world.say(ANN, "wolf")
    assert "wolf" in world.chat(ANN)[-2]
    await world.tap(ANN, EN.get("form_send"))

    assert world.chat(ANN)[-1] == EN.get("form_preview_sent")
    assert await world.users.get_form(ANN) is None
    assert world.telegram.texts(GROUP_ID) == []


async def test_a_preview_in_a_chosen_language(world: World) -> None:
    rules = await world.text_command("rules", "Rules")
    await world.commands.set_text(rules.id, None, "text", "uk", "Правила")
    await open_command(world, "rules")

    await world.tap(ANN, t("button_preview"))
    await world.tap(ANN, f"✓ {UK.get('language')}")

    assert world.chat(ANN)[-1] == "Правила"


async def test_a_preview_needs_content(world: World) -> None:
    await create(world, "join", "chooser", "Which chat?")
    await open_command(world, "join")

    await world.tap(ANN, t("button_preview"))

    assert t("missing_choices") in world.telegram.alerts[-1]
    assert t("missing_description") not in world.telegram.alerts[-1]


async def test_preview_buttons_are_for_admins(world: World) -> None:
    join = await world.join()
    await world.commands.hide(join.id)
    await open_command(world, "join")
    await world.tap(ANN, t("button_preview"))
    world.telegram.admins.clear()

    await world.tap(ANN, "🐾 Furry")

    assert world.telegram.alerts == [EN.get("command_unavailable")]


async def test_a_command_deleted_by_another_admin(world: World) -> None:
    rules = await world.text_command("rules")
    await world.text_command("about")
    await open_command(world, "rules")
    await world.commands.delete(rules.id)
    await world.tap(ANN, t("button_hide"))
    assert world.telegram.alerts == [t("gone")]
    assert world.chat(ANN)[-1] == t("list")

    about = await command(world, "about")
    await open_command(world, "about")
    await world.tap(ANN, t("button_rename"))
    await world.commands.delete(about.id)
    await world.say(ANN, "other")
    assert t("gone") in world.chat(ANN)
    assert world.chat(ANN)[-1] == t("empty")


async def test_the_editor_is_one_message(world: World) -> None:
    await world.text_command("rules")
    await world.say(ANN, "/commands")
    messages = len(world.chat(ANN))

    await world.tap(ANN, world.buttons(ANN)[0])
    await world.tap(ANN, t("button_rename"))
    assert len(world.chat(ANN)) == messages
    await world.say(ANN, "about")

    # The admin's message, and the screen moved under it
    assert len(world.chat(ANN)) == messages + 1
    assert "/about" in world.chat(ANN)[-1]


async def test_a_long_text_does_not_break_its_screen(world: World) -> None:
    await create(world, "rules", "text", "&" * 4096, "Rules")
    assert "/rules" in world.chat(ANN)[-1]

    await world.tap(ANN, t("button_text"))
    await world.tap(ANN, f"✓ {EN.get('language')}")
    assert "&amp;" * 4096 in world.chat(ANN)


async def test_two_admins_change_different_parts(world: World) -> None:
    world.telegram.admins.add(BOHDAN)
    await world.text_command("rules", "Old")
    for admin, button in ((ANN, "button_text"), (BOHDAN, "button_description")):
        await world.say(admin, "/commands")
        await world.tap(admin, world.buttons(admin)[0])
        await world.tap(admin, t(button))
        await world.tap(admin, f"✓ {EN.get('language')}")

    await asyncio.gather(world.say(ANN, "New"), world.say(BOHDAN, "New description"))

    rules = await command(world, "rules")
    assert (rules.text, rules.description) == ({"en": "New"}, {"en": "New description"})


@pytest.mark.parametrize("at_once", [True, False])
async def test_the_kind_is_pressed_twice(world: World, at_once: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    create = world.commands.create

    # The second press comes before the first one has asked its question
    async def slow(name: str, kind: Kind) -> Command | None:
        created = await create(name, kind)
        await asyncio.sleep(0.01)
        return created

    monkeypatch.setattr(world.commands, "create", slow)

    async def twice(title: str) -> None:
        button = world.button(ANN, title)
        if at_once:
            await asyncio.gather(world.press(ANN, *button), world.press(ANN, *button))
            return
        await world.press(ANN, *button)
        await world.press(ANN, *button)

    await world.say(ANN, "/commands")
    await world.tap(ANN, t("button_new"))
    await world.say(ANN, "join")
    await twice(t("do_chooser"))
    await world.say(ANN, "Which chat?")
    await world.say(ANN, "Join a chat")
    await world.tap(ANN, t("button_choices"))
    await world.tap(ANN, t("button_add"))
    await world.say(ANN, "Art")
    await twice(t("do_text"))
    await world.say(ANN, "Closed for now")

    join = await command(world, "join")
    assert join.text == {"en": "Which chat?"}
    assert [(choice.title, choice.text) for choice in join.choices] == [({"en": "Art"}, {"en": "Closed for now"})]
    assert world.telegram.alerts == []
    assert await world.topic(ANN) == []


async def test_a_pop_up_leaves_the_question_open(world: World) -> None:
    await create(world, "join", "chooser", "Which chat?", "Join a chat")
    show = world.button(ANN, t("button_show"))
    await world.tap(ANN, t("button_rename"))

    await world.press(ANN, *show)
    assert t("missing_choices") in world.telegram.alerts[-1]
    await world.say(ANN, "enter")

    assert await world.commands.find("enter") is not None


async def test_a_question_goes_away_with_its_screen(world: World) -> None:
    rules = await world.text_command("rules")
    await world.text_command("about")
    await open_command(world, "rules")
    old = world.button(ANN, t("button_hide"))
    await world.tap(ANN, t("button_back"))
    await world.tap(ANN, "/about · " + t("kind_text"))
    await world.tap(ANN, t("button_rename"))
    await world.commands.delete(rules.id)

    await world.press(ANN, *old)
    assert world.telegram.alerts == [t("gone")]
    assert world.chat(ANN)[-1] == t("list")
    await world.say(ANN, "hello")

    assert await world.topic(ANN) == ["hello"]
    assert await world.commands.find("about") is not None


async def test_an_answer_goes_to_the_latest_question(world: World) -> None:
    await world.text_command("rules", "Be kind")
    await world.questionnaire("survey", "City?", "Works?")
    await world.say(ANN, "/start")
    start = world.button(ANN, "About survey")

    async def wait() -> None:
        await open_command(world, "rules")
        await world.tap(ANN, t("button_text"))
        await world.tap(ANN, f"✓ {EN.get('language')}")

    await wait()
    await world.press(ANN, *start)
    await world.send_photos(ANN, "one")
    button = world.button(ANN, EN.get("form_next"))
    await wait()
    await world.press(ANN, *button)
    await world.say(ANN, "None yet")

    assert (await command(world, "rules")).text == {"en": "Be kind"}
    form = await world.users.get_form(ANN)
    assert form is not None
    assert form.at_check


async def test_the_editor_redraws_after_an_old_press(world: World) -> None:
    await world.say(ANN, "/commands")
    too_old = TelegramBadRequest(None, "Bad Request: query is too old")  # type: ignore[arg-type]
    world.telegram.fail_next(AnswerCallbackQuery, too_old)

    await world.tap(ANN, t("button_new"))

    assert world.chat(ANN)[-1] == t("ask_name")
