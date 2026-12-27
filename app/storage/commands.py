import asyncio
import json
from dataclasses import asdict

from redis.asyncio import Redis

from .models import Choice, Command, Kind, Texts

COMMANDS = "commands"
LAST_ID = "commands:last_id"
# An admin who left the editor and writes later writes to the topic
WAITING_TTL = 60 * 60


def waiting_key(user_id: int) -> str:
    return f"editor:{user_id}"


# Commands made by admins, and what the editor waits for from each admin
class CommandStorage:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        # Two admins may change different parts of one command at the same time (one process)
        self.lock = asyncio.Lock()

    async def all(self) -> list[Command]:
        records = await self.redis.hvals(COMMANDS)
        return sorted((Command.from_record(json.loads(raw)) for raw in records), key=lambda command: int(command.id))

    async def visible(self) -> list[Command]:
        return [command for command in await self.all() if command.visible]

    async def get(self, command_id: str) -> Command | None:
        raw = await self.redis.hget(COMMANDS, command_id)
        return None if raw is None else Command.from_record(json.loads(raw))

    async def find(self, name: str) -> Command | None:
        return next((command for command in await self.all() if command.name == name), None)

    async def _save(self, command: Command) -> None:
        await self.redis.hset(COMMANDS, command.id, json.dumps(asdict(command)))

    # None: the name is taken
    async def create(self, name: str, kind: Kind) -> Command | None:
        async with self.lock:
            if await self.find(name):
                return None
            command = Command(id=str(await self.redis.incr(LAST_ID)), name=name, kind=kind)
            await self._save(command)
        return command

    # False: the name is taken, or the command is gone
    async def rename(self, command_id: str, name: str) -> bool:
        async with self.lock:
            command, other = await self.get(command_id), await self.find(name)
            if command is None or (other is not None and other.id != command_id):
                return False
            command.name = name
            await self._save(command)
        return True

    # `field`: description, title, text or questions; False: the command or the button is gone
    async def set_text(
        self, command_id: str, choice_id: str | None, field: str, language: str, value: str | list[str]
    ) -> bool:
        async with self.lock:
            command = await self.get(command_id)
            target = command if command is None or choice_id is None else command.choice(choice_id)
            if command is None or target is None:
                return False
            getattr(target, field)[language] = value
            await self._save(command)
        return True

    # False: people can't do without the last version; only an intro of a questionnaire is optional
    async def remove_text(self, command_id: str, choice_id: str | None, field: str, language: str) -> bool:
        async with self.lock:
            command = await self.get(command_id)
            target = command if command is None or choice_id is None else command.choice(choice_id)
            if command is None or target is None:
                return False
            versions, optional = getattr(target, field), field == "text" and target.kind is Kind.QUESTIONS
            if len(versions) < 2 and not optional:
                return False
            versions.pop(language, None)
            await self._save(command)
        return True

    async def add_choice(
        self,
        command_id: str,
        kind: Kind,
        title: Texts,
        *,
        text: Texts | None = None,
        questions: dict[str, list[str]] | None = None,
    ) -> Choice | None:
        async with self.lock:
            command = await self.get(command_id)
            if command is None:
                return None
            command.last_choice += 1
            choice = Choice(str(command.last_choice), kind, title, text or {}, questions or {})
            command.choices.append(choice)
            await self._save(command)
        return choice

    # False: people would see a chooser without buttons
    async def delete_choice(self, command_id: str, choice_id: str) -> bool:
        async with self.lock:
            command = await self.get(command_id)
            if command is None:
                return True
            command.choices = [choice for choice in command.choices if choice.id != choice_id]
            if command.visible and not command.choices:
                return False
            await self._save(command)
        return True

    # Returns what is missing: the command stays hidden then
    async def show(self, command_id: str) -> list[str]:
        return await self._set_visible(command_id, True)

    async def hide(self, command_id: str) -> None:
        await self._set_visible(command_id, False)

    async def _set_visible(self, command_id: str, visible: bool) -> list[str]:
        async with self.lock:
            command = await self.get(command_id)
            if command is None:
                return []
            if visible and (missing := command.missing()):
                return missing
            command.visible = visible
            await self._save(command)
        return []

    async def delete(self, command_id: str) -> None:
        async with self.lock:
            await self.redis.hdel(COMMANDS, command_id)

    async def wait_for(self, user_id: int, waiting: dict[str, str]) -> None:
        await self.redis.set(waiting_key(user_id), json.dumps(waiting), ex=WAITING_TTL)

    async def waiting(self, user_id: int) -> dict[str, str] | None:
        raw = await self.redis.get(waiting_key(user_id))
        return None if raw is None else json.loads(raw)

    async def stop_waiting(self, user_id: int) -> bool:
        return bool(await self.redis.delete(waiting_key(user_id)))
