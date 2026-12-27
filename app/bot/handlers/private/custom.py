from aiogram import F, Router, flags
from aiogram.filters import MagicData
from aiogram.types import CallbackQuery

from app.bot import forms
from app.bot.chats.topic import is_group_admin
from app.bot.forms import FormCallback
from app.bot.manager import Manager, answer_call
from app.bot.run import RunCallback, run
from app.storage import UserData

# Buttons of the commands made by admins
router = Router()
router.callback_query.filter(MagicData(~F.user_data.is_banned), MagicData(F.user_data.is_verified))


@router.callback_query(RunCallback.filter())
@flags.rate_limit(1)
async def handler(call: CallbackQuery, callback_data: RunCallback, manager: Manager) -> None:
    command = await manager.commands.get(callback_data.command)
    choice = command.choice(callback_data.choice) if command else None
    if command and not command.visible and callback_data.preview:
        hidden = not await is_group_admin(manager.bot, manager.config, manager.user.id)
    else:
        hidden = command is None or not command.visible
    # Changed after the message with the button was sent
    if command is None or hidden or (callback_data.choice and choice is None):
        await answer_call(call, manager.text_message.get("command_unavailable"))
        return
    await answer_call(call)
    # The next message answers what the button asks, not what the editor asked before
    await manager.commands.stop_waiting(manager.user.id)
    await run(manager, command, choice, callback_data.preview)


@router.callback_query(FormCallback.filter())
@flags.rate_limit(1)
async def handler(call: CallbackQuery, callback_data: FormCallback, manager: Manager, user_data: UserData) -> None:
    await manager.commands.stop_waiting(manager.user.id)
    await forms.press(manager, user_data, call, callback_data)
