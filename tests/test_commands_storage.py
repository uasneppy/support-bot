from fakeredis import FakeAsyncRedis

from app.storage import Command, CommandStorage, Kind, localized


async def new(commands: CommandStorage, name: str, kind: Kind = Kind.TEXT) -> Command:
    command = await commands.create(name, kind)
    assert command is not None
    return command


async def test_commands_keep_the_order_of_creation(commands: CommandStorage) -> None:
    await new(commands, "join")
    rules = await new(commands, "rules")

    assert [command.name for command in await commands.all()] == ["join", "rules"]
    found = await commands.find("rules")
    assert found is not None
    assert found.id == rules.id
    assert await commands.find("nothing") is None


async def test_a_name_is_used_once(commands: CommandStorage) -> None:
    await new(commands, "join")
    rules = await new(commands, "rules")

    assert await commands.create("join", Kind.TEXT) is None
    assert await commands.rename(rules.id, "join") is False
    assert await commands.rename(rules.id, "rules") is True
    assert await commands.rename(rules.id, "about") is True
    assert await commands.find("rules") is None


async def test_a_command_is_shown_only_with_content(commands: CommandStorage) -> None:
    rules = await new(commands, "rules")
    assert await commands.show(rules.id) == ["description", "text"]
    assert await commands.visible() == []

    await commands.set_text(rules.id, None, "description", "en", "Our rules")
    await commands.set_text(rules.id, None, "text", "en", "Be <b>kind</b>")

    assert await commands.show(rules.id) == []
    [shown] = await commands.visible()
    assert shown.text == {"en": "Be <b>kind</b>"}
    await commands.hide(rules.id)
    assert await commands.visible() == []


async def test_each_kind_needs_its_own_content(commands: CommandStorage) -> None:
    survey = await new(commands, "survey", Kind.QUESTIONS)
    join = await new(commands, "join", Kind.CHOOSER)

    assert await commands.show(survey.id) == ["description", "questions"]
    assert await commands.show(join.id) == ["description", "text", "choices"]


async def test_buttons(commands: CommandStorage) -> None:
    join = await new(commands, "join", Kind.CHOOSER)

    art = await commands.add_choice(join.id, Kind.QUESTIONS, {"en": "Art"}, questions={"en": ["Age?", "City?"]})
    assert art is not None
    assert await commands.set_text(join.id, art.id, "title", "uk", "Мистецтво") is True
    assert await commands.set_text(join.id, "99", "title", "uk", "Мистецтво") is False
    assert await commands.set_text("99", None, "text", "uk", "Текст") is False

    stored = await commands.get(join.id)
    assert stored is not None
    choice = stored.choice(art.id)
    assert choice is not None
    assert choice.title == {"en": "Art", "uk": "Мистецтво"}
    assert choice.questions == {"en": ["Age?", "City?"]}


async def test_ids_are_not_used_again(commands: CommandStorage) -> None:
    join = await new(commands, "join", Kind.CHOOSER)
    first = await commands.add_choice(join.id, Kind.TEXT, {"en": "A"}, text={"en": "a"})
    assert first is not None
    await commands.delete_choice(join.id, first.id)
    second = await commands.add_choice(join.id, Kind.TEXT, {"en": "B"}, text={"en": "b"})
    assert second is not None
    assert second.id != first.id

    await commands.delete(join.id)
    assert await commands.get(join.id) is None
    assert (await new(commands, "join")).id != join.id


async def test_a_visible_chooser_keeps_its_last_button(commands: CommandStorage) -> None:
    join = await new(commands, "join", Kind.CHOOSER)
    await commands.set_text(join.id, None, "description", "en", "Join")
    await commands.set_text(join.id, None, "text", "en", "Which chat?")
    choice = await commands.add_choice(join.id, Kind.TEXT, {"en": "A"}, text={"en": "a"})
    assert choice is not None
    assert await commands.show(join.id) == []

    assert await commands.delete_choice(join.id, choice.id) is False
    await commands.hide(join.id)
    assert await commands.delete_choice(join.id, choice.id) is True


async def test_the_editor_waits_for_an_hour(commands: CommandStorage, redis: FakeAsyncRedis) -> None:
    await commands.wait_for(7, {"for": "name"})

    assert await commands.waiting(7) == {"for": "name"}
    assert await commands.waiting(8) is None
    assert await redis.ttl("editor:7") == 3600
    assert await commands.stop_waiting(7) is True
    assert await commands.stop_waiting(7) is False
    assert await commands.waiting(7) is None


def test_localized() -> None:
    assert localized({"en": "a", "uk": "а"}, "uk") == "а"
    assert localized({"en": "a", "uk": "а"}, "de") == "a"
    assert localized({"uk": "а"}, "en") == "а"
    assert localized({}, "en") is None
