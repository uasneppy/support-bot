from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import SetMyCommands

from app.bot.commands import set_private_menu
from app.storage import CommandStorage, Kind
from app.texts import TextMessage
from tests.telegram import FakeTelegram
from tests.world import ANN, BOHDAN, World

EN = TextMessage("en")


async def test_a_text_command_replies_and_stays_out_of_the_topic(world: World) -> None:
    await world.text_command("rules", "Be <b>kind</b>")

    await world.say(ANN, "/rules")
    await world.say(ANN, "/Rules@Support_Bot please")

    assert world.chat(ANN) == ["/rules", "Be <b>kind</b>", "/Rules@Support_Bot please", "Be <b>kind</b>"]
    assert await world.topic(ANN) == []


async def test_a_text_in_another_language_is_better_than_none(world: World) -> None:
    rules = await world.text_command("rules", "Правила", "uk")
    await world.say(ANN, "/rules")
    assert world.chat(ANN)[-1] == "Правила"

    await world.commands.set_text(rules.id, None, "text", "en", "Rules")
    await world.meet(BOHDAN, "uk")
    await world.say(ANN, "/rules")
    await world.say(BOHDAN, "/rules")
    assert world.chat(ANN)[-1] == "Rules"
    assert world.chat(BOHDAN)[-1] == "Правила"


async def test_unknown_and_hidden_commands_go_to_the_topic(world: World) -> None:
    rules = await world.text_command("rules")
    await world.commands.hide(rules.id)

    await world.say(ANN, "/rules")
    await world.say(ANN, "/nothing")
    await world.say(ANN, "hello")

    assert await world.topic(ANN) == ["/rules", "/nothing", "hello"]


async def chooser(world: World) -> tuple[str, str]:
    join = await world.commands.create("join", Kind.CHOOSER)
    assert join is not None
    await world.commands.set_text(join.id, None, "text", "en", "Which chat?")
    furry = await world.commands.add_choice(join.id, Kind.TEXT, {"en": "🐾 Furry"}, text={"en": "Come in"})
    await world.commands.add_choice(join.id, Kind.TEXT, {"en": "🎨 Art"}, text={"en": "Draw"})
    assert furry is not None
    await world.publish(join)
    return join.id, furry.id


async def test_a_chooser_shows_its_buttons(world: World) -> None:
    await chooser(world)

    await world.say(ANN, "/join")
    assert world.chat(ANN)[-1] == "Which chat?"
    assert world.buttons(ANN) == ["🐾 Furry", "🎨 Art"]

    await world.tap(ANN, "🎨 Art")
    assert world.chat(ANN) == ["/join", "Which chat?", "Draw"]


async def test_old_buttons(world: World) -> None:
    join_id, furry_id = await chooser(world)
    await world.say(ANN, "/join")

    await world.commands.delete_choice(join_id, furry_id)
    await world.tap(ANN, "🐾 Furry")
    await world.commands.hide(join_id)
    await world.tap(ANN, "🎨 Art")
    await world.commands.delete(join_id)
    await world.tap(ANN, "🎨 Art")

    assert world.telegram.alerts == [EN.get("command_unavailable")] * 3
    assert world.chat(ANN) == ["/join", "Which chat?"]


async def test_the_start_screen_offers_the_commands(world: World) -> None:
    await world.say(ANN, "/start")
    assert world.buttons(ANN) == []

    await chooser(world)
    for number in range(11):
        await world.text_command(f"text{number}", f"Text {number}")
    await world.say(ANN, "/start")

    assert world.buttons(ANN) == ["About join", *(f"About text{number}" for number in range(9))]
    await world.tap(ANN, "About text0")
    assert world.chat(ANN)[-1] == "Text 0"


async def test_the_captcha_comes_first(world: World) -> None:
    await chooser(world)
    await world.meet(BOHDAN, verified=False)

    await world.say(BOHDAN, "/join")
    assert world.chat(BOHDAN) == [f"[photo] {EN.get('captcha')}"]

    captcha = await world.users.get_captcha(BOHDAN)
    assert captcha is not None
    await world.say(BOHDAN, captcha[0])
    assert world.buttons(BOHDAN) == ["About join"]


async def test_the_menu_has_the_visible_commands(world: World, bot: Bot, commands: CommandStorage) -> None:
    await chooser(world)
    hidden = await world.text_command("rules")
    await commands.hide(hidden.id)

    await set_private_menu(bot, commands)

    names = ["start", "join", "delete", "language"]
    assert world.telegram.menus == {("all_private_chats", None): names, ("all_private_chats", "uk"): names}


async def test_a_menu_that_telegram_does_not_take_breaks_nothing(
    telegram: FakeTelegram, bot: Bot, commands: CommandStorage
) -> None:
    telegram.fail_next(SetMyCommands, TelegramNetworkError(SetMyCommands(commands=[]), "down"))
    await set_private_menu(bot, commands)
