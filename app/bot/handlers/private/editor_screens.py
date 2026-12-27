from html import escape
from typing import NamedTuple

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton as Button
from aiogram.types import InlineKeyboardMarkup as Markup

from app.bot.rich import excerpt
from app.storage import Choice, Command, Kind, localized
from app.texts import SUPPORTED_LANGUAGES, TextMessage


class EditorCallback(CallbackData, prefix="ed"):
    action: str
    command: str = ""
    choice: str = ""
    # What is edited: description, title, text or questions
    field: str = ""
    # A language or a kind
    value: str = ""


class Screen(NamedTuple):
    text: str
    markup: Markup


class Screens:
    def __init__(self, texts: TextMessage) -> None:
        self.language = texts.language_code
        self.texts = texts

    def get(self, code: str) -> str:
        return self.texts.get(f"editor_{code}")

    def button(self, code: str, action: str, **data: str) -> Button:
        return Button(text=self.get(code), callback_data=EditorCallback(action=action, **data).pack())

    # Back to where the thing being edited is shown
    def back(self, code: str, command_id: str = "", choice_id: str = "") -> Button:
        action = "choice" if choice_id else "open" if command_id else "list"
        return self.button(code, action, command=command_id, choice=choice_id)

    def kind(self, item: Command | Choice) -> str:
        return self.get(f"kind_{item.kind}")

    def state(self, command: Command) -> str:
        return self.get("visible" if command.visible else "hidden")

    # An intro is the text of a questionnaire
    @staticmethod
    def text_code(item: Command | Choice) -> str:
        return "intro" if item.kind is Kind.QUESTIONS else "text"

    def content(self, item: Command | Choice) -> str:
        text = localized(item.text, self.language)
        shown = excerpt(text) if text else self.texts.get("value_none")
        result = [self.get(f"content_{self.text_code(item)}").format(text=shown)]
        if item.kind is Kind.QUESTIONS:
            questions = localized(item.questions, self.language) or []
            result.append(self.get("content_questions").format(count=len(questions)))
        if isinstance(item, Command) and item.kind is Kind.CHOOSER:
            result.append(self.get("content_choices").format(count=len(item.choices)))
            for choice in item.choices:
                title = escape(localized(choice.title, self.language) or "")
                result.append(f"  {title} → {self.kind(choice)}")
        return "\n".join(result)

    def registry(self, commands: list[Command]) -> Screen:
        rows = []
        for command in commands:
            title = f"/{command.name} · {self.kind(command)}"
            if not command.visible:
                title += f" · {self.get('hidden')}"
            data = EditorCallback(action="open", command=command.id).pack()
            rows.append([Button(text=title, callback_data=data)])
        rows.append([self.button("button_new", "new")])
        return Screen(self.get("list" if commands else "empty"), Markup(inline_keyboard=rows))

    def command(self, command: Command) -> Screen:
        description = localized(command.description, self.language)
        text = self.get("command").format(
            name=command.name,
            kind=self.kind(command),
            state=self.state(command),
            description=escape(description) if description else self.texts.get("value_none"),
            content=self.content(command),
        )
        rows = [self.content_buttons(command, command.id)]
        if command.kind is Kind.CHOOSER:
            rows[0].append(self.button("button_choices", "choices", command=command.id))
        rows += [
            [
                self.button("button_description", "edit", command=command.id, field="description"),
                self.button("button_rename", "rename", command=command.id),
            ],
            [
                self.button("button_preview", "preview", command=command.id),
                self.button("button_hide", "hide", command=command.id)
                if command.visible
                else self.button("button_show", "show", command=command.id),
            ],
            [
                self.button("button_delete", "delete", command=command.id),
                self.back("button_back"),
            ],
        ]
        return Screen(text, Markup(inline_keyboard=rows))

    def content_buttons(self, item: Command | Choice, command_id: str, choice_id: str = "") -> list[Button]:
        data = {"command": command_id, "choice": choice_id}
        buttons = [self.button(f"button_{self.text_code(item)}", "edit", field="text", **data)]
        if item.kind is Kind.QUESTIONS:
            buttons.insert(0, self.button("button_questions", "edit", field="questions", **data))
        return buttons

    def choices(self, command: Command) -> Screen:
        rows = [
            [
                Button(
                    text=localized(choice.title, self.language) or "",
                    callback_data=EditorCallback(action="choice", command=command.id, choice=choice.id).pack(),
                )
            ]
            for choice in command.choices
        ]
        rows.append([self.button("button_add", "add", command=command.id)])
        rows.append([self.back("button_back", command.id)])
        return Screen(self.get("choices").format(name=command.name), Markup(inline_keyboard=rows))

    def choice(self, command: Command, choice: Choice) -> Screen:
        text = self.get("choice").format(
            title=escape(localized(choice.title, self.language) or ""),
            kind=self.kind(choice),
            name=command.name,
            content=self.content(choice),
        )
        data = {"command": command.id, "choice": choice.id}
        rows = [
            self.content_buttons(choice, command.id, choice.id),
            [self.button("button_title", "edit", field="title", **data)],
            [
                self.button("button_delete", "delete", **data),
                self.button("button_back", "choices", command=command.id),
            ],
        ]
        return Screen(text, Markup(inline_keyboard=rows))

    # `filled`: the languages that have a version
    def languages(self, action: str, codes: list[str], filled: list[str], back: Button, **data: str) -> Screen:
        rows = [
            [
                Button(
                    text=f"✓ {SUPPORTED_LANGUAGES[code]}" if code in filled else SUPPORTED_LANGUAGES[code],
                    callback_data=EditorCallback(action=action, value=code, **data).pack(),
                )
            ]
            for code in codes
        ]
        return Screen(self.get("ask_language"), Markup(inline_keyboard=[*rows, [back]]))

    def name(self, back: Button, current: str | None = None) -> Screen:
        text = self.get("ask_name")
        if current:
            text += "\n\n" + self.get("current").format(value=f"/{current}")
        return Screen(text, Markup(inline_keyboard=[[back]]))

    def kinds(self, text: str, action: str, kinds: list[Kind], back: Button, **data: str) -> Screen:
        rows = [[self.button(f"do_{kind}", action, value=kind.value, **data)] for kind in kinds]
        return Screen(text, Markup(inline_keyboard=[*rows, [back]]))

    # `code`: description, title, text, intro or questions; `remove` is the button for a version that can go
    def prompt(self, code: str, language: str, current: str | None, back: Button, remove: Button | None) -> Screen:
        lines = [self.get(f"ask_{code}")]
        details = []
        if len(SUPPORTED_LANGUAGES) > 1:
            details.append(self.get("version").format(language=SUPPORTED_LANGUAGES[language]))
        if current:
            short = code in ("description", "title")
            details.append(self.get("current").format(value=escape(current)) if short else self.get("current_above"))
        if details:
            lines.append("\n".join(details))
        rows = [[remove]] if remove else []
        return Screen("\n\n".join(lines), Markup(inline_keyboard=[*rows, [back]]))

    def delete(self, command: Command, choice: Choice | None) -> Screen:
        if choice:
            text = self.get("delete_choice").format(title=escape(localized(choice.title, self.language) or ""))
        else:
            text = self.get("delete_command").format(name=command.name)
        choice_id = choice.id if choice else ""
        buttons = [
            self.button("button_delete", "delete_yes", command=command.id, choice=choice_id),
            self.back("button_back", command.id, choice_id),
        ]
        return Screen(text, Markup(inline_keyboard=[buttons]))
