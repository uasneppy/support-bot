from app.bot.chats.application import post, steps
from app.bot.rich import size
from app.storage import Form, Part
from app.texts import TextMessage

EN = TextMessage("en")


def text(message_id: int, *html: str) -> Part:
    return Part(id=message_id, html=list(html))


def file(message_id: int, forwarded: bool = False) -> Part:
    return Part(id=message_id, html=[], file=True, forwarded=forwarded)


def form(*answers: list[Part]) -> Form:
    questions = [f"Question {number}?" for number in range(1, len(answers) + 1)]
    return Form("t", "1", "1", "🎨 <R&D>", "en", questions, answers=list(answers))


def test_the_post_has_every_question_with_its_answer() -> None:
    [result] = post(form([text(1, "12.03.2001")], [text(2, "<b>Me</b>"), file(3), file(4)]), EN)

    header, first, second = result.split("\n\n")
    assert "🎨 &lt;R&amp;D&gt;" in header
    assert first == "<b>1.</b> Question 1?\n12.03.2001"
    assert second.startswith("<b>2.</b> Question 2?\n<b>Me</b>\n📎")
    assert "2" in second.splitlines()[-1]


def test_a_long_post_is_split_between_questions() -> None:
    parts = post(form(*[[text(number, "x" * 2500)] for number in range(3)]), EN)

    assert len(parts) == 3
    assert "<b>1.</b>" in parts[0]
    assert [part[:9] for part in parts[1:]] == ["<b>2.</b>", "<b>3.</b>"]


def test_an_answer_longer_than_a_message_goes_on_in_the_next_one() -> None:
    parts = post(form([text(1, "x" * 3000, "y" * 3000)], [text(2, "z")]), EN)

    assert [size(part) <= 4096 for part in parts] == [True, True]
    assert "".join(parts).count("x") == 3000
    assert "".join(parts).count("y") == 3000
    assert parts[1].endswith("<b>2.</b> Question 2?\nz")


def test_files_follow_the_text_in_the_order_of_questions() -> None:
    # The first answer was given again last
    changed = form([file(30), file(31, forwarded=True), file(32)], [text(2, "a")], [file(4), file(5)])

    assert steps(changed, EN, [40]) == [
        {"html": post(changed, EN)[0], "copy": 40},
        {"ids": [30], "forwarded": False},
        {"ids": [31], "forwarded": True},
        {"ids": [32], "forwarded": False},
        {"ids": [4, 5], "forwarded": False},
    ]


def test_a_part_without_a_copy_is_still_sent() -> None:
    long = form(*[[text(number, "x" * 2500)] for number in range(2)])
    assert [step["copy"] for step in steps(long, EN, [40])] == [40, None]


def test_the_place_in_the_form() -> None:
    now = form([text(1, "a")], [text(2, "b")])
    assert now.at_check
    now.changing = 0
    assert (now.at_check, now.position) == (False, 0)
    now.changing, now.answers = None, now.answers[:1]
    assert (now.at_check, now.position) == (False, 1)


def test_a_form_expires_after_three_days() -> None:
    old = form()
    old.updated_at = 1000
    assert not old.expired(1000 + 3 * 24 * 60 * 60)
    assert old.expired(1001 + 3 * 24 * 60 * 60)
