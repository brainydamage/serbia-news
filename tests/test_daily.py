"""Сводка дня (daily.py): что уходит в @vestomat_daily."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from fake_channel import Channel, add, theme
from vestomat import daily, stories

TZ = ZoneInfo("Europe/Belgrade")
DAY = "2026-12-30"  # среда
NOON, EVENING = f"{DAY}T11:00:00+00:00", f"{DAY}T19:05:00+00:00"  # 12:00 и 20:05 в Белграде
SHORT = "мост закрыли, едем в объезд."


def at(now: str, **shift) -> str:
    return (datetime.fromisoformat(now) + timedelta(**shift)).isoformat()


@pytest.fixture(autouse=True)
def no_manual_run(monkeypatch):
    for name in ("DAILY_DAY", "DAILY_TO", "DAILY_REASK"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def channel(monkeypatch):
    ch = Channel(monkeypatch)
    ch.answer(daily.SCHEMA, {"themes": [told(1, "Дорогу перекрыли."), told(0, "Мост закрыли на ремонт.")]})
    ch.answer(daily.SHORT_SCHEMA, {"text": SHORT})
    return ch


@pytest.fixture
def state():
    """Две темы дня: T0 — мост (о нём писали больше изданий), T1 — дорога."""
    state = stories.new_state()
    theme(state, "Мост", NOON, outlets=12)
    theme(state, "Дорога", NOON, outlets=10, sides=3)
    return state


def told(n: int, what: str, **kw) -> dict:
    return {"id": f"T{n}", "what": what, "sides": [], **kw}


def build(ch: Channel, state: dict, now: str = EVENING) -> list[dict]:
    """Одна сборка: что за неё получил worker."""
    before = len(ch.sent)
    daily.post(state, {}, now, TZ, ch.spender)
    assert all(path == "daily" for path, _ in ch.sent)
    return [data for _, data in ch.sent[before:]]


def titles(rich: str) -> list[str]:
    return re.findall(r"<h3>(.*?)</h3>", rich)


# --- когда ---

@pytest.mark.parametrize("now, day, since", [
    ("2026-12-30T18:59:00+00:00", None, None),  # 19:59
    ("2026-12-30T19:00:00+00:00", "2026-12-30", "2026-12-29T19:00:00+00:00"),  # 20:00
    ("2026-12-30T22:59:00+00:00", "2026-12-30", "2026-12-29T19:00:00+00:00"),  # 23:59
    ("2026-12-30T23:00:00+00:00", None, None),  # полночь: день без сводки
    ("2026-07-10T18:00:00+00:00", "2026-07-10", "2026-07-09T18:00:00+00:00"),  # летом 20:00 — на час раньше по UTC
    ("2026-07-10T17:59:00+00:00", None, None),
])
def test_time_is_belgrade(now, day, since):
    when = daily.window(now, TZ)
    assert when == (day and (day, since, now))


def test_not_before_evening(channel, state):
    assert build(channel, state, NOON) == [] and channel.asked == []


# --- пост ---

def test_post_goes_to_channel(channel, state):
    [sent] = build(channel, state)
    assert (sent["day"], sent["label"], sent["again"], sent["draft"]) == (DAY, "среда, 30 декабря", False, False)
    assert sent["short"] == SHORT
    assert titles(sent["rich"]) == ["1. Дорога", "2. Мост"]  # порядок — модели, а не по числу изданий
    assert "<h1>Среда, 30 декабря</h1>" in sent["rich"] and "<p>Мост закрыли на ремонт.</p>" in sent["rich"]
    road = sent["rich"].split("<h3>")[1]
    assert road.count("<tr>") == 4 and road.count("не писали") == 1  # о дороге молчала одна сторона из четырёх
    assert sent["text"].startswith("<b>Среда, 30 декабря</b>\n\n<b>1. Дорога</b>\nДорогу перекрыли.\n")
    assert sent["text"].endswith(f'<a href="{daily.SITE}">vestomat.rs</a>')


def test_once_a_day(channel, state):
    assert len(build(channel, state)) == 1
    asked = len(channel.asked)
    assert build(channel, state, at(EVENING, minutes=15)) == [] and len(channel.asked) == asked


def test_resend_without_new_question(channel, state):
    channel.ok = False
    [first] = build(channel, state)
    asked, channel.ok = len(channel.asked), True
    add(state, "s1", at(EVENING, minutes=5), "Опоздавшее", "progov", "Сторона, которая за день не писала")
    assert build(channel, state, at(EVENING, minutes=15)) == [first] and len(channel.asked) == asked


def test_model_failure_is_retried(channel, state):
    ok = channel.answers[0][1]
    channel.answer(daily.SCHEMA, RuntimeError("упала"), *ok)
    assert build(channel, state) == []
    assert len(build(channel, state, at(EVENING, minutes=15))) == 1


def test_no_money_no_post(channel, state):
    channel.allowed = False
    assert build(channel, state) == [] and channel.asked == []


def test_only_big_serbian_themes_of_the_day(channel, state):
    """Модель видит только темы о Сербии, не сводки погоды, с достаточным числом изданий и сторон, за эти сутки."""
    theme(state, "Тихая", NOON, outlets=daily.MIN_OUTLETS - 1)
    theme(state, "Одна сторона", NOON, outlets=12, sides=daily.MIN_SIDES - 1)
    theme(state, "Вчерашняя", at(EVENING, hours=-25), outlets=12)
    state["serbia"] = {theme(state, "Чужая", NOON, outlets=12): "foreign"}
    state["routine"] = {theme(state, "Погода", NOON, outlets=12): True}
    build(channel, state)
    [question] = channel.questions(daily.SCHEMA)
    assert [(t["name"], t["outlets"]) for t in question["themes"]] == [("Мост", 12), ("Дорога", 10)]


def test_quiet_day(channel):
    assert build(channel, stories.new_state()) == [] and channel.asked == []


def test_bad_ids_and_top(channel):
    state = stories.new_state()
    for k in range(8):
        theme(state, f"Тема {k}", NOON, outlets=20 - k)
    channel.answer(daily.SCHEMA, {"themes": [told(99, "Чужая."), told(0, "Раз."), told(0, "Два."), *(told(k, "") for k in range(1, 8))]})
    [sent] = build(channel, state)
    assert titles(sent["rich"]) == [f"{k + 1}. Тема {k}" for k in range(daily.TOP)]
    assert "Раз." in sent["rich"] and "Два." not in sent["rich"] and "Чужая" not in sent["rich"]


def test_headline_is_models_choice_or_typical(channel, state):
    picks = [{"side": "state", "pick": 1}, {"side": "progov", "pick": 77}, {"side": "нет такой", "pick": 0}]
    channel.answer(daily.SCHEMA, {"themes": [told(0, "", sides=picks)]})
    [sent] = build(channel, state)
    shown = re.findall(r'<td><a href="([^"]+)">([^<]+)</a>', sent["rich"])
    urls = state["stories"]["s0"]["urls"]
    # номера новостей по сторонам — по кругу: у state вторая — 6-я; у остальных первая: 0, 1 и 3
    assert shown == [(urls[k], f"Мост, заголовок {k}") for k in (0, 1, 6, 3)]


def test_titles_are_escaped(channel):
    state = stories.new_state()
    theme(state, "Фирма <A&B>", NOON, outlets=12)
    channel.answer(daily.SCHEMA, {"themes": [told(0, "Курс < ста & падает.")]})
    [sent] = build(channel, state)
    for text in (sent["rich"], sent["text"]):
        assert "Фирма &lt;A&amp;B&gt;" in text and "Курс &lt; ста &amp; падает." in text and "<A" not in text


def test_plain_text_fits_telegram(channel):
    state = stories.new_state()
    for k in range(5):
        theme(state, f"Тема {k} " + "очень " * 100, NOON, outlets=12)
    channel.answer(daily.SCHEMA, {"themes": [told(k, "Слово. " * 30) for k in range(5)]})
    [sent] = build(channel, state)
    assert daily.visible_len(sent["text"]) <= daily.LIMIT
    assert "<b>1. Тема" in sent["text"] and "<b>5. Тема" not in sent["text"]  # лишние — с конца
    assert sent["text"].count("<a ") == sent["text"].count("</a>") and len(titles(sent["rich"])) == 5


# --- выдумки и повторы ---

@pytest.mark.parametrize("what, kept", [
    ("Закрыли на 45 дней. Ремонт стоит 999 миллионов.", "Закрыли на 45 дней."),
    ("Собрали 62 186 подписей.", "Собрали 62 186 подписей."),  # во входе — «62.186»
    ("Ремонт стоит 999 миллионов.", ""),
])
def test_invented_numbers_are_cut(channel, state, what, kept):
    add(state, "s0", NOON, "Новое", "state", "Мост закрыт на 45 дней, собрано 62.186 подписей")
    channel.answer(daily.SCHEMA, {"themes": [told(0, what)]})
    [sent] = build(channel, state)
    assert re.findall(r"</h3><p>(.*?)</p>", sent["rich"]) == ([kept] if kept else [])


def add_day(state, days: int) -> None:
    for sid in ("s0", "s1"):
        for k in range(12):
            add(state, sid, at(NOON, days=days), f"Издание{k}", daily.SIDES[k % 4], f"Завтра {k}")


def next_day(channel, state, new: str) -> list[dict]:
    """Назавтра о мосте и дороге снова пишут; новое модель назвала только о мосте (new)."""
    build(channel, state)
    add_day(state, 1)
    channel.answer(daily.SCHEMA, {"themes": [told(1, "Дорога всё закрыта.", new=""), told(0, "Мост открыли.", new=new)]})
    return build(channel, state, at(EVENING, days=1))


def test_yesterdays_theme_needs_new_fact(channel, state):
    [sent] = next_day(channel, state, "мост открыли")
    assert titles(sent["rich"]) == ["1. Мост"]
    question = channel.questions(daily.SCHEMA)[1]
    assert {t["name"]: t["yesterday"] for t in question["themes"]} == {"Мост": "Мост закрыли на ремонт.", "Дорога": "Дорогу перекрыли."}


def test_nothing_new_since_yesterday(channel, state):
    """День без сводки: модель больше не спрашиваем, а послезавтра сравниваем с последней вышедшей."""
    assert next_day(channel, state, "") == []
    asked = len(channel.asked)
    assert build(channel, state, at(EVENING, days=1, minutes=15)) == [] and len(channel.asked) == asked
    add_day(state, 2)
    channel.answer(daily.SCHEMA, {"themes": [told(0, "Мост открыли.", new="мост открыли")]})
    [sent] = build(channel, state, at(EVENING, days=2))
    assert titles(sent["rich"]) == ["1. Мост"]
    question = channel.questions(daily.SCHEMA)[-1]
    assert {t["name"]: t["yesterday"] for t in question["themes"]} == {"Мост": "Мост закрыли на ремонт.", "Дорога": "Дорогу перекрыли."}


def test_empty_answer_still_posts(channel, state):
    """Модель не выбрала ничего сама — это сбой, а не повтор: главные темы без текста."""
    channel.answer(daily.SCHEMA, {"themes": []})
    [sent] = build(channel, state)
    assert titles(sent["rich"]) == ["1. Мост", "2. Дорога"]


# --- короткая сводка для /news ---

@pytest.mark.parametrize("text, kept", [
    ("мост закрыли. чинить будут 7 лет.", "мост закрыли."),  # числа нет во входе
    ("мост закрыли. правящая партия молчит.", "мост закрыли."),  # статуса нет во входе
    ("правящая партия молчит.", "Дорогу перекрыли. Мост закрыли на ремонт."),  # ничего не осталось — тексты поста
    (" ".join(["мост закрыли и ещё раз закрыли."] * 30), " ".join(["мост закрыли и ещё раз закрыли."] * 15)),
])
def test_short_version_has_only_facts(channel, state, text, kept):
    channel.answer(daily.SHORT_SCHEMA, {"text": text})
    [sent] = build(channel, state)
    assert sent["short"] == kept and len(kept) <= daily.SHORT_LIMIT


def test_short_version_failure_does_not_stop_post(channel, state):
    channel.answer(daily.SHORT_SCHEMA, RuntimeError("упала"))
    [sent] = build(channel, state)
    assert sent["short"] == "Дорогу перекрыли. Мост закрыли на ремонт."


def test_private_examples_stay_out_of_log(channel, state, capsys):
    """Репозиторий и логи публичные: примеры тона из worker не печатаем."""
    channel.get = {"examples": ["секретный пример"]}
    build(channel, state)
    assert "секретный" in daily.short_prompt()
    out = capsys.readouterr()
    assert "примеров тона — 1" in out.err and "секретный" not in out.err + out.out


# --- ручной запуск ---

def test_manual_draft_keeps_published(channel, state, monkeypatch):
    build(channel, state)
    published, asked = state["daily"][DAY].copy(), len(channel.asked)
    monkeypatch.setenv("DAILY_DAY", DAY)
    [sent] = build(channel, state, at(EVENING, hours=12))
    assert sent["draft"] is True and sent["again"] is True
    assert state["daily"][DAY] == published and len(channel.asked) == asked


def test_manual_to_channel_edits_post(channel, state, monkeypatch):
    build(channel, state)
    monkeypatch.setenv("DAILY_DAY", DAY)
    monkeypatch.setenv("DAILY_TO", "channel")
    [sent] = build(channel, state, at(EVENING, hours=12))
    assert sent["day"] == DAY and sent["draft"] is False and sent["again"] is True


def test_manual_reask(channel, state, monkeypatch):
    build(channel, state)
    monkeypatch.setenv("DAILY_DAY", DAY)
    monkeypatch.setenv("DAILY_REASK", "true")
    channel.answer(daily.SCHEMA, {"themes": [told(0, "Мост новый.")]})
    [sent] = build(channel, state, at(EVENING, hours=1))
    assert "Мост новый." in sent["rich"] and sent["draft"] is True


# --- мелочи ---

@pytest.mark.parametrize("n, word", [(1, "тема"), (2, "темы"), (5, "тем"), (11, "тем"), (12, "тем"), (21, "тема"), (104, "темы"), (111, "тем")])
def test_plural(n, word):
    assert daily.plural(n, "тема", "темы", "тем") == word


def test_old_days_are_forgotten(channel, state):
    state["daily"] = {"2026-12-20": {"sent": "x"}, "2026-12-25": {"sent": "x"}}
    build(channel, state)
    assert sorted(state["daily"]) == ["2026-12-25", DAY]
