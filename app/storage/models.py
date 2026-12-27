from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Self

from app.texts import DEFAULT_LANGUAGE


# Stored as JSON: a new field needs a default that reads old records right, renaming or removing one breaks them
@dataclass
class UserData:
    message_thread_id: int | None
    message_silent_id: int | None
    message_silent_mode: bool

    id: int
    full_name: str
    username: str | None
    created_at: str
    state: str = "member"
    is_banned: bool = False
    language_code: str | None = None
    group_id: int | None = None
    is_verified: bool = True

    @property
    def url(self) -> str:
        if self.username and self.username != "-":
            return f"https://t.me/{self.username[1:]}"
        return f"tg://user?id={self.id}"

    # A topic counts only in the group the bot works with now
    def has_topic(self, group_id: int) -> bool:
        return self.message_thread_id is not None and self.group_id == group_id


# Language code -> text: HTML for a reply and for questions, plain text for a title and for a description
Texts = dict[str, str]


# The person's language, or the default one, or any that is filled in
def localized[T](values: dict[str, T], language: str) -> T | None:
    for code in (language, DEFAULT_LANGUAGE):
        if code in values:
            return values[code]
    return next(iter(values.values()), None)


class Kind(StrEnum):
    TEXT = "text"
    QUESTIONS = "questions"
    CHOOSER = "chooser"


# A button of a chooser: always complete, it is stored together with its content
@dataclass
class Choice:
    id: str
    kind: Kind
    title: Texts = field(default_factory=dict)
    text: Texts = field(default_factory=dict)
    questions: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Command:
    id: str
    name: str
    kind: Kind
    visible: bool = False
    # IDs are not used again: a button of an old message must not open something else
    last_choice: int = 0
    description: Texts = field(default_factory=dict)
    text: Texts = field(default_factory=dict)
    questions: dict[str, list[str]] = field(default_factory=dict)
    choices: list[Choice] = field(default_factory=list)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Self:
        choices = [Choice(**{**choice, "kind": Kind(choice["kind"])}) for choice in record["choices"]]
        return cls(**{**record, "kind": Kind(record["kind"]), "choices": choices})

    def choice(self, choice_id: str) -> Choice | None:
        return next((choice for choice in self.choices if choice.id == choice_id), None)

    # What people can't do without; the intro of a questionnaire is optional
    def missing(self) -> list[str]:
        needed: dict[str, Any] = {"description": self.description}
        if self.kind is Kind.QUESTIONS:
            needed["questions"] = self.questions
        else:
            needed["text"] = self.text
        if self.kind is Kind.CHOOSER:
            needed["choices"] = self.choices
        return [name for name, value in needed.items() if not value]
