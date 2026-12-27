import re
from html import escape, unescape

from aiogram.types import Message, MessageEntity
from aiogram.utils.text_decorations import html_decoration

# Telegram counts the text of a message without its formatting
MESSAGE_LIMIT = 4096
NUMBER = re.compile(r"\s*(?:\d{1,2}[.)](?:\s+|$))?")


# Telegram counts in UTF-16 units: an emoji is two of them
def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def size(html: str) -> int:
    return units(unescape(re.sub(r"<[^>]*>", "", html)))


# HTML of a part of the text, `start` and `end` in UTF-16 units.
# aiogram's own slices, formatting.Text[a:b], lose characters after an emoji
def cut(text: str, entities: list[MessageEntity], start: int, end: int) -> str:
    part = text.encode("utf-16-le")[start * 2 : end * 2].decode("utf-16-le")
    inside = []
    for entity in entities:
        first, last = max(entity.offset, start), min(entity.offset + entity.length, end)
        if first < last:
            changed = {"offset": first - start, "length": last - first, "url": entity.url and escape(entity.url)}
            inside.append(entity.model_copy(update=changed))
    return html_decoration.unparse(part, inside)


def html(message: Message) -> str:
    return cut(message.text or "", message.entities or [], 0, units(message.text or ""))


# The beginning of a text without its formatting, for a screen with other things
def excerpt(text: str, limit: int = 200) -> str:
    plain = " ".join(unescape(re.sub(r"<[^>]*>", "", text)).split())
    return escape(plain if len(plain) <= limit else plain[:limit].rstrip() + "…")


# Non-empty lines of a list; "1." and "1)" are dropped, the bot numbers the questions itself
def lines(message: Message) -> list[str]:
    result, position = [], 0
    for line in (message.text or "").split("\n"):
        number = NUMBER.match(line)
        start = position + units(number.group() if number else "")
        end = position + units(line.rstrip())
        if start < end:
            result.append(cut(message.text or "", message.entities or [], start, end))
        position += units(line) + 1
    return result


# The text in parts that fit into a message together with a question
def pieces(message: Message, limit: int = 3000) -> list[str]:
    rest, start, result = message.text or "", 0, []
    while rest:
        part = rest
        if units(part) > limit:
            part = rest.encode("utf-16-le")[: limit * 2].decode("utf-16-le", errors="ignore")
            # After the last space, if there is one
            part = part[: max(part.rfind(" "), part.rfind("\n")) + 1] or part
        result.append(cut(message.text or "", message.entities or [], start, start + units(part)))
        start += units(part)
        rest = rest[len(part) :]
    return result
