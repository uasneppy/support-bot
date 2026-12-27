from html import escape
from itertools import groupby
from typing import Any

from aiogram.types import Message

from app.bot.rich import MESSAGE_LIMIT, pieces, size
from app.storage import Form, Part
from app.texts import TextMessage

# copyMessages and forwardMessages take up to 100 messages
CHUNK = 100

# {"html", "copy"}: a text and its copy in the person's chat; {"ids", "forwarded"}: files from the person's chat
Step = dict[str, Any]


def part(message: Message) -> Part:
    return Part(
        id=message.message_id,
        html=pieces(message),
        file=message.text is None,
        forwarded=message.forward_origin is not None,
    )


# The questions with the answers, in as many messages as needed; the person's copy and the group's post are the same
def post(form: Form, text_message: TextMessage) -> list[str]:
    result = [text_message.get("application_title").format(title=escape(form.title))]
    for number, (question, answer) in enumerate(zip(form.questions, form.answers, strict=False), 1):
        first, *rest = [f"<b>{number}.</b> {question}", *(html for item in answer for html in item.html)]
        if files := sum(item.file for item in answer):
            rest.append(text_message.get("application_files").format(count=files))

        block = "\n".join([first, *rest])
        if size(result[-1]) + 2 + size(block) <= MESSAGE_LIMIT:
            result[-1] += f"\n\n{block}"
            continue
        # The title does not stay alone
        if number == 1:
            result[-1] += f"\n\n{first}"
        else:
            result.append(first)
        for line in rest:
            if size(result[-1]) + 1 + size(line) <= MESSAGE_LIMIT:
                result[-1] += f"\n{line}"
            else:
                result.append(line)
    return result


def steps(form: Form, text_message: TextMessage, copies: list[int]) -> list[Step]:
    result: list[Step] = [
        {"html": html, "copy": copies[index] if index < len(copies) else None}
        for index, html in enumerate(post(form, text_message))
    ]
    # Question by question: Telegram takes IDs only in ascending order, and an answer given again has later ones
    for answer in form.answers:
        files = sorted((item for item in answer if item.file), key=lambda item: item.id)
        for forwarded, run in groupby(files, key=lambda item: item.forwarded):
            ids = [item.id for item in run]
            result += [{"ids": ids[i : i + CHUNK], "forwarded": forwarded} for i in range(0, len(ids), CHUNK)]
    return result
