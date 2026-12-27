from datetime import UTC, datetime

from aiogram.types import Chat, Message, MessageEntity

from app.bot.rich import cut, lines, pieces, size


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def entity(kind: str, text: str, part: str) -> MessageEntity:
    return MessageEntity(type=kind, offset=units(text[: text.index(part)]), length=units(part))


def message(text: str, *entities: MessageEntity) -> Message:
    return Message(
        message_id=1, date=datetime.now(UTC), chat=Chat(id=1, type="private"), text=text, entities=list(entities)
    )


def test_a_line_after_emoji_is_whole() -> None:
    text = "😀 bold\nsecond"
    assert lines(message(text, entity("bold", text, "bold\nsecond"))) == ["😀 <b>bold</b>", "<b>second</b>"]


def test_numbers_and_empty_lines_are_dropped() -> None:
    assert lines(message("1. a\n\n  2) <b>\n3.c\n4.\n2024 рік\n1.5 x?")) == [
        "a",
        "&lt;b&gt;",
        "c",
        "2024 рік",
        "1.5 x?",
    ]


def test_formatting_starts_inside_the_number() -> None:
    text = "1. bold"
    assert lines(message(text, entity("bold", text, "1. bold"))) == ["<b>bold</b>"]


def test_pieces_lose_nothing() -> None:
    text = ("😀" * 7 + " ") * 270
    result = pieces(message(text))

    assert "".join(result) == text
    assert len(result) == 2
    assert all(size(piece) <= 3000 for piece in result)


def test_a_piece_without_spaces_is_not_cut_inside_an_emoji() -> None:
    text = "a" + "😀" * 2000
    assert "".join(pieces(message(text))) == text


def test_formatting_goes_on_in_the_next_piece() -> None:
    text = "ab cd"
    assert pieces(message(text, entity("italic", text, "ab cd")), 3) == ["<i>ab </i>", "<i>cd</i>"]


def test_a_quote_in_a_link_does_not_break_the_tag() -> None:
    link = MessageEntity(type="text_link", offset=0, length=1, url='https://e.x/"a?b=1&c=2')
    assert cut("x", [link], 0, 1) == '<a href="https://e.x/&quot;a?b=1&amp;c=2">x</a>'


def test_size_counts_what_is_seen() -> None:
    assert size('<a href="https://e.x">&lt;😀</a>') == 3
